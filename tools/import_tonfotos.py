"""把 Tonfotos 已確認的人名匯入目前的人臉（只讀取照片資料夾裡的 .tonfotos.ini，不更動 Tonfotos 的任何檔案）。

用法（請先結束「時地人」程式）：
    .venv\\Scripts\\python.exe tools\\import_tonfotos.py            只看會匯入什麼
    .venv\\Scripts\\python.exe tools\\import_tonfotos.py --apply    先備份資料庫再匯入
"""
from __future__ import annotations

import collections
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from www import db, faces, follow  # noqa: E402
from www.vec import units  # noqa: E402
from www.config import cfg  # noqa: E402

MIN_IOU = 0.3


def read(root: str) -> list[tuple]:
    """回傳 [(相對路徑, x, y, w, h, 名字)]。l、t 是臉的中心點。"""
    names, raw = {}, []
    for d, dirs, files in os.walk(root):
        if ".tonfotos.ini" not in files:
            continue
        with open(os.path.join(d, ".tonfotos.ini"), encoding="utf-8") as f:
            j = json.load(f)
        rel = os.path.relpath(d, root).replace("\\", "/")
        for x in j.get("data", []):
            for i in x.get("ids", []):
                names[i] = (x.get("person") or {}).get("name")
        for fn, v in j.get("files", {}).items():
            for x in (v.get("faces") or {}).values():
                q = x.get("v")
                if isinstance(q, dict) and q.get("p"):
                    path = fn if rel == "." else f"{rel}/{fn}"
                    raw.append((path.lower(), q["l"] - q["w"] / 2, q["t"] - q["h"] / 2, q["w"], q["h"], q["p"]))
    return [(*r[:5], names[r[5]]) for r in raw if names.get(r[5])]


def match(marks: list[tuple]) -> tuple[dict[int, str], int]:
    """對到我們偵測到的臉：{臉: 名字}。同一張臉只取重疊最多的一筆。"""
    media = {r["path"].replace("\\", "/").lower(): r["id"] for r in db.q("SELECT id, path FROM media")}
    boxes = collections.defaultdict(list)
    for r in db.q("SELECT id, media_id, x, y, w, h FROM faces WHERE emb IS NOT NULL"):
        boxes[r["media_id"]].append(r)
    best: dict[int, tuple[float, str]] = {}
    for path, x, y, w, h, name in marks:
        top = (MIN_IOU, None)
        for r in boxes.get(media.get(path), ()):
            ix = max(0.0, min(x + w, r["x"] + r["w"]) - max(x, r["x"]))
            iy = max(0.0, min(y + h, r["y"] + r["h"]) - max(y, r["y"]))
            iou = ix * iy / (w * h + r["w"] * r["h"] - ix * iy)
            if iou > top[0]:
                top = (iou, r["id"])
        if top[1] and top[0] > best.get(top[1], (0, ""))[0]:
            best[top[1]] = (top[0], name)
    return {f: n for f, (_, n) in best.items()}, len(marks) - len(best)


def doubtful(got: dict[int, str]) -> set[int]:
    """和其他標記明顯矛盾的（最像的 10 張裡至少 8 張是別人，而且很像）：可能是當初批次確認時混進去的。"""
    ids = list(got)
    rows = {r["id"]: r for r in db.q("SELECT id, emb FROM faces WHERE emb IS NOT NULL") if r["id"] in got}
    x = units([rows[i] for i in ids])
    who = np.array([got[i] for i in ids])
    out = set()
    for s in range(0, len(ids), 1024):
        sims = x[s:s + 1024] @ x.T
        sims[np.arange(len(sims)), np.arange(s, s + len(sims))] = -1
        near = np.argpartition(-sims, 10, axis=1)[:, :10]
        for k, n in enumerate(near):
            other = who[n] != who[s + k]
            if other.sum() >= 8 and sims[k][n[other]].max() >= 0.6:
                out.add(ids[s + k])
    return out


