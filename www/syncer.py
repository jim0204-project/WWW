"""同步備份：比對來源（A）與備份（B）兩個資料夾裡的照片影片，列出差異並由使用者選擇同步。

差異分成四類
  missing  備份沒有              → 複製到備份
  changed  同名但內容不同        → 以來源更新備份；備份裡的舊檔會先移到 B\\.www_old\\<時間>\\
  extra    只在備份有            → 需要時可以複製回來源
  renamed  內容相同但位置 / 檔名不同 → 需要時可以把備份裡的檔案改成和來源一致

原則：絕不刪除任何檔案；先寫入暫存檔、完整寫完才換成正式檔名；執行前會再確認檔案沒有變動。

自動同步：打開後每小時比對一次，只做 A → B（missing、changed、renamed）；extra 一律留給使用者決定。
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import time

from .config import SKIP_DIRS, cfg, current_lib, use_lib
from .libs import inside
from .scanner import media_kind, scanners

log = logging.getLogger("www.sync")

OLD_DIR = ".www_old"
PART = ".www_part"
TYPES = ("missing", "changed", "extra", "renamed")
FULL_HASH_MAX = 16 << 20
CHUNK = 4 << 20
AUTO_EVERY = 3600
AUTO_FRESH = 600                 # 剛放進來的檔案可能還沒寫完，下次再複製
AUTO_CHANGED_MAX = 300           # 一次有這麼多檔案內容變了不尋常，交給使用者確認

_start_lock = threading.Lock()


class Cancelled(Exception):
    pass


def _walk(root: str, warn: list[str], stop, progress) -> dict[str, tuple[str, int, float]]:
    out: dict[str, tuple[str, int, float]] = {}

    def onerror(e: OSError) -> None:
        warn.append(f"無法讀取資料夾：{e.filename}")

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        if stop():
            raise Cancelled
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if media_kind(fn) is None or fn.startswith("._"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.stat(full)
            except OSError:
                warn.append(f"無法讀取：{full}")
                continue
            rel = os.path.relpath(full, root).replace("\\", "/")
            out[rel.lower()] = (rel, st.st_size, st.st_mtime)
        progress(len(out))
    return out


def _digest(path: str, size: int, stop) -> str:
    """16MB 以下讀整個檔案；更大的檔案取平均分布的 16 段（各 1MB）。"""
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        if size <= FULL_HASH_MAX:
            while b := f.read(1 << 20):
                h.update(b)
        else:
            step = (size - (1 << 20)) // 15
            for i in range(16):
                if stop():
                    raise Cancelled
                f.seek(i * step)
                h.update(f.read(1 << 20))
    return h.hexdigest()


class SyncJob:
    def __init__(self) -> None:
        self.token = 0
        self.src = self.dst = ""
        self.items: list[dict] = []
        self.same = 0
        self.warnings: list[str] = []
        self.state = {"phase": "idle", "message": "", "done": 0, "total": 0, "bytes": 0, "bytes_total": 0,
                      "error": None, "summary": None, "compared_at": None}
        self.auto: dict = {}                              # 上次自動同步的結果
        self.by_auto = False
        self._cancel = threading.Event()

    @property
    def running(self) -> bool:
        return self.state["phase"] in ("compare", "copy")

    def cancel(self) -> None:
        self._cancel.set()

    def info(self) -> dict:
        counts = {t: {"n": 0, "bytes": 0, "newer": 0} for t in TYPES}
        failed = 0
        for it in list(self.items):
            if it["done"]:
                continue
            c = counts[it["type"]]
            c["n"] += 1
            c["bytes"] += it["size"]
            c["newer"] += bool(it.get("dst_newer"))
            failed += bool(it["err"])
        return {"job": self.token, "src": self.src, "dst": self.dst, "counts": counts, "same": self.same,
                "failed": failed, "warnings": self.warnings[:50], "warning_count": len(self.warnings), **self.state}

    # ------------------------------------------------------------ 比對
    def compare(self, src: str, dst: str, auto: bool = False) -> None:
        self.token = int(time.time() * 1000)
        self.by_auto = auto
        self.src, self.dst = src, dst
        self.items, self.same, self.warnings = [], 0, []
        self._cancel.clear()
        self.state.update(phase="compare", message="讀取來源資料夾", done=0, total=0, bytes=0, bytes_total=0,
                          error=None, summary=None, compared_at=None)
        threading.Thread(target=self._guard, args=(self._compare,), daemon=True, name="sync-compare").start()

    def _guard(self, fn, *a) -> None:
        try:
            fn(*a)
        except Cancelled:
            self.state["error"] = "已取消"
        except Exception as e:  # noqa: BLE001
            log.exception("sync failed")
            self.state["error"] = f"發生錯誤：{e}"
        finally:
            self.state.update(phase="idle", message="")

    def _compare(self) -> None:
        st, stop = self.state, self._cancel.is_set
        warn: list[str] = []
        a = _walk(self.src, warn, stop, lambda n: st.update(done=n))
        st.update(message="讀取備份資料夾", done=0)
        b = _walk(self.dst, warn, stop, lambda n: st.update(done=n))
        for k in [k for k, v in a.items() if v[1] == 0]:        # 0 位元組是壞檔，不拿來備份
            warn.append(f"來源檔案是空的，已略過：{a.pop(k)[0]}")
        self.warnings = warn
        if not a:
            raise RuntimeError("來源資料夾裡沒有找到照片或影片")

        cache: dict[tuple[str, str], str | None] = {}

        def digest(side: str, rel: str, size: int) -> str | None:
            key = (side, rel)
            if key not in cache:
                if stop():
                    raise Cancelled
                try:
                    cache[key] = _digest(os.path.join(self.src if side == "a" else self.dst, rel), size, stop)
                except OSError:
                    warn.append(f"無法讀取：{rel}")
                    cache[key] = None
            return cache[key]

        same, changed, check = 0, [], []
        for k, (rel, size, mt) in a.items():
            o = b.get(k)
            if o is None:
                continue
            if o[1] != size:
                changed.append(k)
            elif abs(o[2] - mt) <= 2.0:
                same += 1
            else:
                check.append(k)
        only_a = [k for k in a if k not in b]
        only_b = [k for k in b if k not in a]

        by_size: dict[int, list[str]] = {}
        for k in only_b:
            by_size.setdefault(b[k][1], []).append(k)
        moved = [k for k in only_a if a[k][1] in by_size]
        st.update(message="比對檔案內容", done=0, total=len(check) + len(moved))
        for k in check:
            ha, hb = digest("a", a[k][0], a[k][1]), digest("b", b[k][0], b[k][1])
            if ha is None or hb is None:
                pass                                             # 讀不到就不判斷，已列入警告
            elif ha == hb:
                same += 1
            else:
                changed.append(k)
            st["done"] += 1

        pair: dict[str, str] = {}
        used: set[str] = set()
        for k in moved:
            size = a[k][1]
            ha = digest("a", a[k][0], size)
            for c in by_size[size] if ha else ():
                if c not in used and digest("b", b[c][0], size) == ha:
                    pair[k] = c
                    used.add(c)
                    break
            st["done"] += 1

        items: list[dict] = []

        def put(typ: str, rel: str, size: int, mt: float, **kw) -> None:
            items.append({"n": len(items), "type": typ, "path": rel, "kind": media_kind(rel), "size": size,
                          "mtime": mt, "done": False, "err": None, **kw})

        for k in sorted(k for k in only_a if k not in pair):
            put("missing", *a[k])
        for k in sorted(changed):
            o = b[k]
            put("changed", *a[k], dst_path=o[0], dst_size=o[1], dst_mtime=o[2], dst_newer=o[2] > a[k][2] + 2)
        for k in sorted(k for k in only_b if k not in used):
            put("extra", *b[k])
        for k in sorted(pair):
            o = b[pair[k]]
            put("renamed", *a[k], dst_path=o[0], dst_size=o[1], dst_mtime=o[2])
        self.items, self.same = items, same
        st["compared_at"] = time.time()
        log.info("同步比對完成：相同 %d、差異 %d", same, len(items))

    # ------------------------------------------------------------ 執行
    def run(self, todo: list[dict]) -> None:
        self._cancel.clear()
        self.state.update(phase="copy", message="同步中", done=0, total=len(todo), bytes=0,
                          bytes_total=sum(i["size"] for i in todo if i["type"] != "renamed"),
                          error=None, summary=None)
        threading.Thread(target=self._guard, args=(self._run, todo), daemon=True, name="sync-copy").start()

    def _run(self, todo: list[dict]) -> None:
        st = self.state
        ok = failed = archived = 0
        batch = time.strftime("%Y%m%d_%H%M%S")
        try:
            for root, types in ((self.dst, ("missing", "changed")), (self.src, ("extra",))):
                need = sum(i["size"] for i in todo if i["type"] in types)
                if need and shutil.disk_usage(root).free < need + (200 << 20):
                    raise RuntimeError(f"{root} 的可用空間不足，需要約 {need / (1 << 30):.1f} GB")
            for it in todo:
                if self._cancel.is_set():
                    raise Cancelled
                if not os.path.isdir(self.src) or not os.path.isdir(self.dst):
                    raise RuntimeError("來源或備份資料夾已經無法存取（可能是硬碟被拔除），已停止")
                base = st["bytes"]
                it["err"] = None
                try:
                    archived += self._one(it, batch)
                    it["done"] = True
                    ok += 1
                except Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001
                    it["err"] = str(getattr(e, "strerror", None) or e)[:200]
                    failed += 1
                    log.warning("同步失敗 %s：%s", it["path"], e)
                st["bytes"] = base + (it["size"] if it["type"] != "renamed" else 0)
                st["done"] += 1
        finally:
            st["summary"] = {"ok": ok, "failed": failed, "archived": archived,
                             "archive_dir": os.path.join(self.dst, OLD_DIR, batch) if archived else ""}
            log.info("同步結束：成功 %d、失敗 %d、保留舊檔 %d", ok, failed, archived)
            for lib in cfg.libraries():
                p = lib["photo_dir"]
                if p and any(inside(r, p) or inside(p, r) for r in (self.src, self.dst)):
                    scanners.request(lib["id"])

    def _one(self, it: dict, batch: str) -> int:
        typ = it["type"]
        if typ == "renamed":
            old, new = os.path.join(self.dst, it["dst_path"]), os.path.join(self.dst, it["path"])
            self._unchanged(old, it["dst_size"], it["dst_mtime"])
            if os.path.exists(new):
                raise RuntimeError("備份的目標位置已經有其他檔案")
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.rename(old, new)
            return 0
        a, b = (self.dst, self.src) if typ == "extra" else (self.src, self.dst)
        src = os.path.join(a, it["path"])
        dst = os.path.join(b, it["dst_path"] if typ == "changed" else it["path"])
        self._unchanged(src, it["size"], it["mtime"])
        if typ == "changed":
            self._unchanged(dst, it["dst_size"], it["dst_mtime"])
        elif os.path.exists(dst):
            raise RuntimeError("目標位置已經有檔案，請重新比對")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + PART
        try:
            self._copy(src, tmp, it["size"])
            if typ != "changed":
                os.rename(tmp, dst)                              # 目標若突然出現檔案會失敗，不會覆蓋
                return 0
            keep = os.path.join(self.dst, OLD_DIR, batch, it["dst_path"])
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            os.rename(dst, keep)
            try:
                os.rename(tmp, dst)
            except OSError:
                os.rename(keep, dst)                             # 換檔失敗：把舊檔放回原位
                raise
            return 1
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @staticmethod
    def _unchanged(path: str, size: int, mtime: float) -> None:
        try:
            s = os.stat(path)
        except FileNotFoundError:
            raise RuntimeError("檔案已經不在原位，請重新比對") from None
        if s.st_size != size or abs(s.st_mtime - mtime) > 2:
            raise RuntimeError("檔案在比對之後有變動，請重新比對")

    def _copy(self, src: str, tmp: str, size: int) -> None:
        n = 0
        with open(src, "rb") as f, open(tmp, "wb") as g:
            while b := f.read(CHUNK):
                if self._cancel.is_set():
                    raise Cancelled
                g.write(b)
                n += len(b)
                self.state["bytes"] += len(b)
        if n != size or os.path.getsize(tmp) != size:
            raise RuntimeError("複製後的大小不符")
        shutil.copystat(src, tmp)                                # 保留修改時間


_jobs: dict[int, SyncJob] = {}


def job() -> SyncJob:
    return _jobs.setdefault(current_lib(), SyncJob())


def any_copying() -> bool:
    return any(j.state["phase"] == "copy" for j in _jobs.values())


def check_pair(src: str, dst: str) -> tuple[str, str]:
    out = []
    for label, p in (("來源", src), ("備份", dst)):
        p = (p or "").strip().strip('"')
        if not p:
            raise ValueError(f"請選擇{label}資料夾")
        if not os.path.isdir(p):
            raise ValueError(f"找不到{label}資料夾：{p}")
        out.append(os.path.abspath(p))
    if inside(out[0], out[1]) or inside(out[1], out[0]):
        raise ValueError("來源與備份不能是同一個資料夾，也不能互相包含")
    return out[0], out[1]


def start_compare(src: str, dst: str) -> None:
    src, dst = check_pair(src, dst)
    with _start_lock:
        j = job()
        if j.running:
            raise RuntimeError("比對或同步正在進行中")
        cfg.set_library(current_lib(), sync_src=src, sync_dst=dst)
        j.compare(src, dst)


def start_run(token: int, ids: list[int] | None, types: list[str] | None) -> int:
    from . import organize

    with _start_lock:
        j = job()
        if j.running or any_copying():
            raise RuntimeError("比對或同步正在進行中")
        if organize.any_running():
            raise RuntimeError("正在整理資料夾，請等整理完成後再同步")
        if token != j.token:
            raise RuntimeError("比對結果已經更新，請重新整理頁面")
        want = {*(ids or ()), *(types or ())}
        todo = [i for i in j.items if not i["done"] and (i["n"] in want or i["type"] in want)]
        if not todo:
            raise RuntimeError("沒有需要同步的檔案")
        j.run(todo)
        return len(todo)


# ---------------------------------------------------------------- 自動同步
def auto_info() -> dict:
    pair = (cfg.library(current_lib()) or {}).get("sync_auto") or {}
    return {"on": bool(pair), "src": pair.get("src", ""), "dst": pair.get("dst", ""), **job().auto}


def set_auto(enabled: bool, src: str, dst: str) -> None:
    """記住打開當時的兩個資料夾；之後手動比對別的資料夾不會影響自動同步。"""
    pair = None
    if enabled:
        src, dst = check_pair(src, dst)
        pair = {"src": src, "dst": dst}
    cfg.set_library(current_lib(), sync_auto=pair)
    job().auto = {}


def _wait(j: SyncJob) -> None:
    while j.running:
        time.sleep(0.5)
    if j.state["error"]:
        raise RuntimeError(j.state["error"])


def _fresh(path: str) -> bool:
    try:
        return time.time() - os.stat(path).st_ctime < AUTO_FRESH
    except OSError:
        return True


def auto_once() -> bool:
    """對目前的使用者自動同步一次；現在不適合執行就回傳 False，稍後再試。"""
    pair = (cfg.library(current_lib()) or {}).get("sync_auto")
    if not pair:
        return False
    j = job()
    note = ""
    ok = failed = 0
    try:
        src, dst = check_pair(pair["src"], pair["dst"])
        with _start_lock:
            looking = not j.by_auto and time.time() - (j.state["compared_at"] or 0) < 1800
            if j.running or any_copying() or looking:            # 使用者正在看手動比對的結果，不要換掉
                return False
            j.compare(src, dst, auto=True)
        _wait(j)
        todo = [i for i in j.items if i["type"] in ("missing", "changed", "renamed") and not i.get("dst_newer")
                and not _fresh(os.path.join(src, i["path"]))]
        if sum(i["type"] == "changed" for i in todo) > AUTO_CHANGED_MAX:
            todo = [i for i in todo if i["type"] != "changed"]
            note = "有很多檔案的內容變了，為了安全沒有自動更新，請按「開始比對」確認"
        if todo:
            start_run(j.token, [i["n"] for i in todo], None)
            _wait(j)
            ok, failed = j.state["summary"]["ok"], j.state["summary"]["failed"]
            if failed:
                note = f"{failed} 個檔案沒有成功，下次會再試"
    except (ValueError, RuntimeError) as e:                       # 例如備份硬碟沒有接上
        note = str(e)
    j.auto = {"at": time.time(), "copied": ok, "note": note}
    if note:
        log.warning("自動同步：%s", note)
    return True


def auto_loop() -> None:
    time.sleep(180)
    last: dict[int, float] = {}
    while True:
        for lib in cfg.libraries():
            if time.time() - last.get(lib["id"], 0) < AUTO_EVERY:
                continue
            try:
                with use_lib(lib["id"]):
                    if auto_once():
                        last[lib["id"]] = time.time()
            except Exception:  # noqa: BLE001
                last[lib["id"]] = time.time()
                log.exception("自動同步失敗")
        time.sleep(60)
