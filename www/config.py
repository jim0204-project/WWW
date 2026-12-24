"""路徑、常數與使用者設定。"""
from __future__ import annotations

import contextvars
import glob
import json
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

APP_NAME = "時地人 WWW"
HOST = "127.0.0.1"

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA = ROOT / "data"
DB_PATH = DATA / "www.db"
THUMBS = DATA / "thumbs"
POSTERS = DATA / "posters"
FACE_CROPS = DATA / "faces"
TRANSCODED = DATA / "transcoded"
MODELS = DATA / "models"
GEO = DATA / "geo"
LOG_PATH = DATA / "www.log"
CONFIG_PATH = DATA / "config.json"
DEV = bool(os.environ.get("WWW_PORT"))               # 環境變數只供開發測試


def _port() -> int:
    """埠號：環境變數（測試）→ 設定檔 → 8088。改了要重新啟動才生效。"""
    try:
        p = int(os.environ.get("WWW_PORT") or json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")).get("port") or 8088)
        return p if 1024 <= p <= 65535 else 8088
    except (OSError, ValueError, TypeError, AttributeError):
        return 8088


PORT = _port()

RAW_EXT = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2", ".raf", ".pef", ".srw"}
IMAGE_EXT = {
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".bmp", ".webp",
    ".tif", ".tiff", ".heic", ".heif", ".avif",
} | RAW_EXT
VIDEO_EXT = {
    ".mp4", ".mov", ".m4v", ".wmv", ".avi", ".mkv", ".mts", ".m2ts", ".3gp", ".3g2",
    ".mpg", ".mpeg", ".webm", ".flv", ".asf", ".vob", ".mod", ".tod", ".divx", ".ogv",
}
# 瀏覽器可直接顯示的圖片格式
WEB_IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".webp", ".bmp", ".avif"}
# 可嘗試直接播放的影片容器（失敗時前端會改要求轉檔）
WEB_VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm"}

SKIP_DIRS = {"$recycle.bin", "system volume information", ".www_tmp", "@eadir", ".thumbnails"}
TMP_DIR_NAME = ".www_tmp"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEFAULTS = {
    "rescan_minutes": 15,
    "faces_enabled": True,
    "face_threshold": 0.5,
    "transcode_cache_gb": 20,
    "geo_auto_download": True,   # 遇到新的國家 / 地區時自動下載地名包
    "remote_enabled": True,      # 用 Tailscale 從外面連線
    "backup_dir": "",
    "backup_days": 1,            # 每隔幾天自動備份資料庫（0＝不自動）
    "backup_models": True,
    "github_auto": True,
}

# ---------------------------------------------------------------- 目前是哪一位使用者（照片庫）
LIB_SPAN = 1_000_000_000         # 每個照片庫的項目編號區間
_lib: contextvars.ContextVar[int | None] = contextvars.ContextVar("www_lib", default=None)


def current_lib() -> int:
    return _lib.get() or cfg.libraries()[0]["id"]


@contextmanager
def use_lib(lib_id: int):
    tok = _lib.set(lib_id)
    try:
        yield
    finally:
        _lib.reset(tok)


def bind_lib(fn):
    """讓函式在別的執行緒裡執行時，仍使用現在這位使用者的資料。"""
    lib_id = current_lib()

    def wrapped(*a, **kw):
        with use_lib(lib_id):
            return fn(*a, **kw)
    return wrapped


def lib_of_item(item_id: int) -> int:
    return item_id // LIB_SPAN + 1


class Config:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data = dict(DEFAULTS)
        self.on_change = None            # 使用者清單變動時通知系統匣更新選單
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                self._data.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")))
            except (OSError, ValueError):
                pass
            if not self._data.get("libraries"):          # 舊版只有一個資料夾 → 轉成第 1 位使用者
                self._data["libraries"] = [{"id": 1, "name": "我的照片", "photo_dir": self._data.get("photo_dir") or ""}]
            self._data.pop("photo_dir", None)

    # ---- 使用者（照片庫）
    def libraries(self) -> list[dict]:
        with self._lock:
            return [dict(x) for x in self._data["libraries"]]

    def library(self, lib_id: int) -> dict | None:
        return next((x for x in self.libraries() if x["id"] == lib_id), None)

    def add_library(self, name: str, photo_dir: str) -> dict:
        with self._lock:
            ids = [x["id"] for x in self._data["libraries"]]
            new = max(ids + [int(self._data.get("last_library_id") or 1)]) + 1      # 編號永不重複使用
            lib = {"id": new, "name": name, "photo_dir": photo_dir}
            self._data["libraries"].append(lib)
            self._data["last_library_id"] = new
            self.save()
            return dict(lib)

    def set_library(self, lib_id: int, **kw) -> None:
        with self._lock:
            for x in self._data["libraries"]:
                if x["id"] == lib_id:
                    x.update(kw)
            self.save()

    def remove_library(self, lib_id: int) -> None:
        with self._lock:
            self._data["libraries"] = [x for x in self._data["libraries"] if x["id"] != lib_id]
            self.save()

    def save(self) -> None:
        with self._lock:
            DATA.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(CONFIG_PATH)
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                pass

    def get(self, key: str):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def set(self, **kw) -> None:
        with self._lock:
            self._data.update(kw)
            self.save()

    @property
    def photo_dir(self) -> Path | None:
        p = ((self.library(current_lib()) or {}).get("photo_dir") or "").strip()
        return Path(p) if p else None


cfg = Config()


def ensure_dirs() -> None:
    for d in (DATA, THUMBS, POSTERS, FACE_CROPS, TRANSCODED, MODELS, GEO):
        d.mkdir(parents=True, exist_ok=True)
    for p in (ROOT / "assets" / "models").glob("*.npz"):      # 隨程式附的小模型
        if not (MODELS / p.name).exists():
            shutil.copyfile(p, MODELS / p.name)


def _find_tool(name: str) -> str | None:
    p = shutil.which(name)
    if p:
        return p
    local = os.environ.get("LOCALAPPDATA", "")
    patterns = [
        os.path.join(local, "Microsoft", "WinGet", "Links", name + ".exe"),
        os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin", name + ".exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "ffmpeg", "bin", name + ".exe"),
        r"C:\ffmpeg\bin\%s.exe" % name,
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")


def find_tailscale() -> str | None:
    p = shutil.which("tailscale")
    if p:
        return p
    cand = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
    return cand if os.path.exists(cand) else None


def run(cmd: list[str], timeout: float = 60, **kw) -> subprocess.CompletedProcess:
    """執行外部程式（不跳出主控台視窗）。"""
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, **kw)
