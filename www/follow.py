"""把使用者的確認 / 排除帶到相似的臉，並提供復原。

* 很像使用者確認過的臉 → 一起確認
* 很像使用者排除過的臉 → 一起移走；有點像的不亂動，改列「待確認」
* 零散但有點像某位已命名人物的臉 → 列為那個人的「待確認」（faces.hint）

全部只從使用者親手標記的臉推算，每次重新計算，不會拿程式自己的猜測當教材。
相似度的取捨（以實際照片量測）：0.65 以上連姊弟也只有約 3% 會認錯，0.70 以上不到 1%。
"""
from __future__ import annotations

import logging
import time

import numpy as np

from . import db, facecheck, learn
from .config import current_lib

log = logging.getLogger("www.follow")

SAME = 0.70              # 已經有歸屬的臉，要這麼像才會跟著改
JOIN = 0.62              # 還沒歸屬（待確認、零散）的臉，這麼像就跟著確認；標記夠多時由 _tune 自動調整
ASK = 0.60               # 這麼像被排除的臉 → 列為待確認
MARGIN = 0.04
COPY = 0.85              # 同一張照片裡這麼像的兩張臉：拼貼或鏡子裡的同一個人
HINT = 0.40              # 零散的臉這麼像某人才拿來問
MAX_SHIFT = 0.25
APART = 0.45             # 兩群的中心要這麼不像，才算明顯是不同的人


_near: dict[int, tuple] = {}                             # 上次的「和各人標記最像的程度」


class Rules:
    def __init__(self) -> None:
        self.forced: dict[int, int] = {}                 # 臉 → 人物（很像使用者確認過的臉）
        self.strong: dict[int, set[int]] = {}            # 臉 → 確定不是的人物
        self.soft: dict[int, set[int]] = {}              # 臉 → 可能不是的人物
        self.near: dict[int, tuple[int, float]] = {}     # 容易搞混的一對：臉 → (最像誰的標記, 多像)

    def banned(self, fid: int) -> set[int]:
        return self.strong.get(fid, set()) | self.soft.get(fid, set())


def _rejected() -> list[tuple[int, int]]:
    out = {(r[0], r[1]) for r in db.q("SELECT face_id, person_id FROM face_reject")}
    out |= {(-r["b"], r["a"]) for r in db.q("SELECT a, b FROM person_reject WHERE b < 0")}   # 舊版：建議列按「不是」
    return sorted(out)


