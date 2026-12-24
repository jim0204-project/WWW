"""臉的把關：①夠不夠清楚、認不認得出是誰 ②是不是真人（卡通、神像、玩偶、動物不算）。

* 清晰度（faces.quality）＝辨識模型輸出向量的長度。正常的臉約 20～28；太模糊、太側面、或根本不是
  人臉的，只有 0～15，而且彼此看起來都「很像」，放著不管會黏成一大群不相干的人。
* 真人判斷（faces.fake）＝用分類頁的 CLIP 模型比對「真人的臉」與「卡通／神像／玩偶／動物」。
全部在這台電腦上執行。
"""
from __future__ import annotations

import logging
import threading

import numpy as np
from PIL import Image

from . import categories, db
from .config import MODELS

log = logging.getLogger("www.facecheck")

CLEAR = 17.0             # 低於此值：認不出是誰，不拿來分群
CLEAR_SQL = f"COALESCE(quality, 99) >= {CLEAR}"
JUNK = MODELS / "face_junk.npy"     # 認不出來的臉的平均特徵；太靠近它的臉會互相吸引，也視為認不出來
JUNK_SIM = 0.42
WEAK_JOIN = 0.62         # 認不出來的臉要這麼像某張清楚的臉，才會跟著歸類
FAKE_PERSON = 0.6        # 抽樣的中位數高於此值 → 整個人物視為非真人
FAKE_FACE = 0.7
SAMPLES = 6
TEXT = MODELS / "face_text.npz"
_text = None
_junk = None
_det = None
_lock = threading.Lock()


# ---------------------------------------------------------------- 清晰度
def pending_quality() -> list[int]:
    return [r[0] for r in db.q("SELECT id FROM faces WHERE quality IS NULL ORDER BY id")]


def junk_like(emb: np.ndarray) -> np.ndarray:
    """每張臉的特徵是否偏向「雜訊」。"""
    global _junk
    if _junk is None:
        _junk = np.load(JUNK).astype(np.float32) if JUNK.exists() else np.zeros(emb.shape[1], np.float32)
    return emb @ _junk >= JUNK_SIM


def rate(emb: np.ndarray, norm: float) -> float:
    """清晰度：偏向雜訊的臉壓到門檻以下。"""
    return round(min(norm, CLEAR - 1) if junk_like(emb[None])[0] else norm, 2)


