"""人臉偵測（YuNet）＋特徵向量（ArcFace）＋自動分群與人物管理。

流程：每張照片偵測人臉 → 對齊成 112x112 → 取得 512 維特徵 → 依相似度自動歸到同一個人。
使用者替任一張臉命名後，會以同樣的相似度規則把其他照片中的同一個人找出來。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import db, facecheck, follow, learn
from .config import FACE_CROPS, MODELS, cfg

log = logging.getLogger("www.faces")

DET_MODEL = MODELS / "face_detection_yunet_2023mar.onnx"
REC_MODEL = MODELS / "w600k_r50.onnx"
DET_LONG_SIDE = 1920
MIN_FACE_PX = 36
DET_SCORE = 0.72
CORE_SCORE = 0.82       # 夠清楚的臉才可以「開新的人物」
CORE_PX = 56
MERGE_SIM = 0.62        # 兩群的中心相似度高於此值 → 自動合併
SUGGEST_SIM = 0.36      # 高於此值 → 列為「可能是同一人」讓使用者確認
EMB_DIM = 512
NEIGHBORS = 15
CROP_SIZE = 240

ARC_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                    [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float64)

_cluster_lock = threading.RLock()


def crop_path(fid: int) -> Path:
    return FACE_CROPS / f"{fid // 1000:05d}" / f"{fid}.jpg"


def _umeyama(src: np.ndarray, dst: np.ndarray) -> np.ndarray | None:
    """五點相似變換（旋轉＋等比縮放＋平移）。"""
    n = src.shape[0]
    sm, dm = src.mean(0), dst.mean(0)
    sd, dd = src - sm, dst - dm
    a = dd.T @ sd / n
    d = np.ones(2)
    if np.linalg.det(a) < 0:
        d[1] = -1
    u, s, vt = np.linalg.svd(a)
    rank = np.linalg.matrix_rank(a)
    if rank == 0:
        return None
    if rank == 1:
        if np.linalg.det(u) * np.linalg.det(vt) > 0:
            r = u @ vt
        else:
            d2 = d.copy()
            d2[1] = -1
            r = u @ np.diag(d2) @ vt
    else:
        r = u @ np.diag(d) @ vt
    var = sd.var(0).sum()
    if var <= 0:
        return None
    scale = (s @ d) / var
    m = np.zeros((2, 3))
    m[:, :2] = r * scale
    m[:, 2] = dm - scale * (r @ sm)
    return m


class FaceEngine:
    def __init__(self) -> None:
        self._det = None
        self._rec = None
        self._in = None
        self._det_lock = threading.Lock()
        self._load_lock = threading.Lock()
        self.error: str | None = None

    @property
    def available(self) -> bool:
        return DET_MODEL.exists() and REC_MODEL.exists()

    def load(self) -> bool:
        if self._det is not None and self._rec is not None:
            return True
        with self._load_lock:
            if self._det is not None and self._rec is not None:
                return True
            if not self.available:
                self.error = "還沒有人臉模型。再執行一次「時地人安裝檔」，在「模型與資料」那一步勾選人臉模型就會補上。"
                return False
            try:
                import cv2
                import onnxruntime as ort

                threads = max(2, min(8, (os.cpu_count() or 4) // 2))
                cv2.setNumThreads(threads)
                det = cv2.FaceDetectorYN.create("onnx", np.frombuffer(DET_MODEL.read_bytes(), np.uint8), np.empty(0, np.uint8),
                                                (640, 640), DET_SCORE, 0.3, 5000)     # 用內容而不是路徑：OpenCV 讀不了中文路徑
                so = ort.SessionOptions()
                so.intra_op_num_threads = threads
                so.log_severity_level = 3
                rec = ort.InferenceSession(str(REC_MODEL), sess_options=so, providers=["CPUExecutionProvider"])
                self._in = rec.get_inputs()[0].name
                self._det, self._rec = det, rec
                self.error = None
                log.info("人臉模型載入完成（%d 執行緒）", threads)
                return True
            except Exception as e:  # noqa: BLE001
                self.error = f"人臉模型載入失敗：{e}"
                log.exception("face engine load failed")
                return False

    def embed(self, arr: np.ndarray, lm: np.ndarray) -> tuple[np.ndarray, float] | None:
        """五官位置 → (單位長度的特徵向量, 清晰度)。"""
        import cv2

        m = _umeyama(lm, ARC_DST)
        if m is None:
            return None
        aligned = cv2.warpAffine(arr, m, (112, 112), borderValue=0)
        blob = ((aligned[:, :, ::-1].astype(np.float32) - 127.5) / 127.5).transpose(2, 0, 1)[None]
        emb = self._rec.run(None, {self._in: np.ascontiguousarray(blob)})[0][0].astype(np.float32)
        norm = float(np.linalg.norm(emb))
        return (emb / norm, norm) if norm > 1e-6 else None

    def analyze(self, im: Image.Image) -> tuple[list[dict], np.ndarray]:
        """回傳 (人臉清單, 偵測用的 BGR 陣列)。座標為相對比例 0~1。"""
        import cv2

        if max(im.size) > DET_LONG_SIDE:
            im = im.copy()
            im.thumbnail((DET_LONG_SIDE, DET_LONG_SIDE), Image.BILINEAR)
        arr = np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])
        h, w = arr.shape[:2]
        if h < 40 or w < 40:
            return [], arr
        with self._det_lock:
            self._det.setInputSize((w, h))
            _, dets = self._det.detect(arr)
        out: list[dict] = []
        if dets is None:
            return out, arr
        for f in dets:
            x, y, bw, bh = (float(v) for v in f[:4])
            score = float(f[14])
            if min(bw, bh) < MIN_FACE_PX or score < DET_SCORE:
                continue
            lm = np.asarray(f[4:14], dtype=np.float64).reshape(5, 2)
            r = self.embed(arr, lm)
            if r is None:
                continue
            emb, norm = r
            out.append({
                "x": max(0.0, x / w), "y": max(0.0, y / h),
                "w": min(1.0, bw / w), "h": min(1.0, bh / h),
                "score": score, "size_px": int(min(bw, bh)),
                "emb": emb, "quality": facecheck.rate(emb, norm), "box": (x, y, bw, bh),
            })
        return out, arr


engine = FaceEngine()


def _save_crop(arr: np.ndarray, box: tuple, fid: int) -> None:
    import cv2

    x, y, bw, bh = box
    h, w = arr.shape[:2]
    side = max(bw, bh) * 1.7
    cx, cy = x + bw / 2, y + bh / 2 - bh * 0.06
    if side <= min(w, h):                               # 靠近照片邊緣時把框往內移，不要用條紋補邊
        cx = min(max(cx, side / 2), w - side / 2)
        cy = min(max(cy, side / 2), h - side / 2)
    x0, y0 = int(round(cx - side / 2)), int(round(cy - side / 2))
    x1, y1 = int(round(cx + side / 2)), int(round(cy + side / 2))
    pad = [max(0, -y0), max(0, y1 - h), max(0, -x0), max(0, x1 - w)]
    crop = arr[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
    if any(pad):
        crop = cv2.copyMakeBorder(crop, pad[0], pad[1], pad[2], pad[3], cv2.BORDER_REPLICATE)
    if crop.size == 0:
        return
    crop = cv2.resize(crop, (CROP_SIZE, CROP_SIZE), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 86])
    if ok:
        p = crop_path(fid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(buf.tobytes())


def ensure_crop(fid: int) -> Path | None:
    """臉部小圖不見了（例如換電腦後還原資料庫）→ 從照片重做一張。"""
    p = crop_path(fid)
    if p.exists():
        return p
    f = db.q1("SELECT f.x, f.y, f.w, f.h, m.id, m.path, m.kind, m.duration FROM faces f JOIN media m ON m.id=f.media_id WHERE f.id=?", (fid,))
    if f is None or not cfg.photo_dir:
        return None
    from . import imaging
    try:
        full = str(cfg.photo_dir / f["path"])
        if f["kind"] == 1:
            src = imaging.poster_path(f["id"])
            if not src.exists():
                imaging.make_poster(full, f["id"], f["duration"])
            with Image.open(src) as im:
                im = im.convert("RGB")
        else:
            im = imaging.open_image(full, max_side=DET_LONG_SIDE)
        arr = np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
        h, w = arr.shape[:2]
        _save_crop(arr, (f["x"] * w, f["y"] * h, f["w"] * w, f["h"] * h), fid)
    except Exception as e:  # noqa: BLE001
        log.debug("重做臉部小圖失敗 %d：%s", fid, e)
    return p if p.exists() else None


def store_faces(media_id: int, found: list[dict], arr: np.ndarray) -> int:
    """寫入一張照片的人臉（會先清掉舊的）。"""
    with db.wlock:
        c = db.conn()
        old = [r[0] for r in c.execute("SELECT id FROM faces WHERE media_id=?", (media_id,))]
        c.execute("DELETE FROM faces WHERE media_id=?", (media_id,))
        ids = []
        for f in found:
            cur = c.execute(
                "INSERT INTO faces(media_id, x, y, w, h, score, size_px, emb, quality) VALUES(?,?,?,?,?,?,?,?,?)",
                (media_id, f["x"], f["y"], f["w"], f["h"], f["score"], f["size_px"],
                 f["emb"].astype(np.float16).tobytes(), f.get("quality")))
            ids.append(cur.lastrowid)
        c.commit()
    for fid in old:
        crop_path(fid).unlink(missing_ok=True)
    for fid, f in zip(ids, found):
        try:
            _save_crop(arr, f["box"], fid)
        except Exception:  # noqa: BLE001
            log.exception("save crop failed")
    return len(ids)


def remove_media_faces(media_id: int) -> None:
    ids = [r[0] for r in db.q("SELECT id FROM faces WHERE media_id=?", (media_id,))]
    db.execute("DELETE FROM faces WHERE media_id=?", (media_id,))
    for fid in ids:
        crop_path(fid).unlink(missing_ok=True)


# ---------------------------------------------------------------- 分群
def _load():
    rows = db.q("SELECT id, person_id, emb, score, size_px, (locked OR guess IS NOT NULL) locked, quality FROM faces WHERE emb IS NOT NULL ORDER BY id")
    n = len(rows)
    if n == 0:
        return None
    ids = np.fromiter((r["id"] for r in rows), dtype=np.int64, count=n)
    emb = np.frombuffer(b"".join(r["emb"] for r in rows), dtype=np.float16).reshape(n, EMB_DIM).astype(np.float32)
    pid = np.fromiter((r["person_id"] or 0 for r in rows), dtype=np.int64, count=n)
    locked = np.fromiter((bool(r["locked"]) for r in rows), dtype=bool, count=n)
    core = np.fromiter(((r["score"] or 0) >= CORE_SCORE and (r["size_px"] or 0) >= CORE_PX for r in rows),
                       dtype=bool, count=n)
    clear = np.fromiter((r["quality"] is None or r["quality"] >= facecheck.CLEAR for r in rows), dtype=bool, count=n)
    return ids, emb, pid, locked, core & clear, clear


def _centroids(emb: np.ndarray, pid: np.ndarray):
    persons = np.unique(pid[pid > 0])
    if persons.size == 0:
        return persons, np.zeros((0, EMB_DIM), np.float32), np.zeros(0, np.int64)
    index = {int(p): i for i, p in enumerate(persons)}
    cen = np.zeros((persons.size, EMB_DIM), np.float32)
    cnt = np.zeros(persons.size, np.int64)
    for i in np.nonzero(pid > 0)[0]:
        k = index[int(pid[i])]
        cen[k] += emb[i]
        cnt[k] += 1
    norms = np.linalg.norm(cen, axis=1, keepdims=True)
    norms[norms < 1e-6] = 1
    return persons, cen / norms, cnt


def _rejects() -> set[tuple[int, int]]:
    s = set()
    for r in db.q("SELECT a, b FROM person_reject"):
        s.add((r[0], r[1]))
        s.add((r[1], r[0]))
    return s


def cluster_pass() -> dict:
    """把尚未歸類的臉歸到既有人物或開新人物，並自動合併高度相似的人物。"""
    with _cluster_lock:
        t0 = time.time()
        learn.backfill_rejects()
        rules = follow.rules()                           # 使用者確認 / 排除過的臉，帶到相似的臉
        followed = follow.apply(rules)
        data = _load()
        if data is None:
            return {"assigned": 0, "new_persons": 0, "merged": 0}
        ids, emb, pid, locked, core, clear = data
        weak = np.nonzero(~clear)[0]
        bans = {k: np.array(list(b)) for k, i in enumerate(ids) if (b := rules.banned(int(i)))}
        locked |= np.array([int(i) in rules.soft for i in ids])          # 有疑問的先問使用者，不歸到別處
        thr = float(cfg.get("face_threshold") or 0.5)
        orig = pid.copy()
        next_tmp = -1
        chunk_n = 384
        for _ in range(8):
            un = np.nonzero((pid == 0) & ~locked)[0]
            if un.size == 0:
                break
            changed = 0
            for s in range(0, un.size, chunk_n):
                chunk = un[s:s + chunk_n]
                sims = emb[chunk] @ emb.T
                sims[np.arange(chunk.size), chunk] = -1.0
                sims[:, weak] = -1.0                     # 認不出來的臉不能拿來拉攏別的臉
                for k, i in enumerate(chunk):
                    if pid[i] != 0:
                        continue
                    row = sims[k]
                    nb = np.nonzero(row >= (thr if clear[i] else max(thr, facecheck.WEAK_JOIN)))[0]
                    if i in bans:                        # 不會歸到使用者說「不是」的人
                        nb = nb[~np.isin(pid[nb], bans[i])]
                    if nb.size == 0:
                        continue
                    nb_p = pid[nb]
                    has = nb_p != 0
                    if has.any():
                        if nb.size > NEIGHBORS:          # 只看最像的幾張，避免照片多的人把別人吸過去
                            top = np.argpartition(-row[nb], NEIGHBORS)[:NEIGHBORS]
                            if has[top].any():
                                nb, nb_p, has = nb[top], nb_p[top], has[top]
                        ps, ws = nb_p[has], row[nb[has]]
                        uniq, inv = np.unique(ps, return_inverse=True)
                        pid[i] = uniq[np.bincount(inv, weights=ws).argmax()]
                        changed += 1
                    elif core[i]:
                        free = nb[~locked[nb]]
                        if np.count_nonzero(core[free]) >= 1:
                            pid[i] = next_tmp
                            pid[free] = next_tmp
                            next_tmp -= 1
                            changed += 1 + free.size
            if not changed:
                break

        # 建立新人物
        new_map: dict[int, int] = {}
        tmp_ids = sorted({int(p) for p in pid if p < 0}, reverse=True)
        if tmp_ids:
            with db.wlock:
                c = db.conn()
                for t in tmp_ids:
                    new_map[t] = c.execute("INSERT INTO persons(created) VALUES(?)", (time.time(),)).lastrowid
                c.commit()
            for t, real in new_map.items():
                pid[pid == t] = real

        # 自動合併
        merged = 0
        persons, cen, cnt = _centroids(emb, np.where(clear, pid, 0))
        if persons.size > 1:
            named = {r["id"] for r in db.q("SELECT id FROM persons WHERE name IS NOT NULL AND name != ''")}
            rej = _rejects()
            for a, b in learn.links():
                rej |= {(a, b), (b, a)}
            tally: dict[tuple[int, int], int] = {}
            for k, b in bans.items():
                for p in b:
                    tally[int(pid[k]), int(p)] = tally.get((int(pid[k]), int(p)), 0) + 1
            size_of = dict(zip(persons.tolist(), cnt.tolist()))
            for (a, b), n in tally.items():              # 有不少臉被說過「不是 b」的群組，不自動併進 b
                if a and a != b and n >= 0.2 * size_of.get(a, 1):
                    rej |= {(a, b), (b, a)}
            pairs = []
            for s in range(0, persons.size, 1024):
                sims = cen[s:s + 1024] @ cen.T
                ii, jj = np.nonzero(sims >= MERGE_SIM)
                for a, b in zip(ii + s, jj):
                    if a < b:
                        pairs.append((float(sims[a - s, b]), int(a), int(b)))
            pairs.sort(reverse=True)
            parent = list(range(persons.size))

            def find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            is_named = [int(p) in named for p in persons]
            size = [int(x) for x in cnt]
            for _, a, b in pairs:
                ra, rb = find(a), find(b)
                if ra == rb or (is_named[ra] and is_named[rb]):
                    continue
                if (int(persons[ra]), int(persons[rb])) in rej or (int(persons[a]), int(persons[b])) in rej:
                    continue
                if is_named[rb] or (not is_named[ra] and size[rb] > size[ra]):
                    ra, rb = rb, ra
                parent[rb] = ra
                size[ra] += size[rb]
                merged += 1
            if merged:
                for k in range(persons.size):
                    root = find(k)
                    if root != k:
                        pid[pid == persons[k]] = persons[root]

        diff = np.nonzero(pid != orig)[0]
        if diff.size:
            db.executemany("UPDATE faces SET person_id=? WHERE id=? AND locked=0 AND guess IS NULL",
                           [(int(pid[i]) or None, int(ids[i])) for i in diff])
        learned = learn.relearn(rules)
        follow.hints(rules)
        cleanup_persons()
        stats = {"learned": learned["moved"], "unsure": learned["unsure"], "assigned": int(diff.size), "followed": followed, "new_persons": len(new_map), "merged": merged,
                 "faces": int(ids.size), "seconds": round(time.time() - t0, 2)}
        if diff.size or merged or followed:
            log.info("人物分群：%s", stats)
        return stats


def cleanup_persons() -> None:
    """刪除已經沒有任何臉的未命名人物。"""
    db.execute("DELETE FROM persons WHERE (name IS NULL OR name='') AND id NOT IN "
               "(SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL)")


# ---------------------------------------------------------------- 人物操作
def find_person_by_name(name: str) -> int | None:
    r = db.q1("SELECT id FROM persons WHERE name = ? COLLATE NOCASE", (name,))
    return r[0] if r else None


def create_person(name: str | None) -> int:
    return db.execute("INSERT INTO persons(name, created) VALUES(?, ?)", (name, time.time())).lastrowid


def merge_persons(src_ids: list[int], dst_id: int) -> None:
    src_ids = [s for s in src_ids if s != dst_id]
    if not src_ids:
        return
    with db.wlock:
        c = db.conn()
        for s in src_ids:
            c.execute("UPDATE faces SET person_id=? WHERE person_id=?", (dst_id, s))
            c.execute("DELETE FROM persons WHERE id=?", (s,))
            c.execute("DELETE FROM person_reject WHERE a=? OR b=?", (s, s))
            learn.on_merge(s, dst_id)
        c.commit()


def rename_person(pid: int, name: str) -> int:
    """改名；若名字已存在則合併進去。回傳最終的人物 id。"""
    name = name.strip()
    other = find_person_by_name(name) if name else None
    if other and other != pid:
        merge_persons([pid], other)
        return other
    db.execute("UPDATE persons SET name=? WHERE id=?", (name or None, pid))
    if name:
        db.execute("UPDATE persons SET nonhuman=0 WHERE id=? AND nh_manual=0", (pid,))
    return pid


def name_face(face_id: int, name: str) -> dict:
    """指定一張臉的名字，並自動找出其他照片裡的同一個人。"""
    name = name.strip()
    f = db.q1("SELECT id, person_id FROM faces WHERE id=?", (face_id,))
    if not f or not name:
        raise ValueError("找不到這張臉或名字是空的")
    with _cluster_lock:
        target = find_person_by_name(name)
        cur = f["person_id"]
        cur_named = bool(cur and db.val("SELECT name FROM persons WHERE id=?", (cur,)))
        if cur and not cur_named:
            # 這張臉所在的未命名群組整群命名
            target = rename_person(cur, name)
        else:
            if target is None:
                target = create_person(name)
            assign_faces([face_id], target, learn_now=False)
        stats = cluster_pass()
    return {"person_id": target, "stats": stats}


def _relearn() -> dict:
    out = cluster_pass()
    return {"moved": out.get("learned", 0) + out.get("assigned", 0) + out.get("followed", 0), "unsure": out.get("unsure", 0)}


def assign_faces(face_ids: list[int], person_id: int, learn_now: bool = True) -> dict:
    """使用者親自指定：同時記下「不是原本那個人」，讓程式學習。"""
    learn.record_reject(face_ids)
    db.executemany("UPDATE faces SET person_id=?, guess=NULL, manual=1, locked=0 WHERE id=?",
                   [(person_id, f) for f in face_ids])
    db.executemany("DELETE FROM face_reject WHERE face_id=? AND person_id=?", [(f, person_id) for f in face_ids])
    return _relearn() if learn_now else {"moved": 0, "unsure": 0}


def unassign_faces(face_ids: list[int], persons: list[int] | None = None) -> dict:
    """「這不是這個人」：移出並鎖定，並當成學習範例。（零散的臉只記下不是誰，仍可歸到別人。）"""
    learn.record_reject(face_ids, persons)
    db.executemany("UPDATE faces SET locked=CASE WHEN person_id IS NULL AND guess IS NULL THEN locked ELSE 1 END, "
                   "person_id=NULL, guess=NULL, manual=0 WHERE id=?",
                   [(f,) for f in face_ids])
    return _relearn()


def split_person(pid: int, token: int, keep: str, name: str) -> dict:
    """套用拆分：另一群命名為 name（已有同名人物就併進去）。"""
    with _cluster_lock:
        other = find_person_by_name(name)
        if other == pid:
            raise ValueError("另一個人的名字不能和原本的人一樣")
        created = other is None
        if created:
            other = create_person(name)
        try:
            out = learn.apply_split(pid, token, keep, other, created)
        except ValueError:
            if created:
                db.execute("DELETE FROM persons WHERE id=?", (other,))
            raise
        cluster_pass()
    return {**out, "other": other}


def undo_split() -> int:
    with _cluster_lock:
        n = learn.undo_split()
        cleanup_persons()
    return n


def reject_pair(a: int, b: int) -> None:
    db.execute("INSERT OR IGNORE INTO person_reject(a, b) VALUES(?, ?)", (a, b))


def suggestions(person_id: int, limit: int = 18) -> list[dict]:
    """可能是同一人的未命名群組與零散的臉（由使用者確認）。"""
    data = _load()
    if data is None:
        return []
    ids, emb, pid, locked, _, clear = data
    locked = locked | ~clear
    pid = np.where(np.isin(pid, [r[0] for r in db.q("SELECT id FROM persons WHERE nonhuman=1 AND id != ?", (person_id,))]),
                   -1, pid)
    mine = pid == person_id
    if not mine.any():
        return []
    cen = emb[mine].sum(0)
    cen /= max(float(np.linalg.norm(cen)), 1e-6)
    rej = _rejects()
    named = {r["id"] for r in db.q("SELECT id FROM persons WHERE name IS NOT NULL AND name != ''")}
    out: list[dict] = []
    persons, pcen, cnt = _centroids(emb, pid)
    if persons.size:
        sims = pcen @ cen
        for k in np.argsort(-sims):
            p = int(persons[k])
            s = float(sims[k])
            if s < SUGGEST_SIM:
                break
            if p == person_id or p in named or (person_id, p) in rej:
                continue
            out.append({"type": "person", "id": p, "sim": round(s, 3), "count": int(cnt[k])})
            if len(out) >= limit:
                break
    loose = np.nonzero((pid == 0) & ~locked)[0]
    if loose.size and len(out) < limit:
        # 與此人任一張臉的最高相似度
        best = (emb[loose] @ emb[mine].T).max(axis=1)
        no = {r[0] for r in db.q("SELECT face_id FROM face_reject WHERE person_id=?", (person_id,))}
        for k in np.argsort(-best):
            s = float(best[k])
            if s < SUGGEST_SIM + 0.04:
                break
            fid = int(ids[loose[k]])
            if (person_id, -fid) in rej or fid in no:
                continue
            out.append({"type": "face", "id": fid, "sim": round(s, 3), "count": 1})
            if len(out) >= limit:
                break
    return out
