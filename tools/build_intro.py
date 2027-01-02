"""重畫介紹圖（docs/intro.zh-TW.png、docs/intro.en.png），並把更新內容寫進 README.md、README.en.md。

改版時 www/publish.py 會自動呼叫；也可手動執行：
  .venv\\Scripts\\python.exe -m tools.build_intro
版面在 intro.html，圖上的中文在 [[ ]] 裡，英文在下面的 EN；每一版的更新內容寫在 changes.json。
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .build_installer import ROOT, version

HERE = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
INFO = DOCS / "intro.json"                          # 上次畫的是什麼內容
IMAGES = {"zh": DOCS / "intro.zh-TW.png", "en": DOCS / "intro.en.png"}
READMES = {"zh": ROOT / "README.md", "en": ROOT / "README.en.md"}
SIZE = (1600, 2390)
SHOWN = 3                                           # README 列出最近幾版
MARK = ("<!-- changes -->", "<!-- /changes -->")

EN = {
    "時地人": "WWW", "版本": "Version", "時": "When", "地": "Where", "人": "Who",
    "把家裡的電腦": "Turn your home PC", "變成照片 NAS": "into a photo NAS",
    "人在外面，打開手機就能看家裡的照片影片": "See the photos on your home PC from your phone",
    "免費": "Free", "不用買雲端硬碟": "No cloud storage to buy", "家裡的電腦": "Your home PC", "你的手機": "Your phone",
    "10 月 12 日": "Oct 12", "10 月 5 日": "Oct 5", "9 月 28 日": "Sep 28", "2026 年 10 月": "October 2026", "2026 年 2 月": "February 2026", "2025 年 8 月": "August 2025",
    "時間分類": "Sorted by date", "依拍攝日期自動排好": "Arranged by date taken", "地圖辨識": "Photo map", "在哪裡拍的，地圖上找": "Find photos by place",
    "人臉辨識": "Face recognition", "同一個人自動分在一起": "Groups the same person", "台北": "Taipei", "富士山": "Mt. Fuji", "札幌": "Sapporo",
    "媽媽": "Mom", "爸爸": "Dad", "妹妹": "Sis", "阿公": "Grandpa",
    "備份到指定位置": "Back up anywhere you like", "選好資料夾，每天定時備份": "Pick a folder, backed up every day", "照片資料夾": "Photo folder", "每天自動": "Every day", "外接硬碟": "External drive",
    "抓出重複照片": "Find duplicate photos", "同一張存了好幾份，也能一次找出來": "Extra copies of the same photo, found at once", "保留": "Keep", "重複": "Copy", "回收筒": "Recycle Bin",
    "一鍵改名": "1-click rename", "檔名改成拍攝時間，": "Files named by date taken,", "還會依年月放進資料夾": "sorted by year and month",
    "自動分類": "Sorted by type", "截圖、發票、美食、風景": "Screenshots, receipts, food", "修正日期": "Fix dates", "找回照片真正的拍攝時間": "Recovers the real date taken",
    "歷史上的今天": "On this day", "看往年同一天的照片": "Same day in past years", "打字找照片": "Type to search", "帳號、金額、狗、白色汽車": "Text in pictures, dog, white car",
    "多人使用": "For the family", "每個人有自己的照片庫": "Everyone has their own library", "照片不上傳": "Nothing uploaded", "分析都在自己電腦完成": "All done on your own PC",
    "這一版更新": "What’s new", "支援繁體中文與英文　·　開放原始碼，MIT 授權": "English and Traditional Chinese  ·  Open source, MIT License", "地圖資料：GeoNames": "Map data: GeoNames",
}


def changes() -> dict:
    return json.loads((HERE / "changes.json").read_text(encoding="utf-8"))


def page(lang: str) -> str:
    ver = version()
    news = "".join(f"<li>{html.escape(x)}</li>" for x in changes()[ver][lang][:4])

    def text(m: re.Match) -> str:
        z = m[1]
        if z in ("lang", "news"):
            return lang if z == "lang" else news
        if z == "版本":
            return f"{z if lang == 'zh' else EN[z]} {ver}"
        return z if lang == "zh" else html.escape(EN[z]) if z else ""

    return re.sub(r"\[\[(.*?)\]\]", text, (HERE / "intro.html").read_text(encoding="utf-8"))


def edge() -> str:
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and p.exists():
            return str(p)
    raise RuntimeError("找不到 Microsoft Edge，無法重畫介紹圖")


def draw(src: str, out: Path) -> None:
    from PIL import Image

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        f, shot = Path(t) / "intro.html", Path(t) / "intro.png"
        f.write_text(src, encoding="utf-8")
        subprocess.run([edge(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--force-device-scale-factor=1.5",
                        f"--window-size={SIZE[0]},{SIZE[1]}", f"--user-data-dir={Path(t) / 'profile'}", f"--screenshot={shot}", f.as_uri()],
                       capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not shot.exists():
            raise RuntimeError("介紹圖沒有畫成功，稍後會再試")
        out.parent.mkdir(exist_ok=True)
        Image.open(shot).convert("RGB").save(out, optimize=True)


def update_readme(lang: str) -> None:
    lines = []
    for ver, c in list(changes().items())[:SHOWN]:
        lines += [f"**{ver}**", "", *(f"- {x}" for x in c[lang]), ""]
    p = READMES[lang]
    text = p.read_bytes().decode("utf-8")
    a, b = (text.index(m) for m in MARK)
    new = text[:a] + MARK[0] + "\n" + "\n".join(lines).rstrip() + "\n" + text[b:]
    if new != text:
        p.write_bytes(new.encode("utf-8"))


def build_if_changed() -> bool:
    """內容或版本有變才重畫。回傳有沒有重畫。"""
    if version() not in changes():
        raise RuntimeError(f"還沒有寫 {version()} 版的更新內容（tools/changes.json）")
    for lang in READMES:
        update_readme(lang)
    pages = {lang: page(lang) for lang in IMAGES}
    now = {lang: hashlib.sha256(src.encode()).hexdigest()[:16] for lang, src in pages.items()}
    try:
        old = json.loads(INFO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    todo = [lang for lang in IMAGES if old.get(lang) != now[lang] or not IMAGES[lang].exists()]
    for lang in todo:
        draw(pages[lang], IMAGES[lang])
    if todo:
        INFO.write_text(json.dumps(now), encoding="utf-8")
    return bool(todo)


if __name__ == "__main__":
    print("重畫完成" if build_if_changed() else "沒有變動")
