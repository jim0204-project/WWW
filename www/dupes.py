"""重複 / 相似項目與大檔案。"""
from __future__ import annotations

import numpy as np
from PIL import Image

from . import db, imaging

COLS = "id, path, name, kind, size, width, height, duration, taken_at, sha, dhash"
HAMMING_MAX = 4
SIG_DIFF_MAX = 9.0      # 兩張縮圖（16x16 彩色）平均每個色階差異上限（0~255）

_sig_cache: dict[int, np.ndarray | None] = {}


def _signature(mid: int) -> np.ndarray | None:
    """用縮圖算出 16x16 的彩色特徵，用來確認兩張圖的內容（含顏色）真的幾乎一樣。"""
    if mid in _sig_cache:
        return _sig_cache[mid]
    sig = None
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


def _keep_index(items: list[dict]) -> int:
    """建議保留哪一個：解析度最高 → 檔案最大 → 路徑最短。"""
    best = max(range(len(items)), key=lambda i: ((items[i]["w"] or 0) * (items[i]["h"] or 0), items[i]["size"],
                                                 -len(items[i]["path"]), -i))
    return best


def exact_groups() -> list[dict]:
    rows = db.q(f"SELECT {COLS} FROM media WHERE sha IN (SELECT sha FROM media WHERE sha IS NOT NULL "
                "GROUP BY sha HAVING COUNT(*) > 1) ORDER BY size DESC, sha, length(path), path")
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["sha"], []).append(_item(r))
    out = []
    for items in groups.values():
        # 內容完全相同：保留路徑最短（通常是最原始的位置）的那一個
        out.append({"items": items, "keep": items[0]["id"], "waste": sum(i["size"] for i in items[1:])})
    out.sort(key=lambda g: g["waste"], reverse=True)
    return out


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

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return int(x)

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
                    ri, rj = find(int(i)), find(int(j))
                    if ri != rj and _really_similar(rows[int(i)]["id"], rows[int(j)]["id"]):
                        parent[rj] = ri
    comp: dict[int, list[int]] = {}
    for i in range(n):
        comp.setdefault(find(i), []).append(i)
    out = []
    for members in comp.values():
        if len(members) < 2:
            continue
        shas = {rows[i]["sha"] for i in members}
        if len(shas) == 1 and None not in shas:
            continue                                   # 全部是完全相同的檔案 → 已列在「完全相同」
        items = [_item(rows[i]) for i in members]
        items.sort(key=lambda it: ((it["w"] or 0) * (it["h"] or 0), it["size"]), reverse=True)
        k = _keep_index(items)
        out.append({"items": items, "keep": items[k]["id"],
                    "waste": sum(it["size"] for n_, it in enumerate(items) if n_ != k)})
    out.sort(key=lambda g: g["waste"], reverse=True)
    return out


def largest(kind: int | None, offset: int, limit: int) -> dict:
    where, params = "", []
    if kind is not None:
        where, params = "WHERE kind=?", [kind]
    total = db.val(f"SELECT COUNT(*) FROM media {where}", params, 0)
    total_size = db.val(f"SELECT COALESCE(SUM(size), 0) FROM media {where}", params, 0)
    rows = db.q(f"SELECT {COLS} FROM media {where} ORDER BY size DESC, id LIMIT ? OFFSET ?", params + [limit, offset])
    return {"total": total, "total_size": total_size, "items": [_item(r) for r in rows]}
