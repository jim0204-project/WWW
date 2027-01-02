"""用一句話找照片內容（狗、白色汽車…）：把字轉成和照片同一套的 CLIP 特徵，找最像的。

照片的特徵在分類時就算好了（categories.py），這裡只算搜尋的字。模型只懂英文，中文先用對照表和字典換成英文。
"""
from __future__ import annotations

import logging
import re
import threading
import time
import zlib
from functools import lru_cache

import numpy as np

from . import db
from .config import MODELS, ROOT, current_lib
from .vec import unit, units

log = logging.getLogger("www.search")

MODEL = MODELS / "clip_vitb16_text.onnx"
FULL = MODELS / "clip_vitb16_text_full.onnx"           # 有完整版就用完整版，比較準
MERGES = MODELS / "clip_merges.txt"
WORDS = ROOT / "assets" / "zh_words.txt"
DICT = ROOT / "assets" / "models" / "zh_en.npz"
TEMPLATES = ("a photo of {}", "a photo of a {}", "{}", "a close-up photo of {}")
NEUTRAL = ("a photo", "an image", "a picture of something", "a photo of an object", "a photo of a place", "a photo of people", "a screenshot")
MOST = 200                        # 最多列出幾張
KEEP = 300                        # 特徵放在記憶體裡幾秒沒用就丟掉


# ---------------------------------------------------------------- 中文 → 英文
@lru_cache(1)
def _common() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in WORDS.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            zh, en = line.split("=", 1)
            out.update(dict.fromkeys(zh.split(), en.strip()))
    return out


@lru_cache(1)
def _words() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with np.load(DICT) as z:
            for line in zlib.decompress(z["data"].tobytes()).decode("utf-8").split("\n"):
                k, v = line.split("\t")
                out[k.replace("賬", "帳")] = v
    except (OSError, ValueError, KeyError):
        log.warning("找不到中英字典")
    return out | _common()


def visual(query: str) -> bool:
    """每個詞都是看得到的東西（在常用詞裡）：先顯示照片內容，不是先找文字。"""
    en, lost = english(query)
    parts = re.findall(r"[\u3400-\u9fff]+", query)
    if not parts:
        have = {w for v in _common().values() for w in v.lower().split()}
        return bool(en) and all(w.lower() in have for w in en.split())
    common, words = _common(), _words()
    for part in parts:
        i = 0
        while i < len(part):
            n = next((n for n in range(min(6, len(part) - i), 0, -1) if part[i:i + n] in words), 0)
            if not n or part[i:i + n] not in common:
                return False
            i += n
    return bool(en) and not lost


def english(query: str) -> tuple[str, list[str]]:
    """→ (英文, 查不到的字)。中文取最長的詞；夾雜的英文照用。"""
    words, out, lost = _words(), [], []
    for part in re.findall(r"[\u3400-\u9fff]+|[A-Za-z][A-Za-z'\-]*|\d+", query.replace("臺", "台")):
        if not re.match(r"[\u3400-\u9fff]", part):
            out.append(words.get(part.lower(), part))
            continue
        i = 0
        while i < len(part):
            n = next((n for n in range(min(6, len(part) - i), 0, -1) if part[i:i + n] in words), 0)
            if n:
                out.append(words[part[i:i + n]])
            else:
                lost.append(part[i])
            i += n or 1
    return " ".join(x for x in out if x), lost


# ---------------------------------------------------------------- 分詞（和 OpenAI CLIP 相同）
class _Tokens:
    def __init__(self) -> None:
        raw = [*range(33, 127), *range(161, 173), *range(174, 256)]
        chars = raw + [256 + i for i in range(256 - len(raw))]
        self.byte = {b: chr(c) for b, c in zip(raw + [b for b in range(256) if b not in set(raw)], chars)}
        merges = [tuple(x.split()) for x in MERGES.read_text(encoding="utf-8").split("\n")[1:] if x.strip()]
        base = list(self.byte.values())
        vocab = base + [x + "</w>" for x in base] + ["".join(m) for m in merges]
        self.ids = {w: i for i, w in enumerate(vocab)}
        self.rank = {m: i for i, m in enumerate(merges)}
        self.start = len(vocab)

    def _bpe(self, word: str) -> list[str]:
        p = [*word[:-1], word[-1] + "</w>"]
        while len(p) > 1:
            best = min(zip(p, p[1:]), key=lambda x: self.rank.get(x, 1 << 30))
            if best not in self.rank:
                break
            out, i = [], 0
            while i < len(p):
                if i + 1 < len(p) and (p[i], p[i + 1]) == best:
                    out.append(p[i] + p[i + 1])
                    i += 2
                else:
                    out.append(p[i])
                    i += 1
            p = out
        return p

    def encode(self, text: str) -> list[int]:
        ids = []
        for w in re.findall(r"'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|[^\s\w]+", text.lower()):
            ids += [self.ids[x] for x in self._bpe("".join(self.byte[b] for b in w.encode("utf-8")))]
        return [self.start, *ids[:75], self.start + 1]


