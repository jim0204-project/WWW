"""修正拍攝日期：檔案裡沒有拍攝時間（例如從 LINE 儲存的照片）時，日期只能靠檔名或修改時間猜，常常是錯的。

* 自動找回：照片庫裡若有畫面相同、而且帶有拍攝時間的另一個檔案，就用它的日期（先列出來讓使用者確認）。
* iCloud 同步資料夾：電腦上若有 iCloud for Windows 的「iCloud 照片」資料夾，同一個檔案在那裡的建立時間就是手機顯示的時間（最準，自動取用）。
* 自動推算：圖片內藏的製作時間（AI 產生的圖片）；同一批下載的檔案裡，依 iPhone 的流水號（IMG_1234）夾在前後兩張之間；
  沒有流水號的，看同一包下載（下載資料夾裡還留著壓縮檔時）或同一時間下載的照片，日期集中就取中間，分散就只標「大約」。
* iCloud：從 Apple 的匯出檔取回（見 icloud.py）。
* 手動修改：單張或整批指定。
修正只存在資料庫，不改寫原始檔；「整理資料夾」會依修正後的日期分類與命名。
"""
from __future__ import annotations

import logging
import os
import re
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image

from . import db, imaging, meta
from .config import cfg, current_lib

log = logging.getLogger("www.dates")
AUTO = "('seq','near','about','era')"      # 程式推算出來的日期（about：線索不足，只是大約；era：只知道是哪支手機的時期）
GUESSED = "('filename','mtime','seq','near','about','era')"      # 檔案裡沒有拍攝時間
FIXED = "('manual','match','icloud','seq','near','about','era')"        # 修正過的日期
ERA_MIN = 20                          # 同一支手機至少要有這麼多張有日期的照片，才拿來估時期
TODO = ("mtime", "near", "about")     # 還能再推算得更準的
SURE = ("exif", "video", "made", "icloud")      # 記著確實的時間，可以拿來當參考
BATCH_MIN = 10                        # 同一分鐘這麼多張 → 多半是整批存檔的時間
# 知道確實是哪一天的（給「歷史上的今天」用）：不要推估的，也不要整批存檔的那些時間
DAY_SURE = (f"m.taken_src NOT IN ('mtime','near','about','era') AND NOT (m.taken_src IN {GUESSED} AND substr(m.taken_at,1,16) IN "
            f"(SELECT substr(taken_at,1,16) t FROM media WHERE taken_src IN {GUESSED} GROUP BY t HAVING COUNT(*) >= {BATCH_MIN}))")
_COPY = re.compile(r"\(\d+\)(?=\.[^.]+$)")             # iCloud 同步資料夾遇到同名檔案會加上 (1)、(2)
_IMG = re.compile(r"^IMG_E?(\d{4})\.", re.I)
RUN_GAP = 120                         # 同一批匯出的檔案，寫入時間前後相差不超過這麼多秒
SEQ_NEAR = 30                         # 流水號相差這麼多以內才拿來當參考
MAX_SPAN = timedelta(days=7)          # 前後的照片相隔不超過這麼久，才算推得準
NEAR_N = 8                            # 參考最接近的這麼多張
_POP = np.array([bin(i).count("1") for i in range(65536)], np.uint8)
_cache: dict[int, tuple] = {}
_pack_cache: dict[tuple, list] = {}
_no_made: dict[int, float] = {}
_sync_cache: dict[str, tuple] = {}
_lock = threading.Lock()


def _bits(x: np.ndarray) -> np.ndarray:
    return sum(_POP[(x >> np.uint64(s)) & np.uint64(65535)] for s in (0, 16, 32, 48))


def _look(mid: int) -> np.ndarray | None:
    try:
        with Image.open(imaging.thumb_path(mid)) as im:
            v = np.asarray(im.convert("L").resize((32, 32), Image.BILINEAR), np.float32).ravel()
    except OSError:
        return None
    v -= v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n > 50 else None                 # 幾乎全黑或全白的畫面不拿來比


