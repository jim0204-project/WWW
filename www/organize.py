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
import threading
import time

from . import db
from .config import bind_lib, cfg, current_lib
from .scanner import media_kind, scanner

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
    return f"{taken_at[0:4]}_{taken_at[5:7]}_{taken_at[8:10]}_{taken_at[11:13]}_{taken_at[14:16]}"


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
    by_year: dict[str, int] = {}
    for r in rows:
        by_year[r["taken_at"][0:4]] = by_year.get(r["taken_at"][0:4], 0) + 1
    return {"total": len(rows), "moves": moves, "unchanged": unchanged, "estimated": estimated,
            "skipped": skipped, "folders": len({m["new"].rsplit("/", 1)[0] for m in moves}),
            "by_year": sorted(by_year.items(), reverse=True)}


def preview(include_estimated: bool = True) -> dict:
    plan = build_plan(include_estimated)
    out = {k: v for k, v in plan.items() if k != "moves"}
    out["to_move"] = len(plan["moves"])
    out["samples"] = plan["moves"][:300]
    return out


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


def _run_apply(include_estimated: bool) -> None:
    root_p = scanner.root()
    if root_p is None:
        st().update(running=False, errors=["找不到照片資料夾"], finished_at=time.time())
        return
    root = str(root_p)
    errors: list[str] = []
    moved = 0
    batch = time.strftime("%Y%m%d_%H%M%S")
    try:
        with scanner.lib_lock:
            plan = build_plan(include_estimated)
            pending = [dict(m, cur=m["old"]) for m in plan["moves"]]
            st().update(total=len(pending), done=0)
            src_lower = {m["cur"].lower() for m in pending}
            taken = {m["new"].lower() for m in pending}
            src_dirs = {os.path.dirname(m["old"]) for m in pending if "/" in m["old"]}
            c = db.conn()

            def commit_move(m: dict, dst_rel: str) -> None:
                with db.wlock:
                    c.execute("UPDATE media SET path=?, name=?, ext=? WHERE id=?",
                              (dst_rel, os.path.basename(dst_rel), os.path.splitext(dst_rel)[1].lower(), m["id"]))
                    c.execute("INSERT INTO organize_log(batch, media_id, old_path, new_path, ts) VALUES(?,?,?,?,?)",
                              (batch, m["id"], m["old"], dst_rel, time.time()))
                    c.commit()

            while pending:
                progress = False
                for m in list(pending):
                    src = os.path.join(root, m["cur"])
                    if not os.path.exists(src):
                        errors.append(f"找不到檔案：{m['cur']}")
                        pending.remove(m)
                        src_lower.discard(m["cur"].lower())
                        progress = True
                        continue
                    dst = os.path.join(root, m["new"])
                    if os.path.exists(dst) and not _same(src, dst):
                        if m["new"].lower() in src_lower:
                            continue                    # 目標還被另一個待搬的檔案佔著，稍後再試
                        taken.discard(m["new"].lower())
                        m["new"] = _free_name(root, m["new"], taken)
                        taken.add(m["new"].lower())
                        dst = os.path.join(root, m["new"])
                    try:
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        os.rename(src, dst)
                    except OSError as e:
                        errors.append(f"{m['cur']}：{e.strerror or e}")
                        pending.remove(m)
                        src_lower.discard(m["cur"].lower())
                        progress = True
                        continue
                    commit_move(m, m["new"])
                    src_lower.discard(m["cur"].lower())
                    pending.remove(m)
                    moved += 1
                    progress = True
                    st()["done"] = moved
                if pending and not progress:
                    # 互相佔用彼此目標的循環：先把其中一個移到暫存資料夾
                    m = pending[0]
                    tmp_rel = f"{TMP_DIR}/{m['id']}{os.path.splitext(m['cur'])[1]}"
                    try:
                        os.makedirs(os.path.join(root, TMP_DIR), exist_ok=True)
                        os.rename(os.path.join(root, m["cur"]), os.path.join(root, tmp_rel))
                        with db.wlock:
                            c.execute("UPDATE media SET path=? WHERE id=?", (tmp_rel, m["id"]))
                            c.commit()
                        src_lower.discard(m["cur"].lower())
                        m["cur"] = tmp_rel
                        src_lower.add(tmp_rel.lower())
                    except OSError as e:
                        errors.append(f"{m['cur']}：{e.strerror or e}")
                        pending.remove(m)
                        src_lower.discard(m["cur"].lower())
            src_dirs.add(TMP_DIR)
            removed = _prune_dirs(root, src_dirs)
        summary = {"batch": batch, "moved": moved, "failed": len(errors), "removed_dirs": removed,
                   "unchanged": plan["unchanged"], "skipped": plan["skipped"]}
        log.info("整理完成：%s", summary)
        st().update(summary=summary)
    except Exception as e:  # noqa: BLE001
        log.exception("organize failed")
        errors.append(f"發生錯誤：{e}")
    finally:
        st().update(running=False, errors=errors[:200], finished_at=time.time())
        scanner.request()


