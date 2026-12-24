"""影像載入、縮圖、影片封面、感知雜湊、影片轉檔。"""
from __future__ import annotations

import io
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

from . import meta  # noqa: F401  （確保 HEIF 外掛已註冊）
from .config import (FFMPEG, NO_WINDOW, POSTERS, RAW_EXT, THUMBS, TRANSCODED, cfg, run)

log = logging.getLogger("www.imaging")

THUMB_SHORT = 320       # 縮圖短邊
POSTER_LONG = 1280      # 影片封面長邊


def thumb_path(mid: int) -> Path:
    return THUMBS / f"{mid // 1000:05d}" / f"{mid}.webp"


def poster_path(mid: int) -> Path:
    return POSTERS / f"{mid // 1000:05d}" / f"{mid}.jpg"


def open_image(path: str, max_side: int | None = None) -> Image.Image:
    """開啟圖片並轉正（套用 EXIF 方向），回傳 RGB。max_side 可讓 JPEG 以較小尺寸快速解碼。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in RAW_EXT:
        return _open_raw(path)
    im = Image.open(path)
    if max_side and im.format in ("JPEG", "MPO"):
        try:
            im.draft("RGB", (max_side, max_side))
        except Exception:  # noqa: BLE001
            pass
    try:
        if getattr(im, "is_animated", False):
            im.seek(0)
    except Exception:  # noqa: BLE001
        pass
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    return im


def _open_raw(path: str) -> Image.Image:
    import rawpy  # type: ignore

    with rawpy.imread(path) as raw:
        try:
            t = raw.extract_thumb()
            if t.format == rawpy.ThumbFormat.JPEG:
                im = Image.open(io.BytesIO(t.data))
                im = ImageOps.exif_transpose(im)
                if max(im.size) >= 1000:
                    return im.convert("RGB")
        except Exception:  # noqa: BLE001
            pass
        rgb = raw.postprocess(half_size=True, use_camera_wb=True, no_auto_bright=False)
    return Image.fromarray(rgb)


def dhash64(im: Image.Image) -> int:
    """64 位元差異雜湊（回傳有號整數以便存入 SQLite）。"""
    g = im.convert("L").resize((9, 8), Image.BILINEAR)
    px = g.tobytes()
    v = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            v = (v << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
    return v - (1 << 64) if v >= (1 << 63) else v


def save_thumb(im: Image.Image, mid: int) -> None:
    w, h = im.size
    if w <= 0 or h <= 0:
        raise ValueError("空白影像")
    scale = THUMB_SHORT / min(w, h)
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    # 極端長寬比（全景）限制長邊
    if max(tw, th) > THUMB_SHORT * 3:
        s2 = THUMB_SHORT * 3 / max(tw, th)
        tw, th = max(1, round(tw * s2)), max(1, round(th * s2))
    t = im if scale >= 1 else im.resize((tw, th), Image.LANCZOS, reducing_gap=2.0)
    p = thumb_path(mid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    t.save(tmp, "WEBP", quality=74, method=3)
    tmp.replace(p)


def make_poster(path: str, mid: int, duration: float | None) -> Path | None:
    """用 ffmpeg 擷取影片畫面當封面。"""
    if not FFMPEG:
        return None
    out = poster_path(mid)
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = f"scale='min({POSTER_LONG},iw)':'min({POSTER_LONG},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    seeks = []
    if duration and duration > 2:
        seeks.append(min(duration * 0.1, 3.0))
    seeks.append(0.0)
    for ss in seeks:
        try:
            run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{ss:.2f}", "-i", path,
                 "-frames:v", "1", "-vf", vf, "-q:v", "3", str(out)], timeout=120)
        except Exception:  # noqa: BLE001
            continue
        if out.exists() and out.stat().st_size > 500:
            return out
    out.unlink(missing_ok=True)
    return None


def render_preview(path: str, max_side: int) -> bytes:
    """把任何圖片轉成瀏覽器可顯示的 JPEG（給 HEIC / RAW / TIFF 或遠端省流量用）。"""
    im = open_image(path, max_side=max_side)
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS, reducing_gap=2.0)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86, optimize=False, progressive=True)
    return buf.getvalue()


# ---------------------------------------------------------------- 影片轉檔
class Transcoder:
    """把瀏覽器無法播放的影片（WMV、HEVC、AVI…）轉成 H.264 MP4 並快取。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[int, dict] = {}
        self._nvenc: bool | None = None

    def out_path(self, mid: int) -> Path:
        return TRANSCODED / f"{mid}.mp4"

    def _has_nvenc(self) -> bool:
        if self._nvenc is None:
            ok = False
            if FFMPEG:
                try:
                    r = run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                             "color=c=black:s=320x240:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"], timeout=20)
                    ok = r.returncode == 0
                except Exception:  # noqa: BLE001
                    ok = False
            self._nvenc = ok
            log.info("NVENC 硬體編碼：%s", "可用" if ok else "不可用，改用 CPU")
        return self._nvenc

    def status(self, mid: int) -> dict:
        if self.out_path(mid).exists():
            return {"state": "ready"}
        with self._lock:
            j = self._jobs.get(mid)
            if j:
                return {"state": j["state"], "progress": j["progress"], "error": j.get("error")}
        return {"state": "none"}

    def start(self, mid: int, src: str, duration: float | None) -> dict:
        if self.out_path(mid).exists():
            return {"state": "ready"}
        if not FFMPEG:
            return {"state": "error", "error": "找不到 ffmpeg，無法轉檔"}
        with self._lock:
            j = self._jobs.get(mid)
            if j and j["state"] == "running":
                return {"state": "running", "progress": j["progress"]}
            self._jobs[mid] = {"state": "running", "progress": 0.0}
        threading.Thread(target=self._work, args=(mid, src, duration), daemon=True, name=f"transcode-{mid}").start()
        return {"state": "running", "progress": 0.0}

    def _work(self, mid: int, src: str, duration: float | None) -> None:
        out = self.out_path(mid)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part.mp4")
        vf = ("scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,"
              "format=yuv420p")
        encoders = []
        if self._has_nvenc():
            encoders.append(["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "25", "-b:v", "0"])
        encoders.append(["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"])
        err = "轉檔失敗"
        for enc in encoders:
            cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                   "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, *enc,
                   "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart",
                   "-progress", "pipe:1", "-nostats", str(tmp)]
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=NO_WINDOW)
                assert p.stdout is not None
                for raw in p.stdout:
                    line = raw.decode("ascii", "ignore").strip()
                    if line.startswith("out_time_us=") and duration:
                        try:
                            us = int(line.split("=", 1)[1])
                            with self._lock:
                                self._jobs[mid]["progress"] = max(0.0, min(0.99, us / 1e6 / duration))
                        except ValueError:
                            pass
                p.wait()
                if p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
                    tmp.replace(out)
                    with self._lock:
                        self._jobs.pop(mid, None)
                    self._trim_cache()
                    return
                err = (p.stderr.read().decode("utf-8", "ignore") if p.stderr else "")[-300:] or err
            except Exception as e:  # noqa: BLE001
                err = str(e)
            tmp.unlink(missing_ok=True)
        with self._lock:
            self._jobs[mid] = {"state": "error", "progress": 0.0, "error": err}

    def _trim_cache(self) -> None:
        limit = float(cfg.get("transcode_cache_gb") or 20) * (1 << 30)
        try:
            files = sorted((f for f in TRANSCODED.glob("*.mp4") if not f.name.endswith(".part.mp4")),
                           key=lambda f: f.stat().st_atime)
            total = sum(f.stat().st_size for f in files)
            while files and total > limit:
                f = files.pop(0)
                total -= f.stat().st_size
                f.unlink(missing_ok=True)
        except OSError:
            pass

    def drop(self, mid: int) -> None:
        self.out_path(mid).unlink(missing_ok=True)


transcoder = Transcoder()


def remove_derived(mid: int) -> None:
    """刪除某個項目的縮圖、封面、轉檔快取。"""
    for p in (thumb_path(mid), poster_path(mid), transcoder.out_path(mid)):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def wait_stable(path: str, tries: int = 3) -> bool:
    """確認檔案沒有正在被寫入（複製中）。"""
    try:
        s1 = os.path.getsize(path)
        for _ in range(tries):
            time.sleep(0.2)
            s2 = os.path.getsize(path)
            if s1 == s2:
                return True
            s1 = s2
    except OSError:
        return False
    return False
