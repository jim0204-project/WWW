"""特徵向量與分組的小工具。"""
from __future__ import annotations

import numpy as np


def unpack(rows) -> np.ndarray:
    """資料庫裡存的特徵（float16）→ 每列一筆的矩陣。"""
    return np.frombuffer(b"".join(r["emb"] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32)


def unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-6)


def units(rows) -> np.ndarray:
    e = unpack(rows)
    return e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-6)


def find(parent, x: int) -> int:
    """併查集：找出 x 所在那一群的代表。"""
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return int(x)
