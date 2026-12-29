"""重複 / 相似項目與大檔案。"""
from __future__ import annotations

import numpy as np
from PIL import Image

from . import db, imaging, twins
from .vec import find

COLS = "id, path, name, ext, kind, size, width, height, duration, vcodec, taken_at, taken_src, sha, dhash, twin_of"
HAMMING_MAX = 4
SIG_DIFF_MAX = 9.0      # 兩張縮圖（16x16 彩色）平均每個色階差異上限（0~255）

_sig_cache: dict[int, np.ndarray | None] = {}


def _signature(mid: int) -> np.ndarray | None:
    """用縮圖算出 16x16 的彩色特徵，用來確認兩張圖的內容（含顏色）真的幾乎一樣。"""
    if mid in _sig_cache:
        return _sig_cache[mid]
    try:
        with Image.open(imaging.thumb_path(mid)) as im:
            sig = np.asarray(im.convert("RGB").resize((16, 16), Image.BILINEAR), dtype=np.int16).ravel()
    except Exception:  # noqa: BLE001
        sig = None
    if len(_sig_cache) > 300_000:
        _sig_cache.clear()
    _sig_cache[mid] = sig
    return sig


def _really_similar(a: int, b: int) -> bool:
    sa, sb = _signature(a), _signature(b)
    if sa is None or sb is None:
        return False
    return float(np.abs(sa - sb).mean()) <= SIG_DIFF_MAX


def _item(r) -> dict:
    return {"id": r["id"], "path": r["path"], "name": r["name"], "kind": r["kind"], "size": r["size"],
            "w": r["width"], "h": r["height"], "dur": r["duration"], "taken_at": r["taken_at"]}


def _group(rows: list) -> dict:
    """建議保留最像原檔的那一份，排在最前面。"""
    rows = sorted(rows, key=twins.rank, reverse=True)
    return {"items": [_item(r) for r in rows], "keep": rows[0]["id"], "waste": sum(r["size"] for r in rows[1:])}


def _why(rows: list) -> str:
    def differ(*cols) -> bool:
        return len({tuple(r[c] for c in cols) for r in rows}) > 1

    if rows[0]["sha"] and not differ("sha"):
        return "內容完全相同"
    if differ("ext") or (rows[0]["kind"] and differ("vcodec")):
        return "格式不同"
    return "尺寸不同" if differ("width", "height") else "重新存檔過"


def same_groups() -> list[dict]:
    """同一張照片（影片）存了好幾份。"""
    fam: dict[int, list] = {}
    for r in db.q(f"SELECT {COLS} FROM media WHERE twin_of IS NOT NULL OR id IN (SELECT twin_of FROM media WHERE twin_of IS NOT NULL)"):
        fam.setdefault(r["twin_of"] or r["id"], []).append(r)
    return sorted(({**_group(rows), "why": _why(rows)} for rows in fam.values() if len(rows) > 1), key=lambda g: g["waste"], reverse=True)


def similar_groups() -> list[dict]:
    """畫面幾乎相同但檔案不同（縮小、重新壓縮、通訊軟體轉存的版本）。"""
    rows = db.q(f"SELECT {COLS} FROM media WHERE dhash IS NOT NULL AND dhash NOT IN (0, -1) ORDER BY id")
    n = len(rows)
    if n < 2:
        return []
    h = np.fromiter((r["dhash"] for r in rows), dtype=np.int64, count=n).view(np.uint64)
    kind = np.fromiter((r["kind"] for r in rows), dtype=np.int8, count=n)
    dur = np.fromiter((r["duration"] or 0.0 for r in rows), dtype=np.float64, count=n)
    parent = np.arange(n)

    # 把 64 位元切成 5 段；漢明距離 ≤ 4 的兩張圖至少有一段完全相同
    for shift, bits in ((0, 13), (13, 13), (26, 13), (39, 13), (52, 12)):
        band = ((h >> np.uint64(shift)) & np.uint64((1 << bits) - 1)).astype(np.int64)
        order = np.argsort(band, kind="stable")
        sb = band[order]
        starts = np.nonzero(np.diff(sb, prepend=-1))[0]
        ends = np.append(starts[1:], n)
        for s, e in zip(starts, ends):
            if e - s < 2:
                continue
            idx = order[s:e]
            for a0 in range(0, idx.size, 1500):
                a = idx[a0:a0 + 1500]
                x = np.bitwise_count(h[a][:, None] ^ h[idx][None, :])
                ii, jj = np.nonzero(x <= HAMMING_MAX)
                for i, j in zip(a[ii], idx[jj]):
                    if i >= j:
                        continue
                    if kind[i] != kind[j] or (kind[i] == 1 and abs(dur[i] - dur[j]) > 1.0):
                        continue
                    ri, rj = find(parent, int(i)), find(parent, int(j))
                    if ri != rj and _really_similar(rows[int(i)]["id"], rows[int(j)]["id"]):
                        parent[rj] = ri
    comp: dict[int, list[int]] = {}
    for i in range(n):
        comp.setdefault(find(parent, i), []).append(i)
    out = []
    for members in comp.values():
        if len(members) < 2:
            continue
        if len({rows[i]["twin_of"] or rows[i]["id"] for i in members}) == 1:
            continue                                   # 已列在「同一張」
        out.append(_group([rows[i] for i in members]))
    return sorted(out, key=lambda g: g["waste"], reverse=True)


def largest(kind: int | None, offset: int, limit: int) -> dict:
    where, params = ("", []) if kind is None else ("WHERE kind=?", [kind])
    total, size = db.q1(f"SELECT COUNT(*), COALESCE(SUM(size), 0) FROM media {where}", params)
    rows = db.q(f"SELECT {COLS} FROM media {where} ORDER BY size DESC, id LIMIT ? OFFSET ?", params + [limit, offset])
    return {"total": total, "total_size": size, "items": [_item(r) for r in rows]}
