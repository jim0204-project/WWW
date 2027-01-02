"""圖片裡的文字：用 Windows 內建的文字辨識讀出來存進資料庫，供搜尋帳號、金額、姓名等。

* 完全在這台電腦上執行。讀出來的文字可能有帳號等私人資料：不寫進記錄檔，資料庫備份也不包含（backup.py）。
* 先讀截圖、收據、文件這類文字多的，再讀其他照片；影片不讀。
"""
from __future__ import annotations

import base64
import io
import logging
import os
import re
import struct
import subprocess
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import db, imaging
from .config import NO_WINDOW, bind_lib

log = logging.getLogger("www.ocr")

SCRIPT = Path(__file__).with_name("ocr.ps1")
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
VERSION = 1                       # 讀取方式改版時加一，會重讀
WORKERS = 2
BATCH = 24
MAX_LONG, TILE, OVERLAP = 3200, 3000, 160
FIRST = ("screenshot", "receipt", "document", "card", "note", "code", "monitor", "map", "product", "art")      # 先讀這幾類
BELOW_NORMAL = 0x4000             # 低優先權：不影響使用電腦


class Unavailable(RuntimeError):
    pass


class _Helper:
    """一個辨識程序。主程式結束時輸入會關閉，它就跟著結束。"""

    def __init__(self) -> None:
        self.p = subprocess.Popen([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW | BELOW_NORMAL)
        if not self._answer(40).startswith("ready"):
            self.close()
            raise Unavailable

    def _answer(self, timeout: float) -> str:
        t = threading.Timer(timeout, self.p.kill)
        t.start()
        try:
            line = self.p.stdout.readline()
        finally:
            t.cancel()
        if not line:
            raise OSError("文字辨識程序停止了")
        return base64.b64decode(line).decode("utf-8", "replace")

    def read(self, im: Image.Image) -> str:
        buf = io.BytesIO()
        im.save(buf, "BMP")
        self.p.stdin.write(struct.pack("<i", buf.tell()) + buf.getvalue())
        self.p.stdin.flush()
        a = self._answer(60)
        if a[:1] != "+":
            raise ValueError("這張圖無法辨識文字")
        return a[1:]

    def close(self) -> None:
        for s in (self.p.stdin, self.p.stdout):
            try:
                s.close()
            except OSError:
                pass
        try:
            self.p.wait(3)
        except subprocess.TimeoutExpired:
            self.p.kill()


def tiles(im: Image.Image) -> list[Image.Image]:
    """調成適合辨識的大小；很長的截圖切成好幾段（前後重疊一點，字才不會被切斷）。"""
    im = im.convert("L")
    w, h = im.size
    if h > w * 2.6:
        s = min(1.0, 1600 / w) if w >= 700 else min(2.0, 1000 / w)
    else:
        s = min(1.0, MAX_LONG / max(w, h)) if min(w, h) >= 800 else min(2.0, 1000 / min(w, h), MAX_LONG / max(w, h))
    if abs(s - 1) > 0.02:
        im = im.resize((max(40, round(w * s)), max(40, round(h * s))), Image.LANCZOS)
    elif min(w, h) < 40:
        im = im.resize((max(40, w), max(40, h)))
    w, h = im.size
    if h <= MAX_LONG:
        return [im]
    return [im.crop((0, y, w, min(h, y + TILE))) for y in range(0, h - OVERLAP, TILE - OVERLAP)]


_HAN = r"\u3400-\u9fff"


def clean(text: str) -> str:
    """辨識結果的中文字之間都有空格，拿掉。"""
    text = re.sub(rf"(?<=[{_HAN}，。、：；！？（）「」]) (?=[{_HAN}，。、：；！？（）「」])", "", text)
    text = re.sub(r"(?<=[\d*]) ?[一—–] ?(?=[\d*])", "-", text)
    text = re.sub(r"(?<=\*) (?=\*)", "", re.sub(r"(?<=\d) ?([:,./]) ?(?=\d)", r"\1", text))
    return "\n".join(x for x in (re.sub(r" +", " ", s).strip() for s in text.split("\n")) if x)


def norm(text: str) -> str:
    """比對用：全形轉半形、不分大小寫，去掉空格、逗號、連字號等；數字裡認錯的 O、l 改回來。換行保留。"""
    t = unicodedata.normalize("NFKC", text).lower().replace("臺", "台")
    t = re.sub(r"(?<=[\d*]) *[一—–ー] *(?=[\d*])", "", t)            # 帳號中間的「-」常被認成「一」
    t = re.sub(r"[^\w\n]|_", "", t)

    def digits(m: re.Match) -> str:
        s = m[0]
        return s.translate(_LOOK) if sum(c.isdigit() for c in s) >= len(s) * 0.6 else s
    return re.sub(r"(?<![a-z\d])[\doli]{4,}(?![a-z\d])", digits, t)


_LOOK = str.maketrans("oli", "011")


def terms(query: str) -> list[str]:
    """搜尋的字 → 每一項都要有。分段輸入的帳號（1234 5678）當成一串。"""
    parts = [x for x in (norm(s).replace("\n", "") for s in query.split()) if x]
    return ["".join(parts)] if parts and all(x.isdigit() for x in parts) else parts


def where(query: str) -> tuple[str, list]:
    """→ 找出符合項目編號的 SQL"""
    t = terms(query)
    if not t or len("".join(t)) < 2 and t[0].isascii():             # 只有一個英文字母或數字：幾乎每張都有
        return "SELECT NULL WHERE 0", []
    conds, args = [], []
    for x in t:
        if x.isdigit() and len(x) >= 8:                             # 帳號可能被分成兩行
            conds.append("instr(replace(norm, char(10), ''), ?) > 0")
        else:
            conds.append("instr(norm, ?) > 0")
        args.append(x)
    return f"SELECT media_id FROM media_text WHERE norm != '' AND {' AND '.join(conds)}", args


class Reader:
    def __init__(self) -> None:
        self._pool: ThreadPoolExecutor | None = None
        self._helpers: list[_Helper] = []
        self._spare: list[_Helper] = []
        self._local = threading.local()
        self._lock = threading.RLock()
        self._active = 0
        self._timer: threading.Timer | None = None
        self.missing = False          # 這台 Windows 沒有文字辨識的語言

    @property
    def available(self) -> bool:
        return POWERSHELL.exists() and not self.missing

    def load(self) -> bool:
        with self._lock:
            if self._pool:
                return True
            try:
                self._helpers = [_Helper()]
            except Unavailable:
                self.missing = True
                log.warning("這台電腦的 Windows 沒有安裝文字辨識")
                return False
            except Exception:  # noqa: BLE001
                log.exception("文字辨識無法啟動")
                return False
            self._spare, self._local = self._helpers[:], threading.local()
            self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="ocr")
            return True

    def close(self) -> None:
        """一陣子沒有用就結束辨識程序，不佔記憶體。"""
        with self._lock:
            if self._active or not self._pool:
                return
            self._pool.shutdown(wait=True)
            self._pool = None
            for h in self._helpers:
                h.close()
            self._helpers, self._spare = [], []

    def _helper(self) -> _Helper:
        h = getattr(self._local, "h", None)
        if h is None or h.p.poll() is not None:
            with self._lock:
                h = self._spare.pop() if self._spare else None
            if h is None:
                h = _Helper()
                with self._lock:
                    self._helpers.append(h)
            self._local.h = h
        return h

    def read(self, im: Image.Image) -> str:
        return clean("\n".join(self._helper().read(t) for t in tiles(im)))

    def _one(self, root: str, r) -> tuple[int, str | None]:
        try:
            return r["id"], self.read(imaging.frame(os.path.join(root, r["path"]), r["kind"], r["id"], None, MAX_LONG if (r["height"] or 0) <= (r["width"] or 0) * 2.6 else 20000))
        except Exception as e:  # noqa: BLE001
            log.info("項目 %s 讀不出文字：%s", r["id"], type(e).__name__)
            return r["id"], None

    def batch(self, root: str, ids: list[int]) -> None:
        rows = db.q(f"SELECT id, path, kind, width, height FROM media WHERE id IN ({db.marks(ids)})", ids)
        with self._lock:
            if not self.load():
                raise RuntimeError("文字辨識無法啟動")
            self._active += 1
        try:
            done = list(self._pool.map(bind_lib(lambda r: self._one(root, r)), rows))
        finally:
            with self._lock:
                self._active -= 1
                if self._timer:
                    self._timer.cancel()
                self._timer = threading.Timer(90, self.close)
                self._timer.daemon = True
                self._timer.start()
        db.executemany("INSERT OR REPLACE INTO media_text(media_id, text, norm, v) SELECT ?, ?, ?, ? WHERE EXISTS(SELECT 1 FROM media WHERE id=?)",
                       [(i, t, norm(t) if t else "", VERSION, i) for i, t in done])


reader = Reader()

_TODO = "media m WHERE m.kind=0 AND m.twin_of IS NULL AND (m.processed & 1)"


def pending() -> list[int]:
    return db.col(f"SELECT m.id FROM {_TODO} AND NOT EXISTS(SELECT 1 FROM media_text t WHERE t.media_id=m.id AND t.v=?) "
                  f"ORDER BY COALESCE(m.category, '') IN ({db.marks(FIRST)}) DESC, m.taken_at DESC", (VERSION, *FIRST))


def progress() -> dict:
    total = db.count(_TODO)
    done = db.count(f"{_TODO} AND EXISTS(SELECT 1 FROM media_text t WHERE t.media_id=m.id AND t.v=?)", (VERSION,))
    return {"done": done, "total": total, "available": reader.available}
