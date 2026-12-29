"""同一張照片（影片）存了好幾份：完全相同的檔案，或只是格式、大小不同的版本。

每一組挑一份當代表（twin_of 是空的），其他份的 twin_of 記著代表的編號；瀏覽時只顯示代表，檔案都不會動。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np
from PIL import Image

from . import db, imaging
from .config import RAW_EXT
from .dates import GUESSED, SURE, write
from .vec import find

SHOWN = "m.twin_of IS NULL"
SHOWN_FACE = "media_id NOT IN (SELECT id FROM media WHERE twin_of IS NOT NULL)"
HAMMING_MAX = 8
BLOCK_MAX = 6.0        # 照片：縮成 16x16 格後差最多的那一格（0~255）。轉檔、縮小的在 7 以下，連拍的至少 8.5
RANK_MIN = 0.98        # 影片：明暗順序的相關程度（HDR 轉檔後顏色差很多，不能直接比顏色）
SIDE = 32
FORMAT = {".heic": 1, ".heif": 1, **dict.fromkeys(RAW_EXT, 2)}      # 這些格式只會是原檔，不會是轉檔出來的

_lock = threading.Lock()
_pics: dict[int, tuple[float, np.ndarray | None]] = {}


def rank(r) -> tuple:
    """越大越像原檔：解析度 → 原始格式 → 日期是使用者改過的、檔案記著的 → 檔案大小 → 路徑短。"""
    return ((r["width"] or 0) * (r["height"] or 0), FORMAT.get(r["ext"], int(r["vcodec"] == "hevc")),
            2 if r["taken_src"] == "manual" else int(r["taken_src"] in SURE),
            r["size"], -len(r["path"]), -r["id"])


def _load(r) -> None:
    if _pics.get(r["id"], (None,))[0] == r["mtime"]:
        return
    try:
        with Image.open(imaging.thumb_path(r["id"])) as im:
            pic = np.asarray(im.convert("RGB").resize((SIDE, SIDE), Image.BOX), dtype=np.uint8)
    except Exception:  # noqa: BLE001
        pic = None
    _pics[r["id"]] = (r["mtime"], pic)


def _order(x: np.ndarray) -> np.ndarray:
    return np.argsort(np.argsort(x.mean(2).ravel(), kind="stable"))


def _same(a, b) -> bool:
    x, y = _pics[a["id"]][1], _pics[b["id"]][1]
    if x is None or y is None:
        return False
    if a["kind"]:
        return float(np.corrcoef(_order(x), _order(y))[0, 1]) >= RANK_MIN
    d = np.abs(x.astype(np.int16) - y).mean(2)
    return float(d.reshape(SIDE // 2, 2, SIDE // 2, 2).mean((1, 3)).max()) <= BLOCK_MAX


def _pairs(rows: list) -> list[tuple]:
    """同一秒拍的裡面，輪廓與長寬比都接近的（影片還要一樣長）。"""
    h = np.array([r["dhash"] for r in rows], dtype=np.int64).view(np.uint64)
    out = []
    for i, j in zip(*np.nonzero(np.triu(np.bitwise_count(h[:, None] ^ h[None, :]) <= HAMMING_MAX, 1))):
        a, b = rows[i], rows[j]
        if a["kind"]:
            ok = {a["width"], a["height"]} == {b["width"], b["height"]} and abs((a["duration"] or 0) - (b["duration"] or 0)) <= 0.1
        else:
            ok = abs(np.log((a["width"] / a["height"]) / (b["width"] / b["height"]))) < 0.03
        if ok:
            out.append((a, b))
    return out


def refresh() -> int:
    """重新找出同一張的每一份。回傳有變動的數量。"""
    with _lock:
        cols = "id, path, ext, kind, size, mtime, taken_at, taken_src, width, height, duration, vcodec, dhash, sha"
        near: dict[tuple, list] = {}
        for r in db.q(f"SELECT {cols} FROM media WHERE taken_at IN (SELECT taken_at FROM media WHERE taken_src NOT IN {GUESSED} "
                      f"GROUP BY taken_at HAVING COUNT(*) > 1) AND taken_src NOT IN {GUESSED} "
                      "AND dhash IS NOT NULL AND width > 0 AND height > 0"):
            near.setdefault((r["kind"], r["taken_at"]), []).append(r)
        pairs = [p for rows in near.values() if len(rows) > 1 for p in _pairs(rows)]
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(_load, {r["id"]: r for p in pairs for r in p}.values()))
        pairs = [p for p in pairs if _same(*p)]
        exact: dict[str, list] = {}
        for r in db.q(f"SELECT {cols} FROM media WHERE sha IN (SELECT sha FROM media WHERE sha IS NOT NULL GROUP BY sha HAVING COUNT(*) > 1)"):
            exact.setdefault(r["sha"], []).append(r)
        pairs += [(rows[0], r) for rows in exact.values() for r in rows[1:]]

        items = list({r["id"]: r for p in pairs for r in p}.values())
        at = {r["id"]: k for k, r in enumerate(items)}
        parent = np.arange(len(items))
        for a, b in pairs:
            parent[find(parent, at[b["id"]])] = find(parent, at[a["id"]])
        groups: dict[int, list] = {}
        for k, r in enumerate(items):
            groups.setdefault(find(parent, k), []).append(r)
        want = {}
        for rows in groups.values():
            best = max(rows, key=rank)["id"]
            want.update({r["id"]: best for r in rows if r["id"] != best})
        now = {r["id"]: r["twin_of"] for r in db.q("SELECT id, twin_of FROM media WHERE twin_of IS NOT NULL")}
        upd = [(want.get(i), i) for i in want.keys() | now.keys() if want.get(i) != now.get(i)]
        if upd:
            db.executemany("UPDATE media SET twin_of=? WHERE id=?", upd)
            _bring_faces([i for head, i in upd if head])
        return len(upd)


def _bring_faces(ids: list[int]) -> None:
    """不再顯示的那一份認得出是誰、代表那一份卻沒偵測到的臉 → 補到代表那一份（位置是比例，可以直接用）。"""
    cols = "x, y, w, h, score, size_px, emb, person_id, quality, fake"
    for i in ids:
        for f in db.q(f"SELECT {cols}, (SELECT twin_of FROM media WHERE id=media_id) head FROM faces WHERE media_id=? AND person_id IS NOT NULL", (i,)):
            cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
            if not db.count("faces WHERE media_id=? AND ? BETWEEN x AND x+w AND ? BETWEEN y AND y+h", (f["head"], cx, cy)):
                db.execute(f"INSERT INTO faces(media_id, {cols}) VALUES(?, {db.marks(cols.split(','))})", (f["head"], *tuple(f)[:-1]))


def family(ids: list[int]) -> list[int]:
    """這些項目，加上它們的其他份。"""
    out = dict.fromkeys(ids)
    for s in range(0, len(ids), 400):
        part = ids[s:s + 400]
        k = db.marks(part)
        out.update(dict.fromkeys(db.col(
            f"WITH head AS (SELECT COALESCE(twin_of, id) h FROM media WHERE id IN ({k})) "
            "SELECT id FROM media WHERE id IN (SELECT h FROM head) OR twin_of IN (SELECT h FROM head)", part)))
    return list(out)


def share_date(ids: list[int]) -> None:
    """修改日期後，其他份也改成一樣的日期（不然就不算同一秒，又會分開顯示）。"""
    for s in range(0, len(ids), 400):
        part = ids[s:s + 400]
        write([(datetime.fromisoformat(r["taken_at"]), r["taken_src"], r["id"]) for r in db.q(
            "SELECT t.id, p.taken_at, p.taken_src FROM media p JOIN media t ON t.twin_of = COALESCE(p.twin_of, p.id) OR t.id = p.twin_of "
            f"WHERE t.id != p.id AND p.id IN ({db.marks(part)})", part)])
