"""從 Apple「資料與隱私權」的 iCloud 照片匯出檔取回日期。

匯出檔附的 Photo Details.csv 記有每張照片在 iCloud 裡的日期和檔案指紋（fileChecksum）。照片庫的檔案算出一樣的指紋，就是同一個檔案，
檔名不同也沒關係；清單沒有指紋時，改用大小＋CRC32 對到匯出的檔案，再用檔名查日期。只處理檔案裡沒有拍攝時間的。
可以直接讀 ZIP，不必先解壓縮。只比對、不改動任何檔案。

iCloud 的日期不一定是拍攝時間：以前整批匯入 iCloud 的舊照片，記的是匯入那天。所以比檔案原本的時間還晚的一律不用。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import logging
import os
import re
import threading
import time
import zipfile
import zlib
from datetime import datetime, timedelta, timezone

from . import dates, db
from .config import cfg, current_lib, use_lib
from .libs import inside
from .scanner import media_kind

log = logging.getLogger("www.icloud")

_SALT = b"com.apple.XattrObjectSalt\0com.apple.DataObjectSalt\0"       # Apple 算檔案指紋時加在內容前面的字串
_MON = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?"
_EN = re.compile(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? ?(\d{4}),?(?: at)? " + _TIME)
_NUM = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\D*?" + _TIME)
_PM, _AM = re.compile(r"pm\b|p\.m|下午|晚上", re.I), re.compile(r"am\b|a\.m|上午|凌晨|早上", re.I)
_ZONE = re.compile(r"(?:GMT|UTC|(?<=\d)Z\b)?\s*(?:([+-])(\d{2}):?(\d{2}))?\s*$")


def parse_date(text: str) -> datetime | None:
    """清單裡的日期 → 這台電腦時區的時間。沒寫時區時視為 GMT。"""
    s = re.sub(r"[\s\u202f\u00a0]+", " ", text or "").strip()
    m = _EN.search(s)
    if m and m.group(1).lower() in _MON:
        y, mo, d = int(m.group(3)), _MON[m.group(1).lower()], int(m.group(2))
    elif m := _NUM.search(s):
        y, mo, d = (int(x) for x in m.group(1, 2, 3))
    else:
        return None
    h, mi, sec = (int(x or 0) for x in m.group(4, 5, 6))
    if _PM.search(s) and h < 12:
        h += 12
    elif _AM.search(s) and h == 12:
        h = 0
    z = _ZONE.search(s[m.end():])
    off = timedelta(0)
    if z and z.group(1):
        off = timedelta(hours=int(z.group(2)), minutes=int(z.group(3))) * (1 if z.group(1) == "+" else -1)
    try:
        t = datetime(y, mo, d, h, mi, sec, tzinfo=timezone(off))
        if not 1971 <= t.year <= datetime.now().year + 1:
            return None
        return t.astimezone().replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def _useful(t: datetime, r) -> bool:
    """iCloud 的日期比較可信嗎？檔案在原本的時間就已經存在，更晚的是後來匯入 iCloud 的時間；剛好 00:00 的只有日期、沒有時間。"""
    now = datetime.fromisoformat(r["taken_at"][:19])
    if r["taken_src"] in ("filename", "mtime") and t > now + timedelta(minutes=2):
        return False
    return not (t.date() == now.date() and t.hour == t.minute == 0)


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, lib: int) -> None:
        self.lib = lib
        self.lock = threading.Lock()
        self.stop = False
        self.state: dict = {"phase": "idle", "done": 0, "total": 0, "message": "", "error": None, "warnings": [],
                            "summary": None, "path": ""}
        self.items: list[dict] = []

    # ------------------------------------------------------------ 讀取匯出檔
    def _check(self) -> None:
        if self.stop:
            raise Cancelled

    def _warn(self, text: str) -> None:
        if len(self.state["warnings"]) < 20:
            self.state["warnings"].append(text)

    def _csv(self, raw: bytes, where: str) -> int:
        for enc in ("utf-8-sig", "utf-16", "cp950"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            return 0
        rows = csv.reader(io.StringIO(text))
        head = [c.strip().lower() for c in next(rows, [])]
        if "imgname" not in head or "originalcreationdate" not in head:
            return 0                                      # 相簿、回憶等其他清單
        n, d = head.index("imgname"), head.index("originalcreationdate")
        k = head.index("filechecksum") if "filechecksum" in head else None
        got = 0
        for r in rows:
            if len(r) <= max(n, d) or not r[n].strip():
                continue
            name = r[n].strip().lower()
            t = parse_date(r[d])
            if t is None:
                self.bad += 1
                if not self.bad_sample:
                    self.bad_sample = r[d][:80]
                continue
            got += 1
            self.near.setdefault((where, name), set()).add(t)
            self.any.setdefault(name, set()).add(t)
            if k is not None and len(r) > k and r[k].strip():
                fp = r[k].strip()
                self.prints[fp] = min(t, self.prints.get(fp, t))       # 同一張在 iCloud 有好幾份：用最早的
        return got

    def _zip(self, zf: zipfile.ZipFile, label: str, depth: int = 0) -> None:
        for i in zf.infolist():
            self._check()
            if i.is_dir():
                continue
            name = i.filename
            if not i.flag_bits & 0x800:                   # 沒標示 UTF-8 的中文檔名
                try:
                    name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            folder, base = name.rsplit("/", 1) if "/" in name else ("", name)
            low = base.lower()
            if base.startswith("._"):
                continue
            if low.endswith(".csv") and i.file_size < 200 << 20:
                self.csvs += self._csv(zf.read(i), f"{label}|{folder}") > 0
            elif low.endswith(".zip"):
                if i.compress_type == zipfile.ZIP_STORED and depth < 2:
                    with zf.open(i) as f, zipfile.ZipFile(f) as inner:
                        self._zip(inner, f"{label}|{name}", depth + 1)
                elif i.file_size < 50 << 20 and depth < 2:
                    with zipfile.ZipFile(io.BytesIO(zf.read(i))) as inner:
                        self._zip(inner, f"{label}|{name}", depth + 1)
                else:
                    self._warn(f"「{label}」裡面還有壓縮檔「{base}」，請先把外層解壓縮")
            elif media_kind(base) is not None:
                self.files.append((f"{label}|{folder}", low, i.file_size, i.CRC, None))

    def _read(self, root: str) -> None:
        self.near: dict[tuple[str, str], set] = {}
        self.any: dict[str, set] = {}
        self.prints: dict[str, datetime] = {}
        self.files: list[tuple] = []
        self.csvs = self.bad = 0
        self.bad_sample = ""
        for dirpath, dirnames, names in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith((".", "$"))]
            for fn in names:
                self._check()
                full, low = os.path.join(dirpath, fn), fn.lower()
                try:
                    if low.endswith(".zip"):
                        self.state["message"] = f"讀取 {fn}"
                        with zipfile.ZipFile(full) as zf:
                            self._zip(zf, full)
                    elif low.endswith(".csv"):
                        if os.path.getsize(full) < 200 << 20:
                            with open(full, "rb") as f:
                                self.csvs += self._csv(f.read(), dirpath) > 0
                    elif low.endswith((".crdownload", ".part", ".partial", ".download")):
                        self._warn(f"「{fn}」還沒下載完")
                    elif media_kind(fn) is not None and not fn.startswith("._"):
                        self.files.append((dirpath, low, os.path.getsize(full), None, full))
                except zipfile.BadZipFile:
                    self._warn(f"「{fn}」不完整或損壞，請重新下載")
                except (OSError, RuntimeError, NotImplementedError, zlib.error) as e:
                    self._warn(f"無法讀取「{fn}」：{e}")
                self.state["done"] = len(self.files)

    def _sum(self, path: str) -> tuple[int, str] | None:
        """(CRC32, Apple 的檔案指紋)"""
        c, sha = 0, hashlib.sha1(_SALT)
        try:
            with open(path, "rb") as f:
                while b := f.read(1 << 20):
                    self._check()
                    c = zlib.crc32(b, c)
                    sha.update(b)
        except OSError:
            return None
        return c, base64.b64encode(b"\x01" + sha.digest()).decode()

    # ------------------------------------------------------------ 比對
    def _date_of(self, where: str, name: str) -> tuple[datetime | None, bool]:
        """(日期, 是否分不清)。先看同一個資料夾的清單；沒有才用其他部分裡唯一的同名項目。"""
        ts = self.near.get((where, name)) or self.any.get(name)
        if not ts:
            return None, False
        if len(ts) > 1 and (max(ts) - min(ts)) > timedelta(days=1):
            return None, True
        return min(ts), False

    def _run(self, root: str, photo_dir: str) -> None:
        self.state.update(phase="read", message="讀取匯出檔", done=0, total=0)
        self._read(root)
        if not self.csvs:
            raise ValueError("找不到記有日期的清單（Photo Details.csv）。" + (
                f"清單裡的日期格式看不懂，例如：{self.bad_sample}" if self.bad else "請確認選的是 iCloud 照片匯出檔所在的資料夾"))
        want: dict[int, list] = {}
        for r in db.q(f"SELECT id, path, name, size, taken_at, taken_src FROM media WHERE taken_src IN {dates.GUESSED}"):
            want.setdefault(r["size"], []).append(r)
        cand = [f for f in self.files if f[2] in want]
        self.state.update(phase="match", message="比對照片", done=0, total=len(cand))
        sums: dict[int, tuple[int, str] | None] = {}
        best: dict[int, datetime] = {}
        same: set[int] = set()
        vague: set[int] = set()
        for k, (where, name, size, crc, full) in enumerate(cand):
            self._check()
            self.state["done"] = k
            for r in want[size]:
                if r["id"] not in sums:
                    s = sums[r["id"]] = self._sum(os.path.join(photo_dir, r["path"]))
                    if s and s[1] in self.prints:
                        same.add(r["id"])
                        best[r["id"]] = self.prints[s[1]]
            left = [r for r in want[size] if sums[r["id"]] and r["id"] not in best]
            if self.prints or not left:
                continue
            if crc is None:
                crc = (self._sum(full) or (None,))[0]
            t = unclear = None
            for r in left:
                if sums[r["id"]][0] != crc:
                    continue
                if t is None and unclear is None:
                    t, unclear = self._date_of(where, name)
                same.add(r["id"])
                if unclear:
                    vague.add(r["id"])
                if t and (r["id"] not in best or t < best[r["id"]]):
                    best[r["id"]] = t                     # 同一張在 iCloud 有好幾份：用最早的
        rows = {r["id"]: r for v in want.values() for r in v}
        late = {i for i, t in best.items() if not _useful(t, rows[i])}
        self.items = [{"id": i, "name": rows[i]["name"], "now": rows[i]["taken_at"],
                       "to": t.strftime("%Y-%m-%d %H:%M:%S"),
                       "later": t.strftime("%Y-%m-%d") > rows[i]["taken_at"][:10]} for i, t in best.items() if i not in late]
        self.items.sort(key=lambda x: (x["later"], x["to"]))
        self.state["summary"] = {"files": len(self.files), "dates": len(self.near), "bad": self.bad,
                                 "bad_sample": self.bad_sample, "guessed": len(rows), "same": len(same), "late": len(late),
                                 "vague": len(vague - set(best)), "missing": len(rows) - len(same)}

    def start(self, path: str) -> None:
        root = (path or "").strip().strip('"')
        if not os.path.isdir(root):
            raise ValueError("找不到這個資料夾")
        photo = str(cfg.photo_dir or "")
        if not photo or not os.path.isdir(photo):
            raise ValueError("請先設定照片資料夾")
        if inside(root, photo) or inside(photo, root):
            raise ValueError("匯出檔請放在照片資料夾以外的地方，不然照片庫會出現重複照片")
        with self.lock:
            if self.state["phase"] != "idle":
                raise ValueError("正在比對中")
            self.stop, self.items = False, []
            self.state.update(phase="read", error=None, warnings=[], summary=None, path=root)
        db.kv_set("icloud_dir", root)

        def work() -> None:
            t = time.time()
            try:
                with use_lib(self.lib):
                    self._run(root, photo)
                log.info("iCloud 匯出檔比對完成：%s（%.0f 秒）", self.state["summary"], time.time() - t)
            except Cancelled:
                self.state["error"] = "已取消"
            except ValueError as e:
                self.state["error"] = str(e)
            except Exception as e:  # noqa: BLE001
                log.exception("iCloud 匯出檔比對失敗")
                self.state["error"] = f"比對失敗：{e}"
            finally:
                self.near = self.any = self.prints = {}
                self.files = []
                self.state.update(phase="idle", message="")

        threading.Thread(target=work, daemon=True, name=f"icloud-{self.lib}").start()

    def view(self) -> dict:
        now = {r["id"]: r for r in db.q(f"SELECT id, taken_at FROM media WHERE taken_src IN {dates.GUESSED}")} \
            if self.items else {}
        items = [x for x in self.items if x["id"] in now and now[x["id"]]["taken_at"][:16] != x["to"][:16]]
        return {**self.state, "saved": db.kv_get("icloud_dir") or "", "items": items}

    def apply(self, ids: list[int]) -> int:
        want = set(ids)
        return dates.write([(datetime.fromisoformat(x["to"]), "icloud", x["id"])
                            for x in self.view()["items"] if x["id"] in want])


_jobs: dict[int, Job] = {}


def job() -> Job:
    return _jobs.setdefault(current_lib(), Job(current_lib()))