def _match() -> list[tuple[int, int]]:
    """[(沒有拍攝時間的照片, 畫面相同且有拍攝時間的照片)]"""
    q = ("SELECT id, dhash, CAST(width AS REAL)/height r FROM media WHERE kind=0 AND dhash IS NOT NULL AND height>0 "
         "AND taken_src ")
    a, b = db.q(q + f"IN {GUESSED}"), db.q(q + "='exif'")
    if not a or not b:
        return []
    ha, hb = (np.array([r["dhash"] for r in x], np.int64).view(np.uint64) for x in (a, b))
    rb = np.array([r["r"] for r in b])
    seen: dict[int, np.ndarray | None] = {}

    def look(i: int):
        if i not in seen:
            seen[i] = _look(i)
        return seen[i]

    out = []
    for s in range(0, len(a), 256):
        d = _bits(ha[s:s + 256, None] ^ hb[None])
        for k in range(d.shape[0]):
            r = a[s + k]
            near = np.nonzero((d[k] <= 6) & (np.abs(rb - r["r"]) < 0.05))[0]
            if not near.size:
                continue
            me = look(r["id"])
            if me is None:
                continue
            best = (0.98, None)
            for j in near[np.argsort(d[k][near])][:5]:
                o = look(b[j]["id"])
                if o is not None and float(me @ o) >= best[0]:
                    best = (float(me @ o), b[j]["id"])
            if best[1]:
                out.append((r["id"], best[1]))
    return out


def suggestions() -> list[dict]:
    lib = current_lib()
    key = tuple(db.q1("SELECT COUNT(*), MAX(id), SUM(dhash IS NOT NULL) FROM media"))
    with _lock:
        if lib not in _cache or _cache[lib][0] != key:
            _cache[lib] = (key, _match())
        pairs = _cache[lib][1]
    guessed, exif = ({r["id"]: r for r in db.q(f"SELECT id, name, taken_at FROM media WHERE kind=0 AND taken_src {x}")}
                     for x in (f"IN {GUESSED}", "= 'exif'"))
    out = [{"id": i, "name": guessed[i]["name"], "now": guessed[i]["taken_at"], "from": j, "to": exif[j]["taken_at"]}
           for i, j in pairs if i in guessed and j in exif and guessed[i]["taken_at"][:16] != exif[j]["taken_at"][:16]]
    return sorted(out, key=lambda x: (x["now"][:10] == x["to"][:10], x["to"]))


def batches() -> list[dict]:
    rows = db.q(f"SELECT substr(taken_at,1,16) t, COUNT(*) n FROM media WHERE taken_src IN {GUESSED} "
                f"GROUP BY t HAVING n >= {BATCH_MIN} ORDER BY n DESC")
    return [{"t": r["t"], "count": r["n"],
             "covers": db.col(f"SELECT id FROM media WHERE taken_at BETWEEN ? AND ? AND taken_src IN {GUESSED} ORDER BY id LIMIT 4",
                              (r["t"], r["t"] + ":99"))} for r in rows]


def write(rows: list[tuple[datetime, str, int]]) -> int:
    """rows：(時間, 來源, 編號)。第一次修正時記下原本的日期，之後可以還原。"""
    with db.wlock:
        c = db.conn()
        n = 0
        for t, src, mid in rows:
            n += c.execute(
                "UPDATE media SET taken_orig=COALESCE(taken_orig, taken_at || '|' || taken_src), taken_at=?, taken_src=?, "
                "year=?, month=?, day=? WHERE id=?",
                (t.strftime("%Y-%m-%d %H:%M:%S"), src, t.year, t.month, t.day, mid)).rowcount
        c.commit()
    return n


# ---------------------------------------------------------------- 自動推算
def _packs() -> dict[tuple[str, int], list[tuple[str, int, float]]]:
    """下載資料夾裡的壓縮檔清單：{(檔名, 大小): [(哪一包, 包內第幾個, 包內記的時間)]}。只讀目錄，不解壓縮。"""
    dirs = cfg.get("download_dirs")
    if not dirs:
        home = Path.home() / "Downloads"
        try:
            dirs = [home] + [p for p in home.iterdir() if p.is_dir()]
        except OSError:
            dirs = []
    out: dict[tuple[str, int], list[tuple[str, int, float]]] = {}
    for d in dirs:
        try:
            files = sorted(p for p in Path(d).iterdir() if p.suffix.lower() == ".zip" and p.is_file())
        except OSError:
            continue
        for p in files[:200]:
            try:
                st = p.stat()
                key = (str(p), st.st_size, st.st_mtime)
                if key not in _pack_cache:
                    with zipfile.ZipFile(p) as z:
                        _pack_cache[key] = [(os.path.basename(i.filename), i.file_size, datetime(*i.date_time).timestamp())
                                            for i in z.infolist() if not i.is_dir()]
            except (OSError, ValueError, zipfile.BadZipFile):
                continue
            for n, (name, size, ts) in enumerate(_pack_cache[key]):
                out.setdefault((name, size), []).append((str(p), n, ts))
    for key in [k for k in _pack_cache if not os.path.exists(k[0])]:
        del _pack_cache[key]
    return out