def rules() -> Rules:
    out = Rules()
    rej = _rejected()
    for f, p in rej:
        out.strong.setdefault(f, set()).add(p)
    rows = db.q(f"SELECT id, media_id, person_id, guess, manual, ({facecheck.CLEAR_SQL}) ok, emb, "
                "(SELECT substr(taken_at, 1, 10) FROM media WHERE id=media_id) d FROM faces "
                "WHERE emb IS NOT NULL ORDER BY id")
    if not rows:
        return out
    at = {r["id"]: k for k, r in enumerate(rows)}
    pos = [(k, r["person_id"]) for k, r in enumerate(rows) if r["manual"] and r["person_id"] and r["ok"]]
    neg = [(at[f], p) for f, p in rej if f in at and rows[at[f]]["ok"]]
    if not pos and not neg:
        return out
    x = learn._emb(rows)
    media = np.array([r["media_id"] for r in rows])
    named = {r[0] for r in db.q("SELECT id FROM persons WHERE name != ''")}
    people = sorted({p for _, p in pos} | {p for _, p in neg})

    key = (len(rows), rows[-1]["id"], hash((tuple(pos), tuple(neg), tuple(r["id"] for r in rows))))
    hit = _near.get(current_lib())

    def nearest(pairs: list, p: int) -> np.ndarray:
        """每張臉和「p 的標記」最像的程度；同一張照片裡的不同臉不算。"""
        k = np.array([i for i, q in pairs if q == p], dtype=int)
        best = np.full(len(rows), -1.0, np.float32)
        for s in range(0, k.size, 512):
            part = k[s:s + 512]
            sims = x @ x[part].T
            for c, i in enumerate(part):
                here = photo[media[i]]
                sims[here, c] = np.where(sims[here, c] < COPY, -1.0, sims[here, c])
            best = np.maximum(best, sims.max(1))
        return best

    if hit and hit[0] == key:                             # 標記沒有變 → 沿用上次算好的
        yes, no, join = hit[1:]
    else:
        photo: dict[int, list[int]] = {}
        for i, m in enumerate(media):
            photo.setdefault(m, []).append(i)
        yes = np.stack([nearest(pos, p) for p in people], 1)
        no = np.stack([nearest(neg, p) for p in people], 1)
        join = _tune(x, rows, pos)
        _near[current_lib()] = (key, yes, no, join)
    same = max(SAME, join + 0.05)
    n = np.arange(len(rows))
    top = yes.argmax(1)
    s = yes[n, top]
    other = yes.copy()
    other[n, top] = -1.0
    rival = np.maximum(other.max(1), no[n, top])
    who = np.array([r["person_id"] or 0 for r in rows])
    hand = np.array([bool(r["manual"]) for r in rows])
    ok = np.array([bool(r["ok"]) for r in rows])
    ppl = np.array(people)
    need = np.where(ok & ((who == 0) | (who == ppl[top])), join, same)
    link = _links()
    # 使用者按過「復原拆分」的人物：只動親手標記的臉，不自動帶走其他的
    keep = {int(r[0].split(":")[1]) for r in db.q("SELECT key FROM kv WHERE key LIKE 'no_split:%'")}
    for k in np.nonzero(~hand & (s >= min(join, ASK)) & (s >= rival + MARGIN))[0]:
        p = int(ppl[top[k]])
        now = who[k] or rows[k]["guess"] or 0
        if now and (now == p or now in link.get(p, ())) and p in link:
            out.near[rows[k]["id"]] = (p, float(s[k]))    # 長得很像的兩人不直接改判，交給專門的判斷參考
        elif s[k] >= need[k] and (now == p or now not in keep) and p not in out.strong.get(rows[k]["id"], ()):
            out.forced[rows[k]["id"]] = p
    for j, p in enumerate(people):
        away = ~hand & (no[:, j] >= yes[:, j] + MARGIN)
        strong = away & (no[:, j] >= SAME)
        # 容易搞混的一對人物另有專門的判斷，不必用「有點像」去問
        soft = away & ok & ~strong & (no[:, j] >= ASK) & (p not in link)
        mine = who == p
        if p in keep and p not in link:
            strong[mine] = soft[mine] = False
        cap = max(50, MAX_SHIFT * int(mine.sum()))
        if int((soft & mine).sum()) + int((strong & mine).sum()) > cap:
            soft[mine] = False
        if p not in link:
            grown = _grow(x, strong & ok, mine, ~hand & ok & (mine | (who == 0)) & (yes[:, j] < ASK))
            if grown is not None and int(((strong | grown) & mine).sum()) <= cap:
                strong |= grown
                soft &= ~grown
        if int((strong & mine).sum()) > cap:
            log.warning("人物 %d 有 %d 張臉很像被排除的臉，變動過大，這次不套用", p, int((strong & mine).sum()))
            strong[mine] = False
        for k in np.nonzero(strong)[0]:
            out.strong.setdefault(rows[k]["id"], set()).add(p)
        for k in np.nonzero(soft)[0]:
            if out.forced.get(rows[k]["id"]) != p:
                out.soft.setdefault(rows[k]["id"], set()).add(p)
    out.forced = {f: p for f, p in out.forced.items() if p in named or who[at[f]] == 0}
    return out


def _tune(x: np.ndarray, rows: list, pos: list) -> float:
    """拿使用者確認過的臉互相比對（不比同一天的），找出「多像就可以自動算同一人」的安全標準；認錯變多時自動變嚴。"""
    pair = {p for ab in learn.links() for p in ab}        # 長得很像的一對另有專門的標準
    k = np.array([i for i, p in pos if p not in pair], dtype=int)
    if k.size < 200:
        return JOIN
    if k.size > 6000:
        k = np.sort(np.random.default_rng(0).choice(k, 6000, False))
    who = np.array([rows[i]["person_id"] for i in k])
    day = np.array([rows[i]["d"] or "" for i in k])
    if np.unique(who).size < 2:
        return JOIN
    best, right = np.zeros(k.size), np.zeros(k.size, bool)
    for s in range(0, k.size, 1024):
        sims = x[k[s:s + 1024]] @ x[k].T
        sims[day[s:s + 1024, None] == day[None]] = -1.0
        top = sims.argmax(1)
        best[s:s + 1024] = sims[np.arange(len(top)), top]
        right[s:s + 1024] = who[top] == who[s:s + 1024]
    join = round(min(max(learn.lowest_safe(best, right) or JOIN, JOIN), 0.72), 3)
    log.info("自動調整辨識標準（一般人物）：%.2f", join)
    return join


