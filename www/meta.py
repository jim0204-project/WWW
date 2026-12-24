"""從照片 / 影片本身讀取拍攝時間、GPS、尺寸等資訊。

拍攝時間優先順序：
  照片：EXIF DateTimeOriginal → DateTimeDigitized → DateTime
  影片：QuickTime creationdate（當地時間）→ creation_time（UTC，換算成本機時區）
  都沒有：檔名裡的日期時間 → 檔案修改時間（絕不使用「存入電腦的時間」）
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timedelta, timezone

from PIL import Image

from .config import FFPROBE, RAW_EXT, run

MADE_EXT = {".png", ".jpg", ".jpeg", ".webp"}

log = logging.getLogger("www.meta")

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pillow_heif = None

Image.MAX_IMAGE_PIXELS = 400_000_000

_DT_RE = re.compile(r"(\d{4})\D(\d{1,2})\D(\d{1,2})\D+(\d{1,2})\D(\d{1,2})(?:\D(\d{1,2}))?")
_FN_FULL = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"[-_ T.]?([01]\d|2[0-3])[-_.:]?([0-5]\d)(?:[-_.:]?([0-5]\d))?(?!\d)")
_FN_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")
_ISO6709 = re.compile(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


def _valid(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.year < 1990 or dt > datetime.now() + timedelta(days=2):
        return None
    return dt


def parse_exif_dt(s) -> datetime | None:
    if not s:
        return None
    if isinstance(s, bytes):
        s = s.decode("ascii", "ignore")
    m = _DT_RE.search(str(s))
    if not m:
        return None
    y, mo, d, h, mi, sec = (int(x) if x else 0 for x in m.groups())
    try:
        return _valid(datetime(y, mo, d, h, mi, min(sec, 59)))
    except ValueError:
        return None


def from_filename(name: str) -> datetime | None:
    stem = os.path.splitext(name)[0]
    m = _FN_FULL.search(stem)
    if m:
        y, mo, d, h, mi, sec = (int(x) if x else 0 for x in m.groups())
        try:
            return _valid(datetime(y, mo, d, h, mi, sec))
        except ValueError:
            pass
    m = _FN_DATE.search(stem)
    if m:
        try:
            return _valid(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0))
        except ValueError:
            pass
    return None


def _gps_ok(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if math.isnan(lat) or math.isnan(lon):
        return False
    if abs(lat) > 90 or abs(lon) > 180:
        return False
    return not (abs(lat) < 1e-6 and abs(lon) < 1e-6)


def _dms(v, ref) -> float | None:
    try:
        d, m, s = (float(x) for x in v)
        deg = d + m / 60.0 + s / 3600.0
        if isinstance(ref, bytes):
            ref = ref.decode("ascii", "ignore")
        if str(ref).strip().upper() in ("S", "W"):
            deg = -deg
        return deg
    except Exception:  # noqa: BLE001
        return None


def _clean(s) -> str:
    if isinstance(s, bytes):
        s = s.decode("utf-8", "ignore")
    return str(s).replace("\x00", "").strip()


_C2PA = re.compile(rb"c2pa\.created.{0,24}?when.{0,6}?(20\d\d)-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d+)?Z", re.S)


def made_date(path: str) -> datetime | None:
    """AI 產生的圖片多半帶有「內容憑證」（C2PA），裡面記著製作時間（UTC）。"""
    try:
        with open(path, "rb") as f:
            m = _C2PA.search(f.read(400_000))
        if not m:
            return None
        utc = datetime(*(int(x) for x in m.groups()), tzinfo=timezone.utc)
        return _valid(utc.astimezone().replace(tzinfo=None))
    except (OSError, ValueError, OverflowError):
        return None


_XMP_MADE = re.compile(rb"xmp:CreateDate(?:>|=[\"'])(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d+)?(Z?)")


def xmp_made(path: str) -> datetime | None:
    """修圖軟體存檔時會把 EXIF 日期蓋成修圖那天，但原始的建立時間還留在 XMP 裡。"""
    try:
        with open(path, "rb") as f:
            m = _XMP_MADE.search(f.read())
        if not m:
            return None
        dt = datetime(*(int(x) for x in m.groups()[:6]))
        if m.group(7):
            dt = dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        return _valid(dt)
    except (OSError, ValueError, OverflowError):
        return None


def image_meta(path: str) -> dict:
    out: dict = {}
    ext = os.path.splitext(path)[1].lower()
    try:
        with Image.open(path) as im:
            w, h = im.size
            exif = im.getexif()
            if exif.get(0x0112, 1) in (5, 6, 7, 8):
                w, h = h, w
            out["width"], out["height"] = w, h
            try:
                ifd = exif.get_ifd(0x8769)
            except Exception:  # noqa: BLE001
                ifd = {}
            dt = parse_exif_dt(ifd.get(0x9003)) or parse_exif_dt(ifd.get(0x9004))
            if dt is None and (dt := parse_exif_dt(exif.get(0x0132))):       # 只有「修改時間」→ 可能是修圖那天
                made = xmp_made(path)
                dt = min(dt, made) if made else dt
            if dt:
                out["taken"], out["src"] = dt, "exif"
            try:
                gps = exif.get_ifd(0x8825)
            except Exception:  # noqa: BLE001
                gps = {}
            if gps and 2 in gps and 4 in gps:
                lat, lon = _dms(gps[2], gps.get(1, "N")), _dms(gps[4], gps.get(3, "E"))
                if lat is not None and lon is not None and _gps_ok(lat, lon):
                    out["lat"], out["lon"] = lat, lon
            cam = " ".join(x for x in (_clean(exif.get(0x010F, "")), _clean(exif.get(0x0110, ""))) if x)
            if cam:
                parts = cam.split()
                # 去掉廠牌重複（例如 "Apple Apple iPhone"）
                cam = " ".join(p for i, p in enumerate(parts) if p.lower() not in {q.lower() for q in parts[:i]})
                out["camera"] = cam[:80]
            if "taken" not in out and ext == ".png":
                dt = parse_exif_dt(im.info.get("Creation Time"))
                if dt:
                    out["taken"], out["src"] = dt, "exif"
    except Exception as e:  # noqa: BLE001
        if ext in RAW_EXT:
            out.update(_raw_meta(path))
        else:
            out["error"] = f"{type(e).__name__}: {e}"[:200]
    if ext in RAW_EXT and "taken" not in out:
        out.update({k: v for k, v in _raw_meta(path).items() if k not in out})
    if "taken" not in out and ext in MADE_EXT:
        dt = made_date(path)
        if dt:
            out["taken"], out["src"] = dt, "made"
    return out


def _raw_meta(path: str) -> dict:
    out: dict = {}
    try:
        import exifread  # type: ignore

        with open(path, "rb") as f:
            tags = exifread.process_file(f, details=False)
        dt = (parse_exif_dt(tags.get("EXIF DateTimeOriginal")) or parse_exif_dt(tags.get("EXIF DateTimeDigitized"))
              or parse_exif_dt(tags.get("Image DateTime")))
        if dt:
            out["taken"], out["src"] = dt, "exif"
        cam = " ".join(str(tags[k]) for k in ("Image Make", "Image Model") if k in tags).strip()
        if cam:
            out["camera"] = cam[:80]
    except Exception:  # noqa: BLE001
        pass
    try:
        import rawpy  # type: ignore

        with rawpy.imread(path) as raw:
            s = raw.sizes
            w, h = s.width, s.height
            if s.flip in (5, 6):
                w, h = h, w
            out["width"], out["height"] = w, h
    except Exception:  # noqa: BLE001
        pass
    return out


def _parse_video_dt(tags: dict) -> datetime | None:
    # Apple：帶時區的當地時間，直接取當地的時鐘時間
    s = tags.get("com.apple.quicktime.creationdate")
    if s:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})", s)
        if m:
            try:
                dt = _valid(datetime(*(int(x) for x in m.groups())))
                if dt:
                    return dt
            except ValueError:
                pass
    for key in ("creation_time", "date", "date_recorded", "datetimeoriginal", "creationdate"):
        s = tags.get(key)
        if not s:
            continue
        s = s.strip()
        try:
            iso = s.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is not None:
                dt = dt.astimezone().replace(tzinfo=None)   # UTC → 本機時區
            dt = _valid(dt.replace(microsecond=0))
            if dt:
                return dt
        except ValueError:
            dt = parse_exif_dt(s)
            if dt:
                return dt
    return None


def video_meta(path: str) -> dict:
    out: dict = {}
    if not FFPROBE:
        out["error"] = "找不到 ffprobe"
        return out
    try:
        r = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                timeout=60)
        info = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
    except Exception as e:  # noqa: BLE001
        out["error"] = f"ffprobe: {e}"[:200]
        return out
    fmt = info.get("format") or {}
    tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
    vstream = None
    for s in info.get("streams") or []:
        if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic", 0) != 1:
            vstream = s
            break
    if vstream:
        w, h = int(vstream.get("width") or 0), int(vstream.get("height") or 0)
        rot = 0
        stags = {str(k).lower(): str(v) for k, v in (vstream.get("tags") or {}).items()}
        try:
            rot = int(float(stags.get("rotate", 0)))
        except ValueError:
            rot = 0
        for sd in vstream.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rot = int(float(sd["rotation"]))
                except (TypeError, ValueError):
                    pass
        if abs(rot) % 180 == 90:
            w, h = h, w
        if w and h:
            out["width"], out["height"] = w, h
        out["vcodec"] = vstream.get("codec_name")
        for k, v in stags.items():
            tags.setdefault(k, v)
    try:
        dur = float(fmt.get("duration") or (vstream or {}).get("duration") or 0)
        if dur > 0:
            out["duration"] = dur
    except (TypeError, ValueError):
        pass
    dt = _parse_video_dt(tags)
    if dt:
        out["taken"], out["src"] = dt, "video"
    for key in ("com.apple.quicktime.location.iso6709", "location", "location-eng"):
        s = tags.get(key)
        if s:
            m = _ISO6709.match(s.strip())
            if m and _gps_ok(m.group(1), m.group(2)):
                out["lat"], out["lon"] = float(m.group(1)), float(m.group(2))
                break
    cam = " ".join(x for x in (tags.get("com.apple.quicktime.make", ""), tags.get("com.apple.quicktime.model", "")) if x)
    if cam:
        out["camera"] = cam[:80]
    if not vstream and "error" not in out:
        out["error"] = "沒有影像串流"
    return out


def extract(path: str, kind: int, st: os.stat_result | None = None) -> dict:
    """回傳完整的中繼資料；taken / src 一定有值。"""
    st = st or os.stat(path)
    out = video_meta(path) if kind == 1 else image_meta(path)
    if "taken" not in out:
        dt = from_filename(os.path.basename(path))
        if dt:
            out["taken"], out["src"] = dt, "filename"
        else:
            try:
                out["taken"] = datetime.fromtimestamp(st.st_mtime).replace(microsecond=0)
            except (OSError, ValueError, OverflowError):
                out["taken"] = datetime(2000, 1, 1)
            out["src"] = "mtime"
    return out


def utc_to_local(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