def quality_of(fid: int) -> float:
    """用已存的臉部小圖補算（新照片在辨識時就會直接記錄）。"""
    global _det
    import cv2

    from . import faces
    try:
        a = cv2.imdecode(np.frombuffer(faces.crop_path(fid).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    except OSError:
        return 0.0
    if a is None:
        return 0.0
    h, w = a.shape[:2]
    with _lock:
        if _det is None:
            _det = cv2.FaceDetectorYN.create("onnx", np.frombuffer(faces.DET_MODEL.read_bytes(), np.uint8), np.empty(0, np.uint8),
                                               (240, 240), 0.5, 0.3, 50)
        _det.setInputSize((w, h))
        _, d = _det.detect(a)
    if d is None:
        return 0.0
    off = np.abs(d[:, 0] + d[:, 2] / 2 - w / 2) + np.abs(d[:, 1] + d[:, 3] / 2 - h / 2)
    f = d[off.argmin()]
    if off.min() >= 0.21 * w or f[2] <= 0.29 * w:
        return 0.0
    r = faces.engine.embed(a, np.asarray(f[4:14], np.float64).reshape(5, 2))
    return 0.0 if r is None else rate(*r)


def fill_quality(ids: list[int]) -> None:
    db.executemany("UPDATE faces SET quality=? WHERE id=?", [(round(quality_of(i), 2), i) for i in ids])


def clean_once() -> bool:
    """舊資料第一次算完清晰度後，把被模糊臉黏在一起的群組拆開。只做一次；使用者親自指定的不動。"""
    if db.kv_get("quality_clean") or db.val("SELECT 1 FROM faces WHERE quality IS NULL LIMIT 1"):
        return False
    from . import faces
    from .config import cfg

    thr = float(cfg.get("face_threshold") or 0.5)
    drop: list[int] = []
    for p in db.q("SELECT id, name FROM persons"):
        rows = db.q(f"SELECT id, manual, emb, ({CLEAR_SQL}) ok FROM faces WHERE person_id=? AND emb IS NOT NULL",
                    (p["id"],))
        if not rows:
            continue
        ok = np.array([bool(r["ok"]) for r in rows])
        free = np.array([not r["manual"] for r in rows])
        if ok.all():
            continue
        if not p["name"] and (~ok).mean() >= 0.4:
            drop += [r["id"] for r, f in zip(rows, free) if f]        # 大多認不出來：整群打散重新分
            continue
        e = np.frombuffer(b"".join(r["emb"] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32)
        near = (e[~ok] @ e[ok].T).max(1) if ok.any() else np.zeros(int((~ok).sum()))
        bad = np.nonzero(~ok)[0][near < max(thr, WEAK_JOIN)]
        drop += [rows[int(i)]["id"] for i in bad if free[i]]
    db.executemany("UPDATE faces SET person_id=NULL WHERE id=? AND manual=0", [(i,) for i in drop])
    db.kv_set("quality_clean", 1)
    log.info("清理模糊的臉：%d 張移出原本的群組", len(drop))
    faces.cluster_pass()
    return True


# ---------------------------------------------------------------- 真人判斷
def available() -> bool:
    return TEXT.exists() and categories.classifier.available


def _score(ids: list[int]) -> None:
    global _text
    from . import faces
    if _text is None:
        with np.load(TEXT) as z:
            _text = (z["emb"], z["keys"] == "fake")
    ims, got = [], []
    for i in ids:
        try:
            with Image.open(faces.crop_path(i)) as im:
                ims.append(im.convert("RGB"))
            got.append(i)
        except OSError:
            pass
    vals = {i: 0.0 for i in ids}
    if ims:
        s = 100 * categories.classifier.embed(ims) @ _text[0].T
        p = np.exp(s - s.max(1, keepdims=True))
        p = p[:, _text[1]].sum(1) / p.sum(1)
        vals.update({i: float(v) for i, v in zip(got, p)})
    db.executemany("UPDATE faces SET fake=? WHERE id=?", [(round(v, 3), i) for i, v in vals.items()])


def pending_fake() -> list[int]:
    """每個未命名人物抽幾張最清楚的臉來看；還沒歸類的臉逐張看。"""
    out = []
    for p in db.q("SELECT p.id, p.nh_n, COUNT(*) n FROM persons p JOIN faces f ON f.person_id=p.id "
                  "WHERE (p.name IS NULL OR p.name='') AND p.nh_manual=0 GROUP BY p.id HAVING n >= 2 * p.nh_n"):
        out += [r["id"] for r in _sample(p["id"]) if r["fake"] is None]
    out += [r[0] for r in db.q(f"SELECT id FROM faces WHERE person_id IS NULL AND guess IS NULL AND locked=0 "
                               f"AND fake IS NULL AND {CLEAR_SQL}")]
    return out


def _sample(pid: int):
    return db.q("SELECT id, fake FROM faces WHERE person_id=? ORDER BY COALESCE(quality, 0) DESC, id LIMIT ?",
                (pid, SAMPLES))


def judge_persons() -> int:
    n = 0
    for p in db.q("SELECT p.id, p.nh_n, p.nonhuman, COUNT(*) n FROM persons p JOIN faces f ON f.person_id=p.id "
                  "WHERE (p.name IS NULL OR p.name='') AND p.nh_manual=0 GROUP BY p.id HAVING n >= 2 * p.nh_n"):
        v = [r["fake"] for r in _sample(p["id"])]
        if not v or None in v:
            continue
        flag = int(float(np.median(v)) >= FAKE_PERSON)
        n += flag != p["nonhuman"]
        db.execute("UPDATE persons SET nonhuman=?, nh_n=? WHERE id=?", (flag, p["n"], p["id"]))
    return n


def set_nonhuman(pid: int, flag: bool) -> None:
    db.execute("UPDATE persons SET nonhuman=?, nh_manual=1 WHERE id=?", (int(flag), pid))