def _grow(x: np.ndarray, out: np.ndarray, mine: np.ndarray, free: np.ndarray) -> np.ndarray | None:
    """被排除的臉明顯是另一個人時，把其餘更像那個人的臉也找出來。"""
    new = out.copy()
    for _ in range(8):
        keep = mine & ~new
        if new.sum() < 3 or keep.sum() < 10:
            return None
        a, b = x[new].mean(0), x[keep].mean(0)
        a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
        if float(a @ b) >= APART:                         # 其實很像同一個人（或兄弟姊妹）→ 不擴大
            return None
        sa = x @ a
        nxt = out | (free & (sa >= 0.4) & (sa >= x @ b + 0.1))
        if (nxt == new).all():
            break
        new = nxt
    return new


def settle(limit: int = 3) -> None:
    """分群到不再變動為止（通常再一次就夠），之後的復原才會完全一致。"""
    from .faces import cluster_pass

    old = None
    for _ in range(limit):
        now = {tuple(r) for r in db.q("SELECT id, person_id, guess FROM faces")}
        if now == old:
            return
        old = now
        cluster_pass()


def _links() -> dict[int, set[int]]:
    link: dict[int, set[int]] = {}
    for a, b in learn.links():
        link.setdefault(a, set()).add(b)
        link.setdefault(b, set()).add(a)
    return link


def apply(r: Rules) -> int:
    """依規則調整歸屬（在分群之前）。"""
    link = _links()
    upd = []
    for f in db.q("SELECT id, person_id p, guess g FROM faces WHERE manual=0"):
        i = f["id"]
        if i in r.forced:
            if f["p"] != r.forced[i] or f["g"]:
                upd.append((r.forced[i], None, i))
            continue
        ban = r.banned(i)
        now = f["p"] or f["g"]
        if now and now in ban and link.get(now, set()) <= ban:
            upd.append((None, None, i))
    db.executemany("UPDATE faces SET person_id=?, guess=?, locked=0 WHERE id=?", upd)
    return len(upd)


def hints(r: Rules) -> int:
    """零散的臉裡，有點像某位已命名人物的 → 列為待確認。"""
    rows = db.q(f"SELECT id, media_id, person_id, guess, emb, hint, hint_sim FROM faces WHERE emb IS NOT NULL AND "
                f"{facecheck.CLEAR_SQL} AND ((person_id IS NULL AND guess IS NULL AND COALESCE(fake, 0) < {facecheck.FAKE_FACE}) "
                "OR person_id IN (SELECT id FROM persons WHERE name != ''))")
    free = [k for k, f in enumerate(rows) if f["person_id"] is None]
    ref = np.array([k for k, f in enumerate(rows) if f["person_id"] is not None], dtype=int)
    want: dict[int, tuple[int, float]] = {}
    if free and ref.size:
        x = learn._emb(rows)
        who = np.array([rows[k]["person_id"] for k in ref])
        media = np.array([rows[k]["media_id"] for k in ref])
        people = np.unique(who)
        for s in range(0, len(free), 512):
            part = free[s:s + 512]
            sims = x[part] @ x[ref].T
            for k, row in zip(part, sims):
                f = rows[k]
                strong, soft = r.strong.get(f["id"], ()), r.soft.get(f["id"], ())
                here = media == f["media_id"]
                taken = set(who[here & (row < COPY)].tolist())             # 這個人已經在同一張照片裡
                best = None
                for p in people:
                    if p in strong or p in taken:
                        continue
                    v = float(row[who == p].max())
                    if v >= (0.5 if p in soft else HINT) and (best is None or v > best[1]):
                        best = (int(p), round(v, 3))
                if best:
                    want[f["id"]] = best
    upd = [(*want.get(f["id"], (None, None)), f["id"]) for f in db.q("SELECT id, hint, hint_sim FROM faces WHERE hint IS NOT NULL")
           if want.get(f["id"]) != (f["hint"], f["hint_sim"])]
    have = {f["id"] for f in rows if f["hint"] is not None}
    upd += [(p, v, i) for i, (p, v) in want.items() if i not in have]
    db.executemany("UPDATE faces SET hint=?, hint_sim=? WHERE id=?", upd)
    return len(want)