def _run_undo(batch: str) -> None:
    root_p = scanner.root()
    if root_p is None:
        st().update(running=False, errors=["找不到照片資料夾"], finished_at=time.time())
        return
    root = str(root_p)
    errors: list[str] = []
    restored = 0
    try:
        with scanner.lib_lock:
            rows = db.q("SELECT id, media_id, old_path, new_path FROM organize_log WHERE batch=? AND undone=0 "
                        "ORDER BY id DESC", (batch,))
            st().update(total=len(rows), done=0)
            pending = [dict(r) for r in rows]
            dirs = {os.path.dirname(r["new_path"]) for r in pending}
            c = db.conn()
            for _ in range(3):                          # 多跑幾輪以處理互相佔用的情況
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
                        os.makedirs(os.path.dirname(dst) or root, exist_ok=True)
                        os.rename(src, dst)
                    except OSError as e:
                        errors.append(f"{r['new_path']}：{e.strerror or e}")
                        continue
                    with db.wlock:
                        c.execute("UPDATE media SET path=?, name=?, ext=? WHERE id=?",
                                  (r["old_path"], os.path.basename(r["old_path"]),
                                   os.path.splitext(r["old_path"])[1].lower(), r["media_id"]))
                        c.execute("UPDATE organize_log SET undone=1 WHERE id=?", (r["id"],))
                        c.commit()
                    restored += 1
                    st()["done"] = restored
                if not rest or len(rest) == len(pending):
                    for r in rest:
                        errors.append(f"原位置已有其他檔案：{r['old_path']}")
                    break
                pending = rest
            _prune_dirs(root, dirs)
        st().update(summary={"batch": batch, "restored": restored, "failed": len(errors)})
        log.info("復原完成：%d 個檔案", restored)
    except Exception as e:  # noqa: BLE001
        log.exception("undo failed")
        errors.append(f"發生錯誤：{e}")
    finally:
        st().update(running=False, errors=errors[:200], finished_at=time.time())
        scanner.request()


def start(action: str, include_estimated: bool = True) -> bool:
    from . import syncer

    if syncer.any_copying():
        return False
    with _lock:
        if st()["running"]:
            return False
        st().update(running=True, action=action, done=0, total=0, errors=[], summary=None, finished_at=None)
    if action == "apply":
        t = threading.Thread(target=bind_lib(_run_apply), args=(include_estimated,), daemon=True, name="organize")
    else:
        batch = last_batch()
        if not batch:
            st().update(running=False, errors=["沒有可以復原的整理紀錄"], finished_at=time.time())
            return False
        t = threading.Thread(target=bind_lib(_run_undo), args=(batch["batch"],), daemon=True, name="organize-undo")
    t.start()
    return True


def last_batch() -> dict | None:
    r = db.q1("SELECT batch, COUNT(*) n, MIN(ts) ts FROM organize_log WHERE undone=0 "
              "GROUP BY batch ORDER BY batch DESC LIMIT 1")
    return {"batch": r["batch"], "count": r["n"], "ts": r["ts"]} if r else None


__all__ = ["preview", "start", "st", "last_batch", "media_kind", "cfg"]