class Engine:
    def __init__(self) -> None:
        self._sess = None
        self._tok: _Tokens | None = None
        self._neutral: np.ndarray | None = None
        self._lock = threading.Lock()
        self._mat: dict[int, tuple] = {}         # 照片庫 → (版本, 編號, 特徵, 上次使用)
        self._hits: dict[tuple, tuple] = {}

    @property
    def available(self) -> bool:
        return (FULL.exists() or MODEL.exists()) and MERGES.exists()

    def _embed(self, texts: list[str]) -> np.ndarray:
        if self._sess is None:
            import onnxruntime as ort

            so = ort.SessionOptions()
            so.intra_op_num_threads = 4
            so.log_severity_level = 3
            self._tok = _Tokens()
            self._sess = ort.InferenceSession(str(FULL if FULL.exists() else MODEL), sess_options=so, providers=["CPUExecutionProvider"])
            n = self._sess.get_inputs()[0].shape[1]
            self._pad = n if isinstance(n, int) else 0
        ids = [self._tok.encode(t) for t in texts]
        ids = [x + [0] * (self._pad - len(x)) for x in ids]
        out = [unit(self._sess.run(None, {"input_ids": np.array([x], np.int64)})[0][0]) for x in ids]
        return np.stack(out)

    def vector(self, text: str) -> np.ndarray:
        """這句話的特徵，扣掉「隨便一張照片」都有的部分。"""
        with self._lock:
            if self._neutral is None:
                self._neutral = self._embed(list(NEUTRAL))
            return unit(self._embed([t.format(text) for t in TEMPLATES]).mean(0))

    def _matrix(self) -> tuple[np.ndarray, np.ndarray]:
        lib, now = current_lib(), time.time()
        ver = tuple(db.q1("SELECT COUNT(*), COALESCE(SUM(media_id), 0) FROM media_emb"))
        for k in [k for k, v in self._mat.items() if now - v[3] > KEEP and k != lib]:
            del self._mat[k]
        have = self._mat.get(lib)
        if not have or have[0] != ver or now - have[3] > KEEP:
            rows = db.q("SELECT media_id, emb FROM media_emb WHERE emb IS NOT NULL ORDER BY media_id")
            ids = np.array([r["media_id"] for r in rows], np.int64)
            have = (ver, ids, units(rows) if rows else np.zeros((0, 512), np.float32), now)
        self._mat[lib] = (*have[:3], now)
        return have[1], have[2]

    def scores(self, text: str) -> tuple[np.ndarray, np.ndarray]:
        v = self.vector(text)
        ids, mat = self._matrix()
        return ids, mat @ v - (mat @ self._neutral.T).mean(1) * 0.5

    def rank(self, text: str, allowed: list[int] | None, key=None) -> list[int]:
        """最像的照片編號，從最像的排起。allowed：只在這些裡面找。"""
        key = (current_lib(), text, key)
        hit = self._hits.get(key)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        ids, s = self.scores(text)
        cut = self.cutoff(s)
        if allowed is not None:
            ok = np.isin(ids, np.array(allowed, np.int64))
            ids, s = ids[ok], s[ok]
        order = np.argsort(-s)[:MOST]
        out = [int(i) for i, x in zip(ids[order], s[order]) if x >= cut]
        if len(self._hits) > 50:
            self._hits.clear()
        self._hits[key] = (time.time(), out)
        return out

    @staticmethod
    def cutoff(s: np.ndarray) -> float:
        """整個照片庫裡明顯比一般照片像、而且離最像的不太遠，才算找到。"""
        if not len(s):
            return 0.0
        top = float(np.sort(s)[-min(5, len(s)):].mean())
        return max(float(s.mean() + 2.2 * s.std()), top - 0.045)


engine = Engine()
