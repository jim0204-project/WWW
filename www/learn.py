"""從使用者的修正中學習，分辨長得很像的人（例如兄弟姊妹）。

線索來源
  * 使用者指定（manual）與排除（face_reject）的臉
  * 同一張照片裡的兩張臉不會是同一個人

做法：針對「容易搞混的一對人物」（person_link）訓練一個小型線性分類器（脊迴歸，1 秒內完成），
只有使用者給了新的修正才會重新訓練（不會拿自己的猜測當教材）。再用它檢查兩人的每一張臉：有把握的歸位，沒把握的放進「待確認」（faces.guess），不硬塞給任何人。
使用者親自指定過的臉永遠不會被改動。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

import numpy as np

from . import db, facecheck

log = logging.getLogger("www.learn")

SURE = 0.25              # |分數| 低於此值 → 待確認（標記夠多時改用 _tune 自動算出來的標準）
TUNE_MIN = 100           # 兩人各要有這麼多張使用者確認過的清楚的臉，才自動調整標準
CERTAIN = 0.6            # 兩張臉都這麼有把握是同一人 → 拼貼照或合成照，不當成認錯
TUNE_ERR = 0.02          # 標準附近的臉，允許的錯誤比例
VERY_SURE = 0.5          # 使用者排除過的臉，要這麼有把握才會自動歸給另一人
HAND_WEIGHT = 8.0        # 使用者親自修正的範例權重
SAMPLE = 4000
PLACE_SIM = 0.55         # 排除過的臉要這麼像另一個已命名的人，才會自動歸過去
MAX_SHIFT = 0.25         # 一次自動學習最多搬動某人幾成的臉，超過視為異常而不套用
_splits: dict[int, dict] = {}


def _emb(rows) -> np.ndarray:
    e = np.frombuffer(b"".join(r["emb"] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32)
    return e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-6)


def _ridge(x: np.ndarray, y: np.ndarray, w: np.ndarray, l2: float = 2e-3):
    """y 為 +1 / -1；兩類總權重相等。回傳係數（最後一個是常數項）。"""
    w = w.astype(np.float32).copy()
    for s in (1, -1):
        w[y == s] *= 0.5 / max(float(w[y == s].sum()), 1e-9)
    x1 = np.c_[x, np.ones(len(x), np.float32)]
    a = (x1 * w[:, None]).T @ x1
    a[np.diag_indices(x.shape[1])] += l2
    return np.linalg.solve(a.astype(np.float64), (x1 * w[:, None]).T @ y.astype(np.float32)).astype(np.float32)


def _apply(c: np.ndarray, z: np.ndarray) -> np.ndarray:
    return z @ c[:-1] + c[-1]


def _tune(x: np.ndarray, y: np.ndarray, day: list[str]) -> float | None:
    """用使用者確認過的臉自我測驗，找出「多有把握才可以自動決定」。

    依日期分成 5 份，每次用 4 份學、考剩下那份（沒看過的日子），再從答題結果找出最低的安全標準。
    """
    days = sorted(set(day))
    if min(int((y == 1).sum()), int((y == -1).sum())) < TUNE_MIN or len(days) < 20:
        return None
    part = dict(zip(days, np.random.default_rng(0).permutation(len(days)) % 5))
    fold = np.array([part[d] for d in day])
    s = np.zeros(len(y), np.float32)
    for k in range(5):
        t = fold != k
        if not (y[t] == 1).any() or not (y[t] == -1).any():
            return None
        s[~t] = _apply(_ridge(x[t], y[t], np.ones(int(t.sum()))), x[~t])
    return round(min(max(lowest_safe(np.abs(s), s * y > 0) or 0.5, 0.15), 0.5), 3)


def lowest_safe(score: np.ndarray, right: np.ndarray) -> float | None:
    """由最有把握的答案往下看，每 200 題的錯誤比例都在 TUNE_ERR 以內的最低分數。"""
    o = np.argsort(-score)
    wrong = np.r_[0, np.cumsum(~right[o])]
    n = min(200, len(o) // 4)
    if n < 25:
        return None
    ends = np.arange(n, len(o) + 1)
    bad = np.nonzero(wrong[ends] - wrong[ends - n] > TUNE_ERR * n)[0]
    last = ends[bad[0]] - 1 if bad.size else len(o)
    return float(score[o[last - 1]]) if last >= n else None


# ---------------------------------------------------------------- 紀錄修正
def record_reject(face_ids: list[int], persons: list[int] | None = None) -> None:
    """記下「這張臉不是這個人」。沒指定 persons 時，用目前（或待確認）的人物。"""
    rows = []
    for f in face_ids:
        r = db.q1("SELECT person_id, guess, hint FROM faces WHERE id=?", (f,))
        if r is None:
            continue
        soft = int(r["person_id"] is None and r["guess"] is None)      # 只是問過，本來就不在那個人底下
        for p in {r["person_id"], r["guess"], r["hint"] if soft else None, *(persons or [])} - {None}:
            rows.append((f, p, soft))
    db.executemany("INSERT OR IGNORE INTO face_reject(face_id, person_id, soft) VALUES(?,?,?)", rows)


def backfill_rejects() -> None:
    """舊版沒有記錄「從誰那裡排除」：用相似度推回來（只做一次）。"""
    if db.kv_get("reject_backfill"):
        return
    rows = db.q("SELECT id, emb FROM faces WHERE locked=1 AND emb IS NOT NULL AND id NOT IN "
                "(SELECT face_id FROM face_reject)")
    if rows:
        ps = [r[0] for r in db.q("SELECT person_id FROM faces WHERE person_id IS NOT NULL GROUP BY person_id "
                                 "HAVING COUNT(*) >= 10")]
        if ps:
            cen = []
            for p in ps:
                m = _emb(db.q("SELECT emb FROM faces WHERE person_id=? AND emb IS NOT NULL", (p,))).mean(0)
                cen.append(m / max(float(np.linalg.norm(m)), 1e-6))
            s = _emb(rows) @ np.stack(cen).T
            db.executemany("INSERT OR IGNORE INTO face_reject(face_id, person_id) VALUES(?,?)",
                           [(r["id"], ps[int(k)]) for r, k, v in zip(rows, s.argmax(1), s.max(1)) if v >= 0.45])
    db.kv_set("reject_backfill", 1)


def links() -> list[tuple[int, int]]:
    """容易搞混的人物對：拆分過的，或使用者把 3 張以上的臉從一人改到另一人的。"""
    out = {(min(r[0], r[1]), max(r[0], r[1])) for r in db.q("SELECT a, b FROM person_link")}
    for r in db.q("SELECT x.person_id p, f.person_id q, COUNT(*) n FROM face_reject x JOIN faces f ON f.id=x.face_id "
                  "WHERE f.manual=1 AND f.person_id IS NOT NULL AND f.person_id != x.person_id "
                  "GROUP BY p, q HAVING n >= 3"):
        out.add((min(r["p"], r["q"]), max(r["p"], r["q"])))
    alive = {r[0] for r in db.q("SELECT id FROM persons")}
    return sorted(x for x in out if x[0] in alive and x[1] in alive)


def linked(pid: int) -> list[int]:
    return [b if a == pid else a for a, b in links() if pid in (a, b)]


def on_merge(src: int, dst: int) -> None:
    """人物合併時，連帶更新學習資料（在 db.wlock 內呼叫）。"""
    c = db.conn()
    c.execute("UPDATE OR IGNORE face_reject SET person_id=? WHERE person_id=?", (dst, src))
    c.execute("DELETE FROM face_reject WHERE person_id=?", (src,))
    c.execute("DELETE FROM face_reject WHERE person_id=? AND face_id IN (SELECT id FROM faces WHERE person_id=?)",
              (dst, dst))
    c.execute("UPDATE faces SET guess=? WHERE guess=?", (dst, src))
    for r in c.execute("SELECT a, b FROM person_link WHERE a=? OR b=?", (src, src)).fetchall():
        o = r["b"] if r["a"] == src else r["a"]
        if o != dst:
            c.execute("INSERT OR IGNORE INTO person_link(a, b) VALUES(?,?)", (min(o, dst), max(o, dst)))
    c.execute("DELETE FROM person_link WHERE a=? OR b=? OR a=b", (src, src))
    c.execute("DELETE FROM pair_model WHERE a=? OR b=?", (src, src))


# ---------------------------------------------------------------- 持續學習
def relearn(rules=None) -> dict:
    """重新檢查每一對容易搞混的人物。回傳 {moved, unsure}。"""
    backfill_rejects()
    # 人物已經不在 → 待確認的臉放回未歸類
    db.execute("UPDATE faces SET guess=NULL WHERE guess IS NOT NULL AND guess NOT IN (SELECT id FROM persons)")
    moved = _auto_split()
    unsure = 0
    for p, q in links():
        a, b = _relearn_pair(p, q, rules)
        moved += a
        unsure += b
    moved += _place_rejected()
    if moved:
        log.info("從修正中學習：調整 %d 張臉，待確認 %d 張", moved, unsure)
    return {"moved": moved, "unsure": unsure}


def _auto_split() -> int:
    """使用者把 A 的臉改指定給 B，而 A 其實混了兩個人 → 自動把像 B 的都分過去（可用「復原拆分」還原）。"""
    done = 0
    have = {(r[0], r[1]) for r in db.q("SELECT a, b FROM person_link")}
    for r in db.q("SELECT x.person_id p, f.person_id q FROM face_reject x JOIN faces f ON f.id=x.face_id AND f.manual=1 "
                  "JOIN persons a ON a.id=x.person_id JOIN persons b ON b.id=f.person_id "
                  "WHERE f.person_id != x.person_id AND a.name != '' AND b.name != '' GROUP BY p, q"):
        p, q = r["p"], r["q"]
        if (min(p, q), max(p, q)) in have or db.kv_get(f"no_split:{p}:{q}") or not evidence(p)["mixed"]:
            continue
        try:
            sp = split(p, q)
        except ValueError:
            continue
        s, known = _splits[p]["score"], _splits[p]["other"]
        if known.sum() < 3 or float((s[known] < 0).mean()) < 0.8 or (sp["apart"] is not None and sp["apart"] < 0.85):
            log.info("人物 %d 與 %d 分得不夠清楚，不自動拆分", p, q)
            continue
        done += apply_split(p, sp["token"], "a", q, False)["moved"]
    return done


def _place_rejected() -> int:
    """「不是這個人」只代表不是那個人：夠像另一個已命名的人就歸過去。"""
    rows = db.q(f"SELECT id, emb FROM faces WHERE locked=1 AND person_id IS NULL AND emb IS NOT NULL AND "
                f"{facecheck.CLEAR_SQL} AND id IN (SELECT face_id FROM face_reject)")
    ref = db.q(f"SELECT f.person_id p, f.emb FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.name != '' "
               f"AND f.emb IS NOT NULL AND {facecheck.CLEAR_SQL}") if rows else []
    if not ref:
        return 0
    rej: dict[int, set[int]] = {}
    for r in db.q("SELECT face_id, person_id FROM face_reject"):
        rej.setdefault(r[0], set()).add(r[1])
    who = np.array([r["p"] for r in ref])
    sims = _emb(rows) @ _emb(ref).T
    upd = []
    for r, s in zip(rows, sims):
        s = np.where(np.isin(who, list(rej[r["id"]])), -1.0, s)
        top = np.argsort(-s)[:5]
        top = top[s[top] >= PLACE_SIM]
        if top.size:
            ps, inv = np.unique(who[top], return_inverse=True)
            upd.append((int(ps[np.bincount(inv, weights=s[top]).argmax()]), r["id"]))
    db.executemany("UPDATE faces SET person_id=?, locked=0 WHERE id=?", upd)
    return len(upd)


def _relearn_pair(p: int, q: int, rules=None) -> tuple[int, int]:
    rows = db.q("SELECT id, media_id, person_id, guess, manual, locked, emb, "
                f"({facecheck.CLEAR_SQL}) ok, (SELECT substr(taken_at, 1, 10) FROM media WHERE id=media_id) d, "
                "(SELECT kind FROM media WHERE id=media_id) video "
                "FROM faces WHERE emb IS NOT NULL AND "
                "(person_id IN (?,?) OR guess IN (?,?) OR id IN (SELECT face_id FROM face_reject WHERE soft=0 AND person_id IN (?,?)))",
                (p, q) * 3)
    if not rows:
        return 0, 0
    x = _emb(rows)
    rej = {(r[0], r[1]) for r in db.q("SELECT face_id, person_id FROM face_reject WHERE soft=0 AND person_id IN (?,?)", (p, q))}
    ids = [r["id"] for r in rows]
    not_p = np.array([(i, p) in rej for i in ids])
    not_q = np.array([(i, q) in rej for i in ids])
    who = np.array([r["person_id"] or 0 for r in rows])
    hand = np.array([bool(r["manual"]) for r in rows])
    cp, cq = who == p, who == q
    if cp.sum() < 5 or cq.sum() < 5:
        return 0, 0
    cen_p, cen_q = (m / max(float(np.linalg.norm(m)), 1e-6) for m in (x[cp].mean(0), x[cq].mean(0)))
    # 只從一人被排除的臉 → 視為另一人的範例（要夠像，避免把第三者學進去）
    like_q = not_p & ~not_q & (who == 0) & (x @ cen_q >= 0.3)
    like_p = not_q & ~not_p & (who == 0) & (x @ cen_p >= 0.3)
    y = np.where((cp & ~not_p) | like_p, 1, np.where((cq & ~not_q) | like_q, -1, 0))
    w = np.where(hand | like_p | like_q | (cp & not_q) | (cq & not_p), HAND_WEIGHT, 1.0)
    rng = np.random.default_rng(0)
    use = []
    ok = np.array([bool(r["ok"]) for r in rows])
    # 使用者確認過的夠多 → 只向使用者學，不參考程式自己分的
    enough = all(int((ok & (w > 1) & (y == s)).sum()) >= TUNE_MIN for s in (1, -1))
    for s in (1, -1):
        i = np.nonzero((y == s) & ((ok & (w > 1)) | (not enough)))[0]
        soft, firm = i[w[i] == 1.0], i[w[i] > 1.0]
        use += [firm, rng.choice(soft, SAMPLE, False) if soft.size > SAMPLE else soft]
    use = np.concatenate(use)
    if not (y[use] == 1).any() or not (y[use] == -1).any():
        return 0, 0
    # 使用者的修正沒有變化 → 沿用上次學到的，避免自己的猜測越滾越大
    taught = hashlib.md5(repr((2, enough) if enough else 0).encode() + repr(sorted((i, int(v)) for i, v, k in zip(ids, y, w) if k > 1)).encode()).hexdigest()
    old = db.q1("SELECT sig, model, sure FROM pair_model WHERE a=? AND b=?", (p, q))
    if old and old["sig"] == taught:
        coef, tuned = np.frombuffer(old["model"], np.float32), old["sure"]
    else:
        coef = _ridge(x[use], y[use], w[use])
        tuned = _tune(x[use], y[use], [rows[k]["d"] or "" for k in use]) if enough else None
        db.execute("INSERT OR REPLACE INTO pair_model(a, b, sig, model, sure) VALUES(?,?,?,?,?)", (p, q, taught, coef.tobytes(), tuned))
        if tuned:
            log.info("自動調整辨識標準（人物 %d、%d）：%.2f", p, q, tuned)
    sure = np.where(ok, tuned, max(tuned, SURE)) if tuned else np.full(len(rows), SURE)
    s = _apply(coef, x)
    near = np.zeros(len(rows), bool)
    if rules:                                             # 很像使用者確認過的臉：往那個人加分
        for k, i in enumerate(ids):
            who_near, sim = rules.near.get(i, (0, 0.0))
            if who_near in (p, q):
                s[k] += (1 if who_near == p else -1) * 0.5 * min(max((sim - 0.55) / 0.15, 0.0), 1.0)
                near[k] = sim >= 0.62
    if rules:                                             # 很像使用者排除過的臉：只影響歸屬，不當教材
        not_p |= np.array([p in rules.strong.get(i, ()) for i in ids])
        not_q |= np.array([q in rules.strong.get(i, ()) for i in ids])
    s = np.where(not_p, np.minimum(s, 0), np.where(not_q, np.maximum(s, 0), s))
    s = np.where(hand & cp, 9.0, np.where(hand & cq, -9.0, s))
    if tuned:
        _other_one(rows, x, s, hand, hand & cp, hand & cq, sure)
        _same_day(rows, x, s, hand, sure)
    _one_each(rows, x, s, hand, sure, bool(tuned))
    upd, moves = [], {p: 0, q: 0}
    unsure = 0
    for k, r in enumerate(rows):
        if r["manual"] or (not_p[k] and not_q[k]) or (rules and r["id"] in rules.forced):
            continue
        if r["person_id"] not in (p, q, None):
            continue
        if r["locked"]:                                   # 使用者排除過：很有把握是另一人才自動歸位
            if s[k] <= -VERY_SURE and not_p[k]:
                upd.append((q, None, r["id"]))
            elif s[k] >= VERY_SURE and not_q[k]:
                upd.append((p, None, r["id"]))
            continue
        if r["person_id"] is None and r["guess"] is None:
            continue
        best = p if s[k] > 0 else q
        # 已經列為待確認的，要非常有把握才會自動歸位
        if abs(s[k]) < (VERY_SURE if r["guess"] is not None and not near[k] and not tuned else sure[k]):
            unsure += 1
            if r["guess"] != best or r["person_id"] is not None:
                upd.append((None, best, r["id"]))
        elif r["person_id"] != best:
            if r["person_id"] is not None:
                moves[r["person_id"]] += 1
            upd.append((best, None, r["id"]))
    for who_id, n in moves.items():
        if n > 50 and n > MAX_SHIFT * int((who == who_id).sum()):
            log.warning("學習結果變動過大（人物 %d：%d 張），這次不套用", who_id, n)
            return 0, 0
    db.executemany("UPDATE faces SET person_id=?, guess=?, locked=0 WHERE id=?", upd)
    return sum(1 for u in upd if u[0]), unsure


def _other_one(rows, x, s, hand, is_p, is_q, sure) -> None:
    """同一張照片裡已經確定有其中一人，另一張拿不定主意、又夠像另一人的臉 → 就是另一人。"""
    by: dict[int, list[int]] = {}
    for k, r in enumerate(rows):
        if (r["person_id"] or r["guess"]) and not r["video"]:
            by.setdefault(r["media_id"], []).append(k)
    for ks in by.values():
        if len(ks) != 2:
            continue
        a, b = sorted(ks, key=lambda k: -abs(s[k]))
        if hand[b] or abs(s[a]) < VERY_SURE or abs(s[a] - s[b]) < VERY_SURE or float(x[a] @ x[b]) >= 0.7:
            continue
        side = -1 if s[a] > 0 else 1
        if s[b] * side >= sure[b] or s[b] * side < -sure[b]:                       # 已經夠有把握，不必推論
            continue
        want, not_want = (is_q, is_p) if side < 0 else (is_p, is_q)
        sim = np.sort(x[want] @ x[b])[-3:].mean()
        if sim >= 0.5 and sim >= np.sort(x[not_want] @ x[b])[-3:].mean() - 0.05:
            s[b] = side * sure[b]


def _same_day(rows, x, s, hand, sure) -> None:
    """拿不定主意的臉，明顯像同一天裡已經確定的某一人 → 就是那個人（同一天的衣著、光線、角度都接近）。"""
    by: dict[str, list[int]] = {}
    for k, r in enumerate(rows):
        if r["person_id"] or r["guess"]:
            by.setdefault(r["d"], []).append(k)
    upd = []
    for ks in by.values():
        ask = [k for k in ks if abs(s[k]) < sure[k] and not hand[k] and rows[k]["ok"]]
        firm = np.array([k for k in ks if abs(s[k]) >= CERTAIN], dtype=int)
        if not ask or not firm.size:
            continue
        for k in ask:
            sim = x[firm] @ x[k]
            sim[[rows[j]["media_id"] == rows[k]["media_id"] and v < 0.85 for j, v in zip(firm, sim)]] = -1
            a, b = (float(sim[side].max()) if side.any() else -1.0 for side in (s[firm] > 0, s[firm] < 0))
            if max(a, b) >= 0.6 and abs(a - b) >= 0.1:
                upd.append((k, 1 if a > b else -1))
    for k, side in upd:
        s[k] = side * sure[k]


def _one_each(rows, x: np.ndarray, s: np.ndarray, hand: np.ndarray, sure: np.ndarray, tuned: bool) -> None:
    """同一張照片裡的兩張臉不會是同一個人：都被判給同一人時，較沒把握的那張改為待確認。"""
    by: dict[int, list[int]] = {}
    for k, r in enumerate(rows):
        if (r["person_id"] or r["guess"]) and not r["video"] and abs(s[k]) >= sure[k]:      # 影片有好幾個畫面，同一人本來就會重複
            by.setdefault(r["media_id"], []).append(k)
    for ks in by.values():
        ks.sort(key=lambda k: -abs(s[k]))
        for n, k in enumerate(ks[1:], 1):
            if not hand[k] and not (tuned and abs(s[k]) >= CERTAIN) and any(s[j] * s[k] > 0 and abs(s[j]) >= sure[j] and float(x[j] @ x[k]) < 0.85 for j in ks[:n]):
                s[k] = -0.01 if s[k] > 0 else 0.01


# ---------------------------------------------------------------- 是否混了別人 / 拆分
def evidence(pid: int) -> dict:
    """看看這個人物是不是混了別人：同一張照片出現兩次以上，或被排除過很多張。"""
    photos = db.val("SELECT COUNT(DISTINCT media_id) FROM faces WHERE person_id=?", (pid,), 0)
    dup = db.val("SELECT COUNT(*) FROM (SELECT media_id FROM faces WHERE person_id=? GROUP BY media_id "
                 "HAVING COUNT(*) > 1)", (pid,), 0)
    rej = db.val("SELECT COUNT(*) FROM face_reject x JOIN faces f ON f.id=x.face_id WHERE x.person_id=? AND x.soft=0 "
                 "AND f.person_id IS NULL", (pid,), 0)
    return {"dup": dup, "rejected": rej, "mixed": bool((dup >= 10 and dup >= 0.05 * photos) or rej >= 10)}


def split(pid: int, other: int = 0) -> dict:
    """把一個人物分成兩群（只計算，不寫入）。other：已知的另一個人，他的臉當成範例。"""
    backfill_rejects()
    rows = db.q("SELECT f.id, f.media_id, f.person_id, f.manual, f.emb, f.score, f.size_px, m.taken_at FROM faces f "
                "JOIN media m ON m.id=f.media_id WHERE f.emb IS NOT NULL AND (f.person_id=? OR (f.person_id IS NULL "
                "AND f.id IN (SELECT face_id FROM face_reject WHERE person_id=?)) OR f.person_id=?) "
                "ORDER BY m.taken_at, f.id", (pid, pid, other))
    mine = np.array([r["person_id"] == pid for r in rows])
    if mine.sum() < 10:
        raise ValueError("這個人物的臉太少，不需要拆分；直接把認錯的臉選起來移走就好")
    x = _emb(rows)
    neg = ~mine
    by: dict[int, list[int]] = {}
    for i in np.nonzero(mine)[0]:
        by.setdefault(rows[i]["media_id"], []).append(int(i))
    pairs = np.array([v for v in by.values() if len(v) == 2 and float(x[v[0]] @ x[v[1]]) < 0.85] or
                     np.zeros((0, 2)), dtype=int)       # 太像的是拼貼或鏡子裡的同一個人
    rng = np.random.default_rng(0)
    if len(pairs) >= 20:
        d = x[pairs[:, 0]] - x[pairs[:, 1]]
        u = np.linalg.eigh(d.T @ d)[1][:, -1]
        mid = float(np.median((x[pairs[:, 0]] + x[pairs[:, 1]]) @ u / 2))
        score = x @ u - mid
    else:
        best = None
        for t in range(6):
            if neg.sum() >= 5:
                cn = x[neg].mean(0)
                low = x[mine] @ cn
                cp = x[mine][low <= np.percentile(low, 20)].mean(0)
            else:
                cp, cn = x[mine][rng.choice(int(mine.sum()), 2, False)]
            for _ in range(20):
                cp, cn = cp / np.linalg.norm(cp), cn / np.linalg.norm(cn)
                side = x @ cp > x @ cn
                side[neg & (neg.sum() >= 5)] = False
                if side.all() or not side.any():
                    break
                cp, cn = x[side].mean(0), x[~side].mean(0)
            fit = float(np.maximum(x @ cp, x @ cn).sum())
            if best is None or fit > best[0]:
                best = (fit, x @ (cp - cn))
            if neg.sum() >= 5:
                break
        score = best[1]
    if neg.any() and np.median(score[neg]) > 0:
        score = -score                                    # 使用者排除過的臉落在 B 群
    for _ in range(6):
        t = np.percentile(np.abs(score[mine]), 30)
        k = np.nonzero(mine & (np.abs(score) > t))[0]
        xs, ys, ws = [x[k]], [np.where(score[k] > 0, 1, -1)], [np.ones(k.size)]
        if neg.sum() >= 5:
            xs.append(x[neg])
            ys.append(np.full(int(neg.sum()), -1))
            ws.append(np.full(int(neg.sum()), 5.0))
        if len(pairs) >= 20:
            hi = score[pairs[:, 0]] > score[pairs[:, 1]]
            one, two = np.where(hi, pairs[:, 0], pairs[:, 1]), np.where(hi, pairs[:, 1], pairs[:, 0])
            xs += [x[one], x[two]]
            ys += [np.ones(len(pairs)), -np.ones(len(pairs))]
            ws += [np.full(len(pairs), 5.0)] * 2
        y = np.concatenate(ys)
        if not (y == 1).any() or not (y == -1).any():
            raise ValueError("看不出這個人物裡有兩個不同的人")
        score = _apply(_ridge(np.concatenate(xs), y, np.concatenate(ws)), x)
    a, b = mine & (score > SURE), mine & (score < -SURE)
    if a.sum() < 3 or b.sum() < 3:
        raise ValueError("看不出這個人物裡有兩個不同的人")

    def samples(mask: np.ndarray) -> list[int]:
        """挑清楚、有把握、而且平均分布在各個時期的臉。"""
        i = np.nonzero(mask)[0]
        good = np.array([(rows[k]["score"] or 0) >= 0.8 and (rows[k]["size_px"] or 0) >= 60 for k in i])
        i = i[good] if good.sum() >= 24 else i
        parts = np.array_split(i, min(24, i.size))
        return [rows[int(p[np.abs(score[p]).argmax()])]["id"] for p in parts if p.size]

    ca, cb = x[a].mean(0), x[b].mean(0)
    token = int(time.time() * 1000)
    _splits[pid] = {"token": token, "ids": [r["id"] for r in rows], "score": score, "mine": mine,
                    "manual": [bool(r["manual"]) for r in rows],
                    "other": np.array([bool(other) and r["person_id"] == other for r in rows])}
    apart = float(np.mean((score[pairs[:, 0]] > 0) != (score[pairs[:, 1]] > 0))) if len(pairs) else None
    return {"token": token, "a": {"count": int(a.sum()), "faces": samples(a)},
            "b": {"count": int(b.sum()), "faces": samples(b)}, "unsure": int((mine & (np.abs(score) <= SURE)).sum()),
            "similarity": round(float(ca @ cb / max(float(np.linalg.norm(ca) * np.linalg.norm(cb)), 1e-6)), 2),
            "dup": len(pairs), "apart": apart, "rejected": int(neg.sum())}


def apply_split(pid: int, token: int, keep: str, other: int, created: bool) -> dict:
    """套用拆分：keep（'a' / 'b'）那群留在原人物，另一群給 other，沒把握的列為待確認。可復原。"""
    sp = _splits.get(pid)
    if not sp or sp["token"] != token:
        raise ValueError("拆分結果已經過期，請重新拆分")
    sign = 1 if keep == "a" else -1
    now = {r["id"]: r for r in db.q("SELECT id, person_id, guess, locked, manual FROM faces WHERE person_id=? OR id IN "
                                    "(SELECT face_id FROM face_reject WHERE person_id=?)", (pid, pid))}
    upd = []
    back = [[r["id"], other, r["guess"], r["locked"]] for r in db.q(
        "SELECT id, guess, locked FROM faces WHERE person_id=? AND manual=0", (other,))]      # 另一人原有的臉，復原時用
    for i, s, mine, hand in zip(sp["ids"], sp["score"] * sign, sp["mine"], sp["manual"]):
        r = now.get(i)
        if r is None or r["manual"] or hand:
            continue
        if mine:
            if r["person_id"] != pid:
                continue
            t = (pid, None) if s > SURE else (other, None) if s < -SURE else (None, pid if s > 0 else other)
        elif r["person_id"] is None and s <= -VERY_SURE:
            t = (other, None)
        else:
            continue
        back.append([i, r["person_id"], r["guess"], r["locked"]])
        if t != (r["person_id"], r["guess"]):
            upd.append((*t, i))
    with db.wlock:
        c = db.conn()
        c.executemany("UPDATE faces SET person_id=?, guess=?, locked=0 WHERE id=?", upd)
        c.execute("INSERT OR IGNORE INTO person_link(a, b) VALUES(?,?)", (min(pid, other), max(pid, other)))
        c.execute("INSERT INTO kv(key, value) VALUES('split_undo', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (json.dumps({"person": pid, "other": other, "created": created, "faces": back}),))
        c.commit()
    _splits.pop(pid, None)
    log.info("拆分人物：%d 張臉重新分配", len(upd))
    return {"moved": sum(1 for u in upd if u[0] == other), "unsure": sum(1 for u in upd if u[0] is None)}


def undo_info() -> dict | None:
    v = db.kv_get("split_undo")
    return json.loads(v) if v else None


def undo_split() -> int:
    """復原上次拆分。之後才由使用者親自指定的臉不動。"""
    u = undo_info()
    if not u:
        raise ValueError("沒有可以復原的拆分")
    with db.wlock:
        c = db.conn()
        c.executemany("UPDATE faces SET person_id=?, guess=?, locked=? WHERE id=? AND manual=0",
                      [(p, g, k, i) for i, p, g, k in u["faces"]])
        c.execute("DELETE FROM person_link WHERE a=? AND b=?",
                  (min(u["person"], u["other"]), max(u["person"], u["other"])))
        c.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, '1')", (f"no_split:{u['person']}:{u['other']}",))
        if u["created"]:
            # 拆分後才自動歸給新人物的臉，也一起放回原人物
            c.execute("UPDATE faces SET person_id=? WHERE person_id=? AND manual=0", (u["person"], u["other"]))
            c.execute("UPDATE faces SET guess=? WHERE guess=?", (u["person"], u["other"]))
            if not c.execute("SELECT 1 FROM faces WHERE person_id=? LIMIT 1", (u["other"],)).fetchone():
                c.execute("DELETE FROM persons WHERE id=?", (u["other"],))
        c.execute("DELETE FROM pair_model WHERE a=? AND b=?",
                  (min(u["person"], u["other"]), max(u["person"], u["other"])))
        c.execute("DELETE FROM kv WHERE key='split_undo'")
        c.commit()
    return sum(1 for f in u["faces"] if f[1] != u["other"])