UNSURE = "(guess IN ({0}) OR (hint IN ({0}) AND person_id IS NULL AND guess IS NULL))"


def unsure_where(who: list[int]) -> str:
    return UNSURE.format(",".join(str(int(p)) for p in who))


# ---------------------------------------------------------------- 復原
_FACE = "person_id, guess, manual, locked, hint, hint_sim"
_undo: dict[int, dict] = {}


def _state() -> dict:
    t = lambda sql: {tuple(r) for r in db.q(sql)}          # noqa: E731
    return {"faces": {r[0]: tuple(r)[1:] for r in db.q(f"SELECT id, {_FACE} FROM faces")},
            "persons": t("SELECT * FROM persons"),
            "face_reject": t("SELECT * FROM face_reject"), "person_reject": t("SELECT * FROM person_reject"),
            "person_link": t("SELECT * FROM person_link"), "pair_model": t("SELECT * FROM pair_model"),
            "kv": t("SELECT * FROM kv WHERE key='split_undo' OR key LIKE 'no_split:%'")}


def act(fn, chosen: list[int], person: int | None = None, off: set[int] | None = None):
    """執行使用者的一次確認 / 排除。回傳 (fn 的結果, {more, less, undo})。

    more：另外自動加入 person 的張數；less：另外自動從 person / off 移走或不再詢問的張數。
    """
    from .faces import _cluster_lock

    with _cluster_lock:
        before = _state()
        res = fn()
        settle()
        after = _state()
    if person is None and off is None and isinstance(res, dict):
        person = res.get("person_id")
    target = off or ({person} if person else set())
    skip = set(chosen)
    more = less = 0
    for i, b in before["faces"].items():
        a = after["faces"].get(i)
        if a is None or i in skip or a[:4] == b[:4] and a[4] == b[4]:
            continue
        if person and a[0] == person and b[0] != person:
            more += 1
        elif {b[0], b[1], b[4]} & target and not {a[0], a[1], a[4]} & target:
            less += 1
    token = int(time.time() * 1000)
    changed = {i: (b, after["faces"][i]) for i, b in before["faces"].items() if after["faces"].get(i, b) != b}
    _undo[current_lib()] = {"id": token, "faces": changed, "before": {k: v for k, v in before.items() if k != "faces"},
                            "after": {k: v for k, v in after.items() if k != "faces"}}
    return res, {"more": more, "less": less, "undo": token}


def undo(token: int) -> int:
    """復原最近一次確認 / 排除，連同自動帶到的臉。之後又變動過的臉不動。"""
    from .faces import _cluster_lock

    u = _undo.get(current_lib())
    if not u or u["id"] != token:
        raise ValueError("只能復原最近一次的操作")
    with _cluster_lock, db.wlock:
        c = db.conn()
        now = {r[0]: tuple(r)[1:] for r in c.execute(f"SELECT id, {_FACE} FROM faces")}
        back = [(*b, i) for i, (b, a) in u["faces"].items() if i in now and now[i][:4] == a[:4]]
        for t in ("persons", "face_reject", "person_reject", "person_link", "pair_model", "kv"):
            old, new = u["before"][t], u["after"][t]
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            keys = [r[1] for r in c.execute(f"PRAGMA table_info({t})") if r[5]]
            at = [cols.index(k) for k in keys]
            if t != "persons":                             # 新增的人物留給清理程式，避免動到之後才掃描到的臉
                c.executemany(f"DELETE FROM {t} WHERE " + " AND ".join(f"{k}=?" for k in keys),
                              [tuple(r[k] for k in at) for r in new - old])
            c.executemany(f"INSERT OR REPLACE INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", list(old - new))
        c.executemany("UPDATE faces SET person_id=?, guess=?, manual=?, locked=?, hint=?, hint_sim=? WHERE id=?", back)
        c.commit()
        _undo.pop(current_lib(), None)
        made = {r[0] for r in u["after"]["persons"]} - {r[0] for r in u["before"]["persons"]}
        c.executemany("DELETE FROM persons WHERE id=? AND id NOT IN (SELECT person_id FROM faces WHERE person_id IS NOT NULL)",
                      [(i,) for i in made])
        c.commit()
    return len(back)