def _sync_dirs() -> list[Path]:
    dirs = cfg.get("icloud_dirs") or [Path.home() / "Pictures" / "iCloud Photos" / "Photos"]
    return [Path(d) for d in dirs if os.path.isdir(d)]


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lower().replace("jpeg", "jpg")


def _synced() -> list[tuple[datetime, str, int]]:
    """「iCloud 照片」同步資料夾（iCloud for Windows）裡，每個檔案的建立時間就是手機「照片」顯示的時間。
    檔名、大小都相同的就是同一個檔案。只看目錄資訊，不開檔案（開了會從 iCloud 下載）。
    在手機上裁切、套濾鏡過的例外：建立時間是編輯的時間，這種檔案的修改時間會和建立時間相同。"""
    todo = db.q("SELECT id, name, size, mtime, taken_at, taken_src FROM media "
                f"WHERE taken_src IN {GUESSED} OR taken_src='made'")
    dirs = _sync_dirs() if todo else []
    if not dirs:
        return []
    seen: dict[tuple[str, int], list[float]] = {}
    edited: set[float] = set()                            # 可能是編輯時間，不能拿來當「已核對」
    for d in dirs:
        try:
            stamp = d.stat().st_mtime
            if _sync_cache.get(str(d), (None,))[0] != stamp:
                found: dict[tuple[str, int], list[float]] = {}
                late: set[float] = set()
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            born = getattr(st, "st_birthtime", st.st_ctime)
                            found.setdefault((_COPY.sub("", e.name).lower(), st.st_size), []).append(born)
                            if abs(st.st_mtime - born) <= 2:
                                late.add(born)
                _sync_cache[str(d)] = (stamp, found, late)
            edited |= _sync_cache[str(d)][2]
            for k, v in _sync_cache[str(d)][1].items():
                seen.setdefault(k, []).extend(v)
        except OSError:
            continue
    # 整理時改過名的檔案沒有原本的檔名可以對：只比副檔名和大小（照片庫裡另有同大小的檔案就不用，避免剛好相同）
    by_size: dict[tuple[str, int], list[float]] = {}
    for (name, size), v in seen.items():
        by_size.setdefault((_ext(name), size), []).extend(v)
    taken = {(_ext(r["name"]), r["size"]) for r in db.q("SELECT name, size FROM media WHERE taken_src IN ('exif','video','icloud')")} \
        if any(r["taken_src"] == "filename" for r in todo) else set()
    out = []
    for r in todo:
        v = seen.get((r["name"].lower(), r["size"]))
        if r["taken_src"] == "filename":
            k = (_ext(r["name"]), r["size"])
            v = by_size.get(k) if k not in taken else None
            gap = datetime.fromisoformat(r["taken_at"]).timestamp() - min(v) if v else 0
            if v and not (gap > 86400 or abs(gap) < 120 and not edited.intersection(v)):    # 比現在的日期早才有用；一樣的標成已核對
                continue
        if not v or max(v) - min(v) > 60 or min(v) > r["mtime"] + 86400:     # 找不到、同名同大小卻不同時間、比下載時間還晚 → 不用
            continue
        try:
            t = datetime.fromtimestamp(min(v)).replace(microsecond=0)
        except (OSError, ValueError, OverflowError):
            continue
        if t.year >= 1990:                                # 日期本來就一樣的也標成 iCloud：表示已經核對過
            out.append((t, "icloud", r["id"]))
    return out


