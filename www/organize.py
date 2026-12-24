"""整理資料夾：依拍攝時間搬到「年 / 月」子資料夾，並改名為「年_月_日_時_分」。

  例：2026/12/2026_12_22_22_43.jpg
  同一分鐘有多個檔案時：2026_12_22_22_43_01.jpg、2026_12_22_22_43_02.mov …

安全措施
  * 只做「搬移 / 改名」，絕不覆蓋、絕不刪除任何照片影片。
  * 每一筆搬移都寫入紀錄，可以整批復原。
  * 目標位置已有別的檔案時自動換下一個編號。
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import Counter

from . import db
from .config import bind_lib, current_lib
from .scanner import scanner

log = logging.getLogger("www.organize")

TMP_DIR = "_www_tmp"

_states: dict[int, dict] = {}


def st() -> dict:
    """目前這位使用者的整理進度。"""
    return _states.setdefault(current_lib(), {"running": False, "action": None, "done": 0, "total": 0, "errors": [],
                                              "summary": None, "finished_at": None})


def any_running() -> bool:
    return any(s["running"] for s in list(_states.values()))


_lock = threading.Lock()


def _stem(taken_at: str) -> str:
    return re.sub(r"[-: ]", "_", taken_at[:16])


def build_plan(include_estimated: bool = True) -> dict:
    rows = db.q("SELECT id, path, ext, taken_at, taken_src FROM media ORDER BY taken_at, name, id")
    groups: dict[str, list] = {}
    stay: set[str] = set()
    skipped = estimated = 0
    for r in rows:
        if r["taken_src"] == "mtime":
            if not include_estimated:
                skipped += 1
                stay.add(r["path"].lower())
                continue
            estimated += 1
        groups.setdefault(_stem(r["taken_at"]), []).append(r)

    moves: list[dict] = []
    unchanged = 0
    targets: set[str] = set()
    for stem, items in groups.items():
        folder = f"{stem[0:4]}/{stem[5:7]}"
        width = max(2, len(str(len(items))))
        n = 0
        for r in items:
            ext = (r["ext"] or os.path.splitext(r["path"])[1]).lower()
            while True:
                n += 1
                name = f"{stem}{ext}" if len(items) == 1 and n == 1 else f"{stem}_{n:0{width}d}{ext}"
                new = f"{folder}/{name}"
                low = new.lower()
                # 檔名（不含副檔名）在同一資料夾內不可重複，也不能撞到不搬動的檔案
                if low not in targets and low not in stay:
                    break
            targets.add(low)
            if new == r["path"]:
                unchanged += 1
            else:
                moves.append({"id": r["id"], "old": r["path"], "new": new})
    by_year = Counter(r["taken_at"][:4] for r in rows)
    return {"total": len(rows), "moves": moves, "unchanged": unchanged, "estimated": estimated,
            "skipped": skipped, "folders": len({m["new"].rsplit("/", 1)[0] for m in moves}),
            "by_year": sorted(by_year.items(), reverse=True)}


def preview(include_estimated: bool = True) -> dict:
    plan = build_plan(include_estimated)
    moves = plan.pop("moves")
    return {**plan, "to_move": len(moves), "samples": moves[:300]}


def _same(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _free_name(root: str, rel: str, taken: set[str]) -> str:
    """目標已被不相干的檔案佔用時，換下一個可用編號。"""
    folder, name = rel.rsplit("/", 1)
    stem, ext = os.path.splitext(name)
    parts = stem.split("_")
    base = "_".join(parts[:5])
    n = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
    while True:
        n += 1
        cand = f"{folder}/{base}_{n:02d}{ext}"
        if cand.lower() not in taken and not os.path.exists(os.path.join(root, cand)):
            return cand


def _prune_dirs(root: str, dirs: set[str]) -> int:
    """移除搬空的資料夾（只刪真正空的，不動任何檔案）。"""
    removed = 0
    root_n = os.path.normcase(os.path.abspath(root))
    for d in sorted(dirs, key=len, reverse=True):
        cur = os.path.abspath(os.path.join(root, d))
        while os.path.normcase(cur) != root_n and os.path.normcase(cur).startswith(root_n):
            try:
                os.rmdir(cur)
                removed += 1
            except OSError:
                break
            cur = os.path.dirname(cur)
    return removed


def _run(fn, *args) -> None:
    """執行整理或復原，期間不讓別人動照片資料夾；fn 回傳摘要，錯誤訊息放進 errors。"""
    errors: list[str] = []
    try:
        root = scanner.root()
        if root is None:
            errors.append("找不到照片資料夾")
            return
        with scanner.lib_lock:
            summary = fn(str(root), errors, *args)
        st().update(summary={**summary, "failed": len(errors)})
        log.info("整理／復原完成：%s", st()["summary"])
    except Exception as e:  # noqa: BLE001
        log.exception("organize failed")
        errors.append(f"發生錯誤：{e}")
    finally:
        st().update(running=False, errors=errors[:200], finished_at=time.time())
        scanner.request()


def _apply(root: str, errors: list[str], include_estimated: bool) -> dict:
    batch = time.strftime("%Y%m%d_%H%M%S")
    plan = build_plan(include_estimated)
    pending = [dict(m, cur=m["old"]) for m in plan["moves"]]
    st().update(total=len(pending), done=0)
    waiting = {m["cur"].lower() for m in pending}          # 還沒搬走的檔案佔著的位置
    taken = {m["new"].lower() for m in pending}
    moved = 0

    def move(m: dict, to: str) -> bool:
        """搬到 to；失敗就記下原因並放棄這個檔案。"""
        waiting.discard(m["cur"].lower())
        try:
            os.makedirs(os.path.dirname(os.path.join(root, to)), exist_ok=True)
            os.rename(os.path.join(root, m["cur"]), os.path.join(root, to))
            return True
        except OSError as e:
            errors.append(f"{m['cur']}：{e.strerror or e}")
            pending.remove(m)
            return False

    while pending:
        progress = False
        for m in list(pending):
            src, dst = os.path.join(root, m["cur"]), os.path.join(root, m["new"])
            if not os.path.exists(src):
                errors.append(f"找不到檔案：{m['cur']}")
                pending.remove(m)
                waiting.discard(m["cur"].lower())
                progress = True
                continue
            if os.path.exists(dst) and not _same(src, dst):
                if m["new"].lower() in waiting:
                    continue                               # 目標還被另一個待搬的檔案佔著，稍後再試
                taken.discard(m["new"].lower())
                m["new"] = _free_name(root, m["new"], taken)
                taken.add(m["new"].lower())
            progress = True
            if move(m, m["new"]):
                db.relocate(m["id"], m["new"], ("INSERT INTO organize_log(batch, media_id, old_path, new_path, ts) VALUES(?,?,?,?,?)",
                                                (batch, m["id"], m["old"], m["new"], time.time())))
                pending.remove(m)
                moved += 1
                st()["done"] = moved
        if pending and not progress:                       # 互相佔用彼此目標的循環：先把其中一個移到暫存資料夾
            m = pending[0]
            tmp = f"{TMP_DIR}/{m['id']}{os.path.splitext(m['cur'])[1]}"
            if move(m, tmp):
                db.execute("UPDATE media SET path=? WHERE id=?", (tmp, m["id"]))
                m["cur"] = tmp
                waiting.add(tmp.lower())
    removed = _prune_dirs(root, {os.path.dirname(m["old"]) for m in plan["moves"] if "/" in m["old"]} | {TMP_DIR})
    return {"batch": batch, "moved": moved, "removed_dirs": removed, "unchanged": plan["unchanged"], "skipped": plan["skipped"]}


def _undo(root: str, errors: list[str], batch: str) -> dict:
    pending = db.q("SELECT id, media_id, old_path, new_path FROM organize_log WHERE batch=? AND undone=0 ORDER BY id DESC", (batch,))
    st().update(total=len(pending), done=0)
    dirs = {os.path.dirname(r["new_path"]) for r in pending}
    restored = 0
    for _ in range(3):                                     # 多跑幾輪以處理互相佔用的情況
        rest = []
        for r in pending:
            src, dst = os.path.join(root, r["new_path"]), os.path.join(root, r["old_path"])
            if not os.path.exists(src):
                errors.append(f"找不到檔案：{r['new_path']}")
                continue
            if os.path.exists(dst) and not _same(src, dst):
                rest.append(r)
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.rename(src, dst)
            except OSError as e:
                errors.append(f"{r['new_path']}：{e.strerror or e}")
                continue
            db.relocate(r["media_id"], r["old_path"], ("UPDATE organize_log SET undone=1 WHERE id=?", (r["id"],)))
            restored += 1
            st()["done"] = restored
        if not rest or len(rest) == len(pending):
            errors += [f"原位置已有其他檔案：{r['old_path']}" for r in rest]
            break
        pending = rest
    _prune_dirs(root, dirs)
    return {"batch": batch, "restored": restored}


def start(action: str, include_estimated: bool = True) -> bool:
    from . import syncer

    if syncer.any_copying():
        return False
    with _lock:
        if st()["running"]:
            return False
        st().update(running=True, action=action, done=0, total=0, errors=[], summary=None, finished_at=None)
    job = (_apply, include_estimated)
    if action == "undo":
        batch = last_batch()
        if not batch:
            st().update(running=False, errors=["沒有可以復原的整理紀錄"], finished_at=time.time())
            return False
        job = (_undo, batch["batch"])
    threading.Thread(target=bind_lib(_run), args=job, daemon=True, name=f"organize-{action}").start()
    return True


def last_batch() -> dict | None:
    r = db.q1("SELECT batch, COUNT(*) n, MIN(ts) ts FROM organize_log WHERE undone=0 "
              "GROUP BY batch ORDER BY batch DESC LIMIT 1")
    return {"batch": r["batch"], "count": r["n"], "ts": r["ts"]} if r else None
