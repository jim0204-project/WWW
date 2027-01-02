"""自動分類（截圖、發票收據、文件、食物…）：完全在這台電腦上執行。

* 影像特徵：OpenAI CLIP ViT-B/16（ONNX），用已經做好的縮圖計算，不必重讀原始檔。
* 截圖判定：①手機寫在檔案裡的截圖標記或檔名 ②畫面頂端有手機狀態列（左邊時間、右邊訊號 / 電量圖示）③影像模型判斷。
  有相機型號的照片一定不是截圖。
* 特徵存進資料庫，規則或分類種類改版時可以直接重算，不必重新分析照片。
"""
from __future__ import annotations

import logging
import os
import threading

import numpy as np
from PIL import Image

from . import db, imaging
from .config import MODELS
from .vec import unpack

log = logging.getLogger("www.categories")

VISUAL = MODELS / "clip_vitb16_visual.onnx"
TEXT = MODELS / "category_text.npz"
RULES = "1"                       # 規則改版時加一，會用存好的特徵重新分類
THRESHOLD = 0.5
SHOT_THRESHOLD = 0.35
BATCH = 16
F_TAG, F_BAR = 1, 2               # media_emb.flags：有截圖標記 / 有手機狀態列

NAMES = {
    "screenshot": "截圖", "receipt": "發票收據", "document": "文件", "card": "證件卡片", "note": "筆記白板",
    "monitor": "翻拍螢幕", "code": "QR code 條碼", "food": "美食", "pet": "寵物", "animal": "動物", "plant": "花草植物",
    "sea": "海邊湖泊", "mountain": "山林風景", "sky": "天空夕陽", "building": "建築街景", "vehicle": "交通工具",
    "product": "商品衣物", "toy": "玩具公仔", "art": "插畫梗圖", "map": "地圖圖表", "sport": "運動表演",
}
NOT_MEMORY = ("screenshot", "receipt", "document", "card", "note", "code")      # 不算回憶，「歷史上的今天」不顯示
PRIORITY = ("screenshot", "receipt", "document")        # 有就顯示，不受最低張數限制

_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
_STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)


def _strip_zone(g: np.ndarray, h: int):
    """狀態列其中一側：底色單純、上面有一排小字或圖示 → (垂直位置, 筆畫數)。"""
    bg = np.median(g)
    d = np.abs(g - bg)
    fg = d > 45
    if (d < 14).mean() < 0.6 or not 0.004 < fg.mean() < 0.4:
        return None
    rows = fg.any(1)
    top = end = int(np.nonzero(rows)[0][0])
    while end + 1 < rows.size and rows[end + 1]:
        end += 1
    if top < 1 or end >= rows.size - 1 or not 0.006 * h <= end - top + 1 <= 0.036 * h:
        return None
    cols = fg[top:end + 1].any(0)
    runs = int(np.count_nonzero(np.diff(np.r_[0, cols.astype(int)]) == 1))
    return ((top + end) / 2 / h, runs) if runs >= 2 and cols.mean() < 0.9 else None


def has_status_bar(im: Image.Image) -> bool:
    """直式畫面的最上方是否有手機狀態列（左：時間；右：4G / Wi-Fi / 電量）。"""
    w, h = im.size
    if h < w * 1.25:
        return False
    g = np.asarray(im.convert("L"), np.int16)[:max(8, int(h * 0.07))]
    left = _strip_zone(g[:, int(w * 0.03):int(w * 0.30)], h)
    right = _strip_zone(g[:, int(w * 0.70):int(w * 0.985)], h)
    return bool(left and right and left[0] < 0.05 and abs(left[0] - right[0]) < 0.012)


def _has_tag(path: str, name: str) -> bool:
    if any(w in name.lower() for w in ("screenshot", "螢幕擷取", "螢幕快照", "截圖")):
        return True
    try:
        with Image.open(path) as im:
            v = im.getexif().get_ifd(0x8769).get(0x9286)
        v = v.decode("latin1") if isinstance(v, bytes) else str(v or "")
        return "Screenshot" in v
    except Exception:  # noqa: BLE001
        return False


def _tensor(im: Image.Image) -> np.ndarray:
    side = max(im.size)
    sq = Image.new("RGB", (side, side), (127, 127, 127))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    a = np.asarray(sq.resize((224, 224), Image.BICUBIC), np.float32) / 255
    return ((a - _MEAN) / _STD).transpose(2, 0, 1)


