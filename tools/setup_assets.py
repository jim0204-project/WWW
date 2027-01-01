"""準備「時地人 WWW」需要的模型與資料（清單在 assets.json）。可重複執行，已存在的會略過。

  .venv\\Scripts\\python.exe tools\\setup_assets.py                       全部下載
  .venv\\Scripts\\python.exe tools\\setup_assets.py --skip category       不要分類模型
  .venv\\Scripts\\python.exe tools\\setup_assets.py --file D:\\buffalo_l.zip  用自己下載好的檔案
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ITEMS = json.loads((Path(__file__).parent / "assets.json").read_text(encoding="utf-8"))["items"]
UA = {"User-Agent": "Mozilla/5.0 (photo-organizer setup)"}

EN = os.environ.get("WWW_LANG") == "en"                       # 安裝檔用英文執行時


def L(zh: str, en: str) -> str:
    return en if EN else zh


def ready(f: dict) -> bool:
    p = ROOT / f["dest"]
    return p.exists() and p.stat().st_size >= f["min"]


def fetch(url: str, part: Path) -> None:
    """下載到 part；中斷時從斷掉的地方接著下載。"""
    for attempt in range(4):
        have = part.stat().st_size if part.exists() else 0
        try:
            req = urllib.request.Request(url, headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:                 # 伺服器不支援續傳：重來
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                done, last = have, -1
                with open(part, "ab" if have else "wb") as f:
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if total > 5 << 20 and done * 10 // total != last:
                            last = done * 10 // total
                            print(L(f"已下載 {last * 10}%（{done >> 20} / {total >> 20} MB）", f"{last * 10}% ({done >> 20} / {total >> 20} MB)"), flush=True)
                if total > have and done < total:
                    raise OSError(L("連線中斷", "the connection was lost"))
            return
        except OSError as e:
            if getattr(e, "code", 0) == 416:                 # 之前其實已經下載完，或殘檔不對：重來
                part.unlink(missing_ok=True)
            if attempt == 3:
                raise
            print(L(f"連線中斷，重試（{e}）", f"Connection lost, trying again ({e})"), flush=True)
            time.sleep(2 * (attempt + 1))


def place(f: dict, src: Path) -> None:
    """把下載好的（或使用者自己選的）檔案放到定位；壓縮檔只取需要的那一個，並核對內容。"""
    dest = ROOT / f["dest"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".new")
    try:
        if f.get("member") and zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as z:
                name = next((n for n in z.namelist() if n.rsplit("/", 1)[-1] == f["member"]), None)
                if not name:
                    raise ValueError(L(f"壓縮檔裡沒有 {f['member']}", f"{f['member']} is not in the ZIP"))
                with z.open(name) as a, open(tmp, "wb") as b:
                    shutil.copyfileobj(a, b, 1 << 20)
        else:
            shutil.copyfile(src, tmp)
        if tmp.stat().st_size < f["min"]:
            raise ValueError(L("檔案不完整", "the file is incomplete"))
        if f.get("sha256"):
            h = hashlib.sha256()
            with open(tmp, "rb") as a:
                while chunk := a.read(1 << 20):
                    h.update(chunk)
            if h.hexdigest() != f["sha256"]:
                raise ValueError(L("檔案內容和官方版本不同，沒有採用", "the file differs from the official version and was not used"))
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def names(f: dict) -> set[str]:
    return {f["url"].rsplit("/", 1)[-1].lower(), Path(f["dest"]).name.lower(), f.get("member", "").lower()} - {""}


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--skip", default="", help="不要準備的項目，用逗號分開")
    a.add_argument("--file", action="append", default=[], help="自己下載好的檔案，可以給很多次")
    o = a.parse_args()
    skip, own = set(filter(None, o.skip.split(","))), [Path(p) for p in o.file]
    failed = []
    for n, it in enumerate(ITEMS, 1):
        print(f"[{n}/{len(ITEMS)}] {it['en']['name'] if EN else it['name']}", flush=True)
        for f in it["files"]:
            label = Path(f["dest"]).name
            if ready(f):
                print(L(f"已經有了：{label}", f"Already here: {label}"))
                continue
            mine = next((p for p in own if p.name.lower() in names(f) and p.is_file()), None)
            if mine is None and it["id"] in skip:
                print(L(f"略過：{label}", f"Skipped: {label}"))
                continue
            part = ROOT / "data" / (f["url"].rsplit("/", 1)[-1] + ".part")
            try:
                if mine:
                    print(L(f"使用你選的檔案：{mine.name}", f"Using your file: {mine.name}"))
                    place(f, mine)
                else:
                    part.parent.mkdir(parents=True, exist_ok=True)
                    print(L(f"下載 {f['url']}", f"Downloading {f['url']}"), flush=True)
                    fetch(f["url"], part)
                    try:
                        place(f, part)
                    finally:
                        part.unlink(missing_ok=True)
                print(L(f"完成：{label}", f"Done: {label}"))
            except Exception as e:  # noqa: BLE001
                print(L(f"失敗：{label}：{e}", f"Failed: {label}: {e}"), flush=True)
                failed.append(it["name"])
    (ROOT / "data" / "geo" / "places.cache.pkl").unlink(missing_ok=True)
    if failed:
        print(L("沒有準備好：" + "、".join(dict.fromkeys(failed)), "Not ready: " + ", ".join(dict.fromkeys(failed))))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