def people(got: dict[int, str]) -> dict[str, int | None]:
    """Tonfotos 的名字 → 這裡的人物。已命名的看重疊最多的那位（名字可能只寫了一部分）。"""
    now = {r["id"]: r["name"] for r in db.q("SELECT f.id, p.name FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.name != ''")}
    ids = {r["name"]: r["id"] for r in db.q("SELECT id, name FROM persons WHERE name != ''")}
    out: dict[str, int | None] = {}
    for name in sorted(set(got.values())):
        if name in ids:
            out[name] = ids[name]
            continue
        c = collections.Counter(now[f] for f, n in got.items() if n == name and f in now)
        top = c.most_common(1)
        similar = top and (top[0][0] in name or name in top[0][0])
        out[name] = ids[top[0][0]] if similar else None
    return out


def groups(got: dict[int, str]) -> dict[int, str]:
    """整組都是同一個人的未命名群組 → 整組命名。"""
    c: dict[int, collections.Counter] = {}
    for r in db.q("SELECT f.id, f.person_id p FROM faces f JOIN persons p ON p.id=f.person_id WHERE COALESCE(p.name, '')=''"):
        if r["id"] in got:
            c.setdefault(r["p"], collections.Counter())[got[r["id"]]] += 1
    return {p: k.most_common(1)[0][0] for p, k in c.items()
            if k.most_common(1)[0][1] >= 3 and k.most_common(1)[0][1] >= 0.95 * sum(k.values())}


def apply(got: dict[int, str]) -> dict:
    """寫入：你在這裡親自指定或排除過的，以這裡的為準。"""
    who, whole = people(got), groups(got)
    mine = {r[0] for r in db.q("SELECT id FROM faces WHERE manual=1")}
    no = {(r[0], r[1]) for r in db.q("SELECT face_id, person_id FROM face_reject")}
    for name, p in who.items():
        if p is None:
            who[name] = faces.create_person(name)
    for g, name in whole.items():
        faces.merge_persons([g], who[name])
    todo = [(who[n], f) for f, n in got.items() if f not in mine and (f, who[n]) not in no]
    db.executemany("UPDATE faces SET person_id=?, guess=NULL, manual=1, locked=0 WHERE id=?", todo)
    follow.settle(6)
    return {"faces": len(todo), "kept": len(got) - len(todo), "groups": len(whole)}


def summary() -> list[tuple]:
    return [(r[0], r[1], r[2]) for r in db.q(
        "SELECT p.name, (SELECT COUNT(*) FROM faces WHERE person_id=p.id), (SELECT COUNT(*) FROM faces WHERE guess=p.id "
        "OR (hint=p.id AND person_id IS NULL AND guess IS NULL)) FROM persons p WHERE p.name != '' ORDER BY 2 DESC")]


if __name__ == "__main__":
    db.init()
    marks = read(str(cfg.photo_dir))
    found, lost = match(marks)
    odd = doubtful(found)
    print(f"Tonfotos 標記 {len(marks)} 張臉，對上 {len(found)}，對不上 {lost}，與其他標記矛盾而略過 {len(odd)}")
    found = {f: n for f, n in found.items() if f not in odd}
    names = {r[0]: r[1] for r in db.q("SELECT id, name FROM persons")}
    for n, p in people(found).items():
        print(f"  {n} → {names[p] if p else '（新增）'}　{sum(v == n for v in found.values())} 張")
    if "--apply" in sys.argv:
        path = Path(db.path() if hasattr(db, "path") else Path(__file__).resolve().parent.parent / "data" / "www.db")
        bak = path.with_name(f"www-匯入前-{time.strftime('%Y%m%d-%H%M%S')}.db")
        a, b = sqlite3.connect(path), sqlite3.connect(bak)
        a.backup(b)
        a.close(), b.close()
        print("已備份", bak)
        print(apply(found))
    for row in summary():
        print("  ", *row)