class Classifier:
    def __init__(self) -> None:
        self._sess = None
        self._keys: list[str] = []
        self._text = None
        self._member = None
        self._lock = threading.Lock()
        self.failed = False

    @property
    def available(self) -> bool:
        return VISUAL.exists() and TEXT.exists() and not self.failed

    def _load_text(self) -> None:
        if self._text is None:
            with np.load(TEXT) as z:
                keys, emb = z["keys"], z["emb"]
            self._keys = list(dict.fromkeys(str(k) for k in keys))
            self._member = np.stack([keys == k for k in self._keys]).astype(np.float32)
            self._text = emb

    def load(self) -> bool:
        with self._lock:
            if self._sess is not None:
                return True
            try:
                import onnxruntime as ort

                so = ort.SessionOptions()
                so.intra_op_num_threads = max(2, min(6, (os.cpu_count() or 4) // 3))
                so.log_severity_level = 3
                self._sess = ort.InferenceSession(str(VISUAL), sess_options=so, providers=["CPUExecutionProvider"])
                self._load_text()
                log.info("分類模型載入完成")
                return True
            except Exception:  # noqa: BLE001
                log.exception("分類模型載入失敗")
                self.failed = True
                return False

    def embed(self, ims: list[Image.Image]) -> np.ndarray:
        x = np.stack([_tensor(i) for i in ims])
        e = self._sess.run([self._sess.get_outputs()[0].name], {self._sess.get_inputs()[0].name: x})[0]
        return e / np.linalg.norm(e, axis=1, keepdims=True)      # 公開下載的那一版沒有先正規化

    def decide(self, emb: np.ndarray, flags: list[int], camera: list[bool]) -> list[str | None]:
        self._load_text()
        s = 100 * emb.astype(np.float32) @ self._text.T
        p = np.exp(s - s.max(1, keepdims=True))
        p = (p / p.sum(1, keepdims=True)) @ self._member.T
        shot = self._keys.index("screenshot")
        out: list[str | None] = []
        for i in range(len(emb)):
            if not camera[i] and (flags[i] or p[i, shot] >= SHOT_THRESHOLD):
                out.append("screenshot")
                continue
            p[i, shot] = 0
            k = int(p[i].argmax())
            key = self._keys[k]
            out.append(key if p[i, k] >= THRESHOLD and key in NAMES else None)
        return out


classifier = Classifier()


def pending() -> list[int]:
    return db.col("SELECT m.id FROM media m WHERE (m.processed & 1) AND NOT EXISTS"
                  "(SELECT 1 FROM media_emb e WHERE e.media_id=m.id) ORDER BY m.kind, m.taken_at DESC")      # 影片用封面算特徵（搜尋用），不分類


def classify_batch(root: str, ids: list[int]) -> None:
    rows = db.q(f"SELECT id, path, name, camera, kind FROM media WHERE id IN ({db.marks(ids)})", ids)
    good, ims, flags, bad = [], [], [], []
    for r in rows:
        try:
            with Image.open(imaging.thumb_path(r["id"])) as t:
                im = t.convert("RGB")
        except Exception:  # noqa: BLE001
            bad.append(r["id"])                       # 沒有縮圖（檔案損壞）：記下來，不再重試
            continue
        f = 0
        if not r["camera"] and r["kind"] == 0:
            f |= F_TAG if _has_tag(os.path.join(root, r["path"]), r["name"]) else 0
            f |= F_BAR if has_status_bar(im) else 0
        good.append(r)
        ims.append(im)
        flags.append(f)
    if ims:
        emb = classifier.embed(ims)
        cats = classifier.decide(emb, flags, [bool(r["camera"]) for r in good])
    with db.wlock:
        c = db.conn()
        if ims:
            for r, e, f, k in zip(good, emb, flags, cats):
                c.execute("INSERT OR REPLACE INTO media_emb(media_id, emb, flags) VALUES(?,?,?)",
                          (r["id"], e.astype(np.float16).tobytes(), f))
                if r["kind"] == 0:
                    c.execute("UPDATE media SET category=? WHERE id=? AND cat_manual=0", (k, r["id"]))
        for m in bad:
            c.execute("INSERT OR REPLACE INTO media_emb(media_id, emb, flags) VALUES(?,NULL,0)", (m,))
        c.commit()


def reapply_if_needed() -> None:
    """分類規則改版 → 用存好的特徵重新分類（手動改過的不動）。"""
    if db.kv_get("cat_rules") == RULES:
        return
    rows = db.q("SELECT e.media_id id, e.emb, e.flags, m.camera FROM media_emb e JOIN media m ON m.id=e.media_id "
                "WHERE e.emb IS NOT NULL AND m.cat_manual=0 AND m.kind=0")
    for i in range(0, len(rows), 2000):
        part = rows[i:i + 2000]
        cats = classifier.decide(unpack(part), [r["flags"] for r in part], [bool(r["camera"]) for r in part])
        db.executemany("UPDATE media SET category=? WHERE id=?", [(k, r["id"]) for k, r in zip(cats, part)])
    db.kv_set("cat_rules", RULES)


def summary() -> dict:
    images = db.count("media WHERE kind=0")
    least = max(3, min(30, images // 1000))           # 張數太少的種類不自動建立分類
    out, small = [], 0
    for r in db.q("SELECT category k, COUNT(*) n, SUM(size) b FROM media WHERE category IS NOT NULL AND twin_of IS NULL "
                  "GROUP BY category ORDER BY n DESC"):
        if r["k"] not in NAMES:
            continue
        if r["n"] < least and r["k"] not in PRIORITY:
            small += r["n"]
            continue
        covers = db.col("SELECT id FROM media WHERE category=? AND twin_of IS NULL ORDER BY taken_at DESC, id DESC LIMIT 4", (r["k"],))
        out.append({"key": r["k"], "name": NAMES[r["k"]], "count": r["n"], "bytes": r["b"], "covers": covers})
    return {"categories": out, "small": small, "least": least, "images": images, "done": db.count("media_emb e JOIN media m ON m.id=e.media_id WHERE m.kind=0"),
            "available": classifier.available, "names": NAMES}


def set_category(ids: list[int], key: str | None) -> int:
    if key is not None and key not in NAMES:
        raise ValueError("沒有這個分類")
    db.executemany("UPDATE media SET category=?, cat_manual=1 WHERE id=?", [(key, i) for i in ids])
    return len(ids)