def _made() -> list[tuple[datetime, str, int]]:
    """還沒有日期的圖片：看檔案裡有沒有記製作時間。"""
    root = cfg.photo_dir
    if root is None:
        return []
    out = []
    for r in db.q("SELECT id, path, mtime FROM media WHERE kind=0 AND taken_src IN ('mtime','near','about')"):
        if os.path.splitext(r["path"])[1].lower() not in meta.MADE_EXT or _no_made.get(r["id"]) == r["mtime"]:
            continue
        t = meta.made_date(os.path.join(root, r["path"]))
        if t:
            out.append((t, "made", r["id"]))
        else:
            _no_made[r["id"]] = r["mtime"]
    return out


def _clock() -> list[tuple[datetime, str, int]]:
    """拍的時候手機時鐘沒設定（日期落在 1990 年以前）：只知道是哪支手機拍的，取那支手機其他照片的中間日期。只是大約。"""
    out = []
    for r in db.q("SELECT id, camera FROM media WHERE taken_src='mtime' AND taken_at < '1990' AND camera IS NOT NULL AND camera <> ''"):
        when = db.col("SELECT taken_at FROM media WHERE camera=? AND taken_src='exif' AND taken_at >= '1990' ORDER BY taken_at",
                      (r["camera"],))
        if len(when) >= ERA_MIN:
            out.append((datetime.fromisoformat(when[len(when) // 2]), "era", r["id"]))
    return out


def infer() -> list[tuple[datetime, str, int]]:
    """沒有拍攝時間、而且檔案時間只是「下載或匯出那一刻」的檔案，推算它原本存進手機的時間。"""
    rows = db.q("SELECT id, name, size, width, height, mtime, taken_at, taken_src FROM media WHERE mtime IS NOT NULL ORDER BY mtime, id")
    packs = _packs() if any(r["taken_src"] in TODO for r in rows) else {}
    where: dict[int, tuple[str, int]] = {}                # 檔案編號 → (哪一包, 包內第幾個)
    inpack: dict[str, list[tuple]] = {}                   # 每一包裡有日期的檔案
    for r in rows if packs else ():
        hit = [(p, n) for p, n, ts in packs.get((r["name"], r["size"]), ()) if abs(ts - r["mtime"]) <= 2]
        if len(hit) == 1:
            where[r["id"]] = hit[0]
            if r["taken_src"] in SURE:
                inpack.setdefault(hit[0][0], []).append((hit[0][1], *_anchor(r)))
    out, run = [], []
    for r in rows:
        if run and r["mtime"] - run[-1]["mtime"] > RUN_GAP:
            out += _infer_run(run, where, inpack)
            run = []
        run.append(r)
    return out + _infer_run(run, where, inpack)


def _spec(r) -> tuple:
    return r["width"], r["height"], r["name"].rsplit(".", 1)[-1].lower()


def _anchor(r) -> tuple:
    return datetime.fromisoformat(r["taken_at"]), r["taken_src"] == "made" and _spec(r)


def _infer_run(run: list, where: dict, inpack: dict) -> list[tuple[datetime, str, int]]:
    todo = [r for r in run if r["taken_src"] in TODO]
    if not todo or len(run) < 10:
        return []
    dated = [(r["mtime"], datetime.fromisoformat(r["taken_at"]), r["name"]) for r in run if r["taken_src"] in ("exif", "video")]
    stamped = sum(abs(m - t.timestamp()) > 86400 for m, t, _ in dated)
    if len(dated) < 5 or stamped < 0.5 * len(dated):      # 檔案時間大多就是拍攝時間 → 不是下載時蓋上去的
        return []
    limit = datetime.fromtimestamp(run[0]["mtime"])
    by_num: dict[int, list[datetime]] = {}
    for _, t, name in dated:
        if (m := _IMG.match(name)) and t <= limit:
            by_num.setdefault(int(m.group(1)), []).append(t)
    sure = [(r["mtime"], *_anchor(r)) for r in run if r["taken_src"] in SURE]
    out = []
    for r in todo:
        t = src = None
        if m := _IMG.match(r["name"]):                    # iPhone 的流水號照存進手機的順序編，前後兩張的時間就是範圍
            n = int(m.group(1))
            near = sorted((t, k) for k in range(n - SEQ_NEAR, n + SEQ_NEAR + 1) if k != n for t in by_num.get(k, ()))
            fit = [(a, b) for a, b in zip(near, near[1:]) if a[1] < n < b[1] and b[0] - a[0] <= MAX_SPAN]
            if len(fit) == 1:
                (ta, na), (tb, nb) = fit[0]
                t, src = ta + (tb - ta) * ((n - na) / (nb - na)), "seq"
        if t is None:                                     # 沒有流水號：看同一包（或同一時間）下載的照片
            if r["id"] in where:
                pack, at = where[r["id"]]
                pool, reach = [(abs(n - at), t2, kind) for n, t2, kind in inpack.get(pack, ()) if t2 <= limit], None
            else:
                pool, reach = [(abs(m2 - r["mtime"]), t2, kind) for m2, t2, kind in sure if t2 <= limit], 30
            t, src = _among(pool, reach, _spec(r))
        if t is not None:
            out.append((t.replace(microsecond=0), src, r["id"]))
    return out


def _among(pool: list, reach: int | None, kind: tuple) -> tuple[datetime | None, str | None]:
    """pool：[(距離, 時間, 圖片規格)]。相鄰的照片日期集中 → 取中間值；分散 → 只能給大約的日期。"""
    pool.sort(key=lambda x: x[0])
    if len(pool) < 3:
        return None, None
    cut = pool[min(NEAR_N, len(pool)) - 1][0]
    when = sorted(t for d, t, _ in pool if d <= cut)
    k = len(when) // 5                                    # 前後各去掉兩成，不被少數幾張拖走
    mid = when[len(when) // 2]
    if when[-1 - k] - when[k] <= MAX_SPAN:
        return mid, "near"
    like = sorted(t for d, t, x in pool if x == kind and (reach is None or d <= reach))
    if len(like) >= 2 and like[-1] - like[0] <= timedelta(days=2):    # 同一批、規格相同、內藏製作時間的圖片
        return like[len(like) // 2], "about"
    return mid, "about"


def apply_inferred() -> int:
    exact = write(_synced())
    n = write(_made())
    era = write(_clock())
    now = {r["id"]: (r["taken_at"], r["taken_src"]) for r in db.q(f"SELECT id, taken_at, taken_src FROM media WHERE taken_src IN {TODO}")}
    rows = [r for r in infer() if now.get(r[2]) != (r[0].strftime("%Y-%m-%d %H:%M:%S"), r[1])]
    m = write(rows)
    if exact or n or m or era:
        log.info("自動推算日期：iCloud 同步資料夾 %d，內藏製作時間 %d，流水號 %d，前後順序 %d，大約 %d，同一支手機的時期 %d", exact, n,
                 *(sum(r[1] == s for r in rows) for s in ("seq", "near", "about")), era)
    return exact + n + m + era


def apply_suggestions(ids: list[int]) -> int:
    want = set(ids)
    return write([(datetime.fromisoformat(s["to"]), "match", s["id"]) for s in suggestions() if s["id"] in want])


def set_date(ids: list[int], when: str) -> int:
    """整批指定；原本的先後順序保留（每張往後加一秒，不超過同一分鐘）。"""
    t = datetime.fromisoformat(when)
    if not datetime(1900, 1, 1) <= t <= datetime.now() + timedelta(days=1):
        raise ValueError("日期不合理，請檢查年份")
    order = []
    for s in range(0, len(ids), 500):
        part = ids[s:s + 500]
        order += db.q(f"SELECT id, taken_at, name FROM media WHERE id IN ({db.marks(part)})", part)
    order.sort(key=lambda r: (r["taken_at"], r["name"]))
    t = t.replace(second=0, microsecond=0)
    return write([(t + timedelta(seconds=min(59, i)), "manual", r["id"]) for i, r in enumerate(order)])


def reset(ids: list[int]) -> int:
    rows = []
    for i in ids:
        r = db.q1(f"SELECT taken_orig, taken_src IN {AUTO} OR taken_src IN ('made','icloud') FROM media "
                  "WHERE id=? AND taken_orig IS NOT NULL", (i,))
        if r:
            t, src = r[0].split("|")                      # 使用者不要推算的日期 → 之後也不再推算
            rows.append((datetime.fromisoformat(t), "manual" if r[1] else src, i))
    n = write(rows)
    db.executemany("UPDATE media SET taken_orig=NULL WHERE id=?", [(r[2],) for r in rows])
    return n
