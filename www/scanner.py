"""背景掃描器：建立索引 → 讀取拍攝資訊 → 縮圖 / 人臉 → 人物分群 → 重複檔雜湊。"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import categories, dates, db, facecheck, faces, imaging, meta
from .config import IMAGE_EXT, SKIP_DIRS, VIDEO_EXT, bind_lib, cfg, current_lib, use_lib
from .geo import geocoder

log = logging.getLogger("www.scanner")

P_THUMB = 1
P_FACES = 2


def media_kind(name: str) -> int | None:
    ext = os.path.splitext(name)[1].lower()
    if ext in IMAGE_EXT:
        return 0
    if ext in VIDEO_EXT:
        return 1
    return None


def place_id_for(lat: float | None, lon: float | None) -> int | None:
    if lat is None or lon is None:
        return None
    g = geocoder.lookup(lat, lon)
    if not g:
        return None
    key = (g["cc"], g["region"], g["city"])
    r = db.q1("SELECT id, country FROM places WHERE cc=? AND region=? AND city=?", key)
    if r:
        if r["country"] != g["country"]:
            db.execute("UPDATE places SET country=? WHERE id=?", (g["country"], r["id"]))
        return r["id"]
    return db.execute("INSERT INTO places(cc, country, region, city, lat, lon) VALUES(?,?,?,?,?,?)",
                      (g["cc"], g["country"], g["region"], g["city"], lat, lon)).lastrowid


def file_hash(path: str, size: int) -> str:
    """內容雜湊。256MB 以下整檔計算；更大的檔案取 16 段各 1MB 加上檔案大小。"""
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        if size <= 256 << 20:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
            return h.hexdigest()
        h.update(str(size).encode())
        step = (size - (1 << 20)) // 15
        for i in range(16):
            f.seek(i * step)
            h.update(f.read(1 << 20))
        return "p" + h.hexdigest()


_geo_lock = threading.Lock()


class Scanner:
    def __init__(self, lib: int) -> None:
        self.lib = lib
        self.state = {"phase": "idle", "done": 0, "total": 0, "message": "", "last_scan": None,
                      "error": None, "started": None,
                      "checks": 0, "last_check": None, "last_added": 0, "last_removed": 0}
        self._checked_at = 0.0
        self.lib_lock = threading.RLock()        # 動到照片資料夾內檔案時要持有
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._new_faces = 0

    # ------------------------------------------------------------ 控制
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"scanner-{self.lib}")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def join(self, timeout: float) -> None:
        if self._thread:
            self._thread.join(timeout)

    def request(self) -> None:
        self._wake.set()

    def _set(self, **kw) -> None:
        self.state.update(kw)

    @property
    def busy(self) -> bool:
        return self.state["phase"] != "idle"

    def root(self) -> Path | None:
        p = cfg.photo_dir
        return p if p and p.is_dir() else None

    def _loop(self) -> None:
        with use_lib(self.lib):
            self._loop_inner()

    def _loop_inner(self) -> None:
        geocoder.load()
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as e:  # noqa: BLE001
                log.exception("scan failed")
                self._set(error=str(e))
            finally:
                self._set(phase="idle", message="")
            self._wake.wait(self._interval())
            self._wake.clear()

    @staticmethod
    def _interval() -> float:
        return max(1, int(cfg.get("rescan_minutes") or 15)) * 60

    def _due(self) -> bool:
        """處理途中有人要求重新掃描，或已到檢查間隔 → 先去看有沒有新檔案，再回來繼續。"""
        return self._wake.is_set() or time.time() - self._checked_at >= self._interval()

    # ------------------------------------------------------------ 主流程
    def run_once(self) -> None:
        root = self.root()
        if root is None:
            self._set(error="尚未設定照片資料夾" if not cfg.photo_dir else "找不到照片資料夾（可能是外接硬碟未連接）")
            return
        self._set(error=None, started=time.time())
        if db.kv_get("geo_packs") is None:
            db.kv_set("geo_packs", ",".join(p["cc"] for p in geocoder.installed()))
        while True:
            self._wake.clear()
            self._checked_at = time.time()
            with self.lib_lock:
                self._index(root)
                dates.apply_inferred()
            self._set(checks=self.state["checks"] + 1, last_check=time.time())
            self._geo_supplement()
            if not self._process(root):
                if self._stop.is_set() or self.root() is None:
                    return
                continue
            if not self._face_quality():
                if self._stop.is_set() or self.root() is None:
                    return
                continue
            if self._new_faces:
                self._set(phase="cluster", message="人物分類中", done=0, total=0)
                faces.cluster_pass()
                self._new_faces = 0
            if self._judge_faces() and self._classify(root) and self._hash(root):
                break
            if self._stop.is_set() or self.root() is None:
                return
        self._set(last_scan=time.time())

    # ------------------------------------------------------------ 1. 索引
    def _index(self, root: Path) -> None:
        self._set(phase="index", message="掃描資料夾", done=0, total=0)
        existing = {r["path"]: (r["id"], r["size"], r["mtime"])
                    for r in db.q("SELECT id, path, size, mtime FROM media")}
        seen: set[str] = set()
        new: list[tuple[str, int, os.stat_result]] = []
        changed: list[tuple[int, str, int, os.stat_result]] = []
        now = time.time()
        waiting = False
        root_s = str(root)
        # 其他使用者的資料夾若在這個資料夾裡面，不算在這位使用者的照片裡
        others = {os.path.normcase(os.path.abspath(x["photo_dir"])) for x in cfg.libraries()
                  if x["id"] != self.lib and x["photo_dir"]}
        for dirpath, dirnames, filenames in os.walk(root_s):
            if self._stop.is_set():
                return
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")
                           and os.path.normcase(os.path.join(os.path.abspath(dirpath), d)) not in others]
            for fn in filenames:
                kind = media_kind(fn)
                if kind is None or fn.startswith("._"):
                    continue
                full = os.path.join(dirpath, fn)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                if st.st_size == 0:
                    continue
                rel = os.path.relpath(full, root_s).replace("\\", "/")
                seen.add(rel)
                e = existing.get(rel)
                if e is None:
                    if now - st.st_mtime < 8:      # 可能還在複製中，下一輪再處理
                        waiting = True
                        continue
                    new.append((rel, kind, st))
                elif e[1] != st.st_size or abs(e[2] - st.st_mtime) > 2:
                    changed.append((e[0], rel, kind, st))
            self._set(done=len(seen))

        if waiting:                                # 剛放進來的檔案：10 秒後再看一次
            t = threading.Timer(10, self._wake.set)
            t.daemon = True
            t.start()
        missing = {p: v for p, v in existing.items() if p not in seen}
        # 在檔案總管裡被搬移 / 改名的檔案：以「大小＋修改時間」對回原本的紀錄，保留人臉與命名
        if missing and new:
            by_key: dict[tuple[int, int], list[str]] = {}
            for p, (_, size, mtime) in missing.items():
                by_key.setdefault((size, int(mtime)), []).append(p)
            rest = []
            for rel, kind, st in new:
                cands = by_key.get((st.st_size, int(st.st_mtime)))
                if cands and len(cands) == 1:
                    old = cands.pop()
                    mid = missing.pop(old)[0]
                    db.execute("UPDATE media SET path=?, name=?, ext=? WHERE id=?",
                               (rel, os.path.basename(rel), os.path.splitext(rel)[1].lower(), mid))
                else:
                    rest.append((rel, kind, st))
            new = rest

        # 剛還原備份：照片資料夾可能還沒選對，少了一大半就先保留紀錄（人名、日期都在裡面），不要刪
        hold = db.kv_get("restored") == "1" and len(missing) > len(existing) * 0.3
        if db.kv_get("restored") == "1" and not hold and seen:
            db.kv_set("restored", None)
        if hold:
            self._set(error=f"還原的資料裡有 {len(missing):,} 個檔案在照片資料夾找不到。紀錄先保留，請確認照片資料夾選對、照片都複製過來了。")
            missing = {}
        if missing:
            if not seen and len(existing) > 0:
                log.warning("資料夾是空的，略過刪除 %d 筆紀錄（避免外接硬碟未掛載時誤刪）", len(missing))
            else:
                for p, (mid, _, _) in missing.items():
                    self.forget(mid)
                log.info("移除 %d 筆已不存在的檔案紀錄", len(missing))

        self._set(last_added=len(new), last_removed=len(missing) if seen else 0)
        todo = [(None, rel, kind, st) for rel, kind, st in new] + changed
        if not todo:
            return
        self._set(phase="meta", message="讀取拍攝資訊", done=0, total=len(todo))
        log.info("新增 %d 個、變更 %d 個檔案", len(new), len(changed))

        def work(item):
            mid, rel, kind, st = item
            full = os.path.join(root_s, rel)
            try:
                m = meta.extract(full, kind, st)
            except Exception as e:  # noqa: BLE001
                m = {"taken": None, "src": "mtime", "error": str(e)[:200]}
            return mid, rel, kind, st, m

        done = 0
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="meta") as ex:
            for start in range(0, len(todo), 120):
                if self._stop.is_set():
                    return
                batch = list(ex.map(work, todo[start:start + 120]))
                rows_new, rows_upd = [], []
                for mid, rel, kind, st, m in batch:
                    t = m.get("taken")
                    if t is None:
                        from datetime import datetime
                        t = datetime.fromtimestamp(st.st_mtime).replace(microsecond=0)
                        m["src"] = "mtime"
                    keep = mid and db.q1("SELECT taken_at, taken_src FROM media WHERE id=? AND taken_src IN ('manual','match','icloud','seq','near','about','era')",
                                         (mid,))
                    if keep:                                  # 使用者修正過的日期不因檔案變動而改回去
                        from datetime import datetime
                        t, m["src"] = datetime.fromisoformat(keep["taken_at"]), keep["taken_src"]
                    lat, lon = m.get("lat"), m.get("lon")
                    pid = place_id_for(lat, lon)
                    vals = (os.path.basename(rel), os.path.splitext(rel)[1].lower(), kind, st.st_size, st.st_mtime,
                            t.strftime("%Y-%m-%d %H:%M:%S"), m.get("src", "mtime"), t.year, t.month, t.day,
                            m.get("width"), m.get("height"), m.get("duration"), lat, lon, pid,
                            m.get("camera"), m.get("vcodec"), m.get("error"))
                    if mid is None:
                        rows_new.append((rel,) + vals)
                    else:
                        rows_upd.append(vals + (mid,))
                        faces.remove_media_faces(mid)
                        db.execute("DELETE FROM media_emb WHERE media_id=?", (mid,))
                        imaging.remove_derived(mid)
                if rows_new:
                    db.executemany(
                        "INSERT OR IGNORE INTO media(path, name, ext, kind, size, mtime, taken_at, taken_src, year, "
                        "month, day, width, height, duration, lat, lon, place_id, camera, vcodec, error) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows_new)
                if rows_upd:
                    db.executemany(
                        "UPDATE media SET name=?, ext=?, kind=?, size=?, mtime=?, taken_at=?, taken_src=?, year=?, "
                        "month=?, day=?, width=?, height=?, duration=?, lat=?, lon=?, place_id=?, camera=?, "
                        "vcodec=?, error=?, processed=0, dhash=NULL, sha=NULL WHERE id=?", rows_upd)
                done += len(batch)
                self._set(done=done)

    def forget(self, mid: int) -> None:
        """從資料庫移除一個項目及其衍生檔（不動原始檔）。"""
        faces.remove_media_faces(mid)
        db.execute("DELETE FROM media WHERE id=?", (mid,))
        imaging.remove_derived(mid)

    # ------------------------------------------------------------ 1b. 自動補上新國家的地名包
    def _geo_supplement(self) -> None:
        with _geo_lock:                    # 同一時間只有一個照片庫在下載
            pend = geocoder.pending()
            for i, cc in enumerate(pend):
                if self._stop.is_set():
                    return
                self._set(phase="geo", message=f"下載 {geocoder.country_name(cc)} 的地名資料", done=i, total=len(pend))
                geocoder.install(cc)
        # 地名包是共用的：可能是別的使用者掃描時裝的，這裡也要跟著更新
        now = {p["cc"] for p in geocoder.installed()}
        changed = sorted(now - set((db.kv_get("geo_packs") or "").split(",")))
        if changed:
            self.regeocode(changed)
            db.kv_set("geo_packs", ",".join(sorted(now)))

    def regeocode(self, ccs: list[str] | None = None) -> int:
        """重新替有 GPS 的項目標上地名（安裝新的地名包之後）。"""
        if ccs:
            marks = ",".join("?" * len(ccs))
            rows = db.q(f"SELECT id, lat, lon FROM media WHERE lat IS NOT NULL AND (place_id IS NULL OR place_id IN "
                        f"(SELECT id FROM places WHERE cc IN ({marks})))", ccs)
        else:
            rows = db.q("SELECT id, lat, lon FROM media WHERE lat IS NOT NULL")
        self._set(phase="geo", message="更新地名", done=0, total=len(rows))
        upd = []
        for n, r in enumerate(rows):
            upd.append((place_id_for(r["lat"], r["lon"]), r["id"]))
            if n % 500 == 0:
                self._set(done=n)
        if upd:
            db.executemany("UPDATE media SET place_id=? WHERE id=?", upd)
        db.execute("DELETE FROM places WHERE id NOT IN (SELECT DISTINCT place_id FROM media WHERE place_id IS NOT NULL)")
        return len(upd)

    # ------------------------------------------------------------ 2. 縮圖 / 人臉
    def _process(self, root: Path) -> bool:
        """回傳 False 表示中途停下（要先檢查新檔案或正在結束），還沒處理完。"""
        do_faces = bool(cfg.get("faces_enabled")) and faces.engine.available
        need = P_THUMB | (P_FACES if do_faces else 0)
        rows = db.q("SELECT id FROM media WHERE (processed & ?) != ? ORDER BY taken_at DESC", (need, need))
        if not rows:
            return True
        if do_faces and not faces.engine.load():
            do_faces = False
        ids = [r["id"] for r in rows]
        self._set(phase="process", message="產生縮圖與辨識人臉" if do_faces else "產生縮圖", done=0, total=len(ids))
        workers = max(2, min(4, (os.cpu_count() or 4) // 4))
        last_cluster = time.time()
        done = 0
        one = bind_lib(lambda mid: self._process_one(root, mid, do_faces))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="proc") as ex:
            for start in range(0, len(ids), 24):
                if self._stop.is_set() or (start and self._due()):
                    return False
                with self.lib_lock:
                    list(ex.map(one, ids[start:start + 24]))
                done += len(ids[start:start + 24])
                self._set(done=done)
                # 處理大量照片時定期分群，讓「人物」頁面逐步出現結果
                if self._new_faces >= 300 and time.time() - last_cluster > 60:
                    faces.cluster_pass()
                    self._new_faces = 0
                    last_cluster = time.time()
        return True

    def _process_one(self, root: Path, mid: int, do_faces: bool) -> None:
        r = db.q1("SELECT id, path, kind, duration, processed, width, height FROM media WHERE id=?", (mid,))
        if r is None:
            return
        full = os.path.join(str(root), r["path"])
        need_thumb = not (r["processed"] & P_THUMB)
        need_faces = do_faces and not (r["processed"] & P_FACES)
        bits, err, dh, size = 0, None, None, None
        try:
            if not os.path.exists(full):
                return
            if r["kind"] == 1:
                poster = imaging.poster_path(mid)
                if not poster.exists():
                    imaging.make_poster(full, mid, r["duration"])
                if not poster.exists():
                    raise RuntimeError("無法擷取影片畫面")
                with Image.open(poster) as p:
                    im = p.convert("RGB")
            else:
                im = imaging.open_image(full, max_side=faces.DET_LONG_SIDE)
                if not r["width"]:
                    size = im.size
            if need_thumb:
                if not imaging.thumb_path(mid).exists():
                    imaging.save_thumb(im, mid)
                dh = imaging.dhash64(im)
                bits |= P_THUMB
            if need_faces:
                found, arr = faces.engine.analyze(im)
                n = faces.store_faces(mid, found, arr)
                self._new_faces += n
                bits |= P_FACES
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:200]
            bits |= P_THUMB | (P_FACES if do_faces else 0)     # 失敗的不再重試，避免每輪都卡住
            log.debug("process failed %s: %s", r["path"], err)
        with db.wlock:
            c = db.conn()
            c.execute("UPDATE media SET processed = processed | ?, dhash = COALESCE(?, dhash), "
                      "error = COALESCE(?, error) WHERE id=?", (bits, dh, err, mid))
            if size:
                c.execute("UPDATE media SET width=?, height=? WHERE id=?", (size[0], size[1], mid))
            c.commit()

    # ------------------------------------------------------------ 2b. 自動分類
    def _face_quality(self) -> bool:
        """舊照片的臉補算清晰度（新照片在辨識時就有了）。"""
        ids = facecheck.pending_quality()
        if ids:
            if not faces.engine.load():
                return True
            self._set(phase="quality", message="檢查臉部清晰度", done=0, total=len(ids))
            for start in range(0, len(ids), 40):
                if self._stop.is_set() or (start and self._due()):
                    return False
                with self.lib_lock:
                    facecheck.fill_quality(ids[start:start + 40])
                self._set(done=min(len(ids), start + 40))
        if not db.kv_get("quality_clean"):
            self._set(phase="cluster", message="人物重新分類中", done=0, total=0)
            facecheck.clean_once()
        return True

    def _judge_faces(self) -> bool:
        """卡通、神像、玩偶、動物的臉另外放，不混在人物裡。"""
        if not facecheck.available():
            return True
        ids = facecheck.pending_fake()
        if ids and categories.classifier.load():
            self._set(phase="judge", message="判斷是否為真人", done=0, total=len(ids))
            for start in range(0, len(ids), 16):
                if self._stop.is_set() or (start and self._due()):
                    return False
                with self.lib_lock:
                    facecheck._score(ids[start:start + 16])
                self._set(done=min(len(ids), start + 16))
        facecheck.judge_persons()
        return True

    def _classify(self, root: Path) -> bool:
        if not categories.classifier.available:
            return True
        categories.reapply_if_needed()
        ids = categories.pending()
        if not ids:
            return True
        self._set(phase="classify", message="照片分類中", done=0, total=len(ids))
        if not categories.classifier.load():
            return True
        for start in range(0, len(ids), categories.BATCH):
            if self._stop.is_set() or (start and self._due()):
                return False
            with self.lib_lock:
                categories.classify_batch(str(root), ids[start:start + categories.BATCH])
            self._set(done=min(len(ids), start + categories.BATCH))
        return True

    # ------------------------------------------------------------ 3. 重複檔雜湊
    def _hash(self, root: Path) -> bool:
        rows = db.q("SELECT id, path, size FROM media WHERE sha IS NULL AND size IN "
                    "(SELECT size FROM media GROUP BY size HAVING COUNT(*) > 1)")
        if not rows:
            return True
        self._set(phase="hash", message="比對重複檔案", done=0, total=len(rows))
        for n, r in enumerate(rows):
            if self._stop.is_set() or (n and self._due()):
                return False
            full = os.path.join(str(root), r["path"])
            try:
                sha = file_hash(full, r["size"])
            except OSError:
                continue
            db.execute("UPDATE media SET sha=? WHERE id=?", (sha, r["id"]))
            self._set(done=n + 1)
        return True


class Scanners:
    """每位使用者一個掃描器。"""

    def __init__(self) -> None:
        self._all: dict[int, Scanner] = {}
        self._lock = threading.Lock()

    def get(self, lib: int) -> Scanner:
        with self._lock:
            return self._all.setdefault(lib, Scanner(lib))

    def pop(self, lib: int) -> Scanner | None:
        with self._lock:
            return self._all.pop(lib, None)

    def start(self, lib: int) -> None:
        self.get(lib).start()

    def start_all(self) -> None:
        for x in cfg.libraries():
            self.start(x["id"])

    def stop_all(self) -> None:
        for s in list(self._all.values()):
            s.stop()

    def request(self, lib: int) -> None:
        self.get(lib).request()

    def request_all(self) -> None:
        for x in cfg.libraries():
            self.request(x["id"])


scanners = Scanners()


class _Current:
    """scanner.xxx → 目前這位使用者的掃描器。"""

    def __getattr__(self, name: str):
        return getattr(scanners.get(current_lib()), name)


scanner = _Current()


def ensure_thumb(mid: int) -> Path | None:
    """網頁要求縮圖但背景還沒處理到時，立刻產生。"""
    p = imaging.thumb_path(mid)
    if p.exists():
        return p
    r = db.q1("SELECT path, kind, duration FROM media WHERE id=?", (mid,))
    root = scanner.root()
    if r is None or root is None:
        return None
    full = os.path.join(str(root), r["path"])
    try:
        if r["kind"] == 1:
            poster = imaging.poster_path(mid)
            if not poster.exists():
                imaging.make_poster(full, mid, r["duration"])
            if not poster.exists():
                return None
            with Image.open(poster) as im:
                imaging.save_thumb(im.convert("RGB"), mid)
        else:
            imaging.save_thumb(imaging.open_image(full, max_side=imaging.THUMB_SHORT * 2), mid)
    except Exception:  # noqa: BLE001
        return None
    return p if p.exists() else None
