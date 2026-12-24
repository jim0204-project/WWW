"""下載「時地人 WWW」需要的外部資源（只需執行一次，可重複執行，已存在的會略過）。

  1. 人臉偵測模型  YuNet            (OpenCV Zoo, ~230 KB)
  2. 人臉特徵模型  ArcFace w600k_r50 (InsightFace buffalo_l, 壓縮檔 ~280 MB，僅限非商業用途)
  3. 離線地名資料  GeoNames cities1000 (~10 MB, CC BY 4.0)
  4. 地圖元件      Leaflet 1.9.4

執行： .venv\\Scripts\\python.exe tools\\setup_assets.py
"""
from __future__ import annotations

import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "data" / "models"
GEO = ROOT / "data" / "geo"
VENDOR = ROOT / "web" / "vendor"
UA = {"User-Agent": "Mozilla/5.0 (photo-organizer setup)"}


def fetch(url: str, dest: Path, min_size: int = 1) -> bool:
    if dest.exists() and dest.stat().st_size >= min_size:
        print(f"  已存在  {dest.name}")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"  下載中  {url}")
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            last = -1
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    pct = done * 100 // total
                    if pct // 10 != last:
                        last = pct // 10
                        print(f"    {pct:3d}%  ({done >> 20} / {total >> 20} MB)", flush=True)
        if tmp.stat().st_size < min_size:
            raise RuntimeError(f"檔案過小（{tmp.stat().st_size} bytes）")
        tmp.replace(dest)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"  失敗    {dest.name}: {e}")
        tmp.unlink(missing_ok=True)
        return False


def main() -> int:
    ok = True
    print("[1/4] 人臉偵測模型 YuNet")
    ok &= fetch(
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        MODELS / "face_detection_yunet_2023mar.onnx", 100_000)

    print("[2/4] 人臉特徵模型 ArcFace (buffalo_l)")
    rec = MODELS / "w600k_r50.onnx"
    if rec.exists() and rec.stat().st_size > 100_000_000:
        print("  已存在  w600k_r50.onnx")
    else:
        z = MODELS / "buffalo_l.zip"
        if fetch("https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
                 z, 200_000_000):
            with zipfile.ZipFile(z) as zf:
                name = next(n for n in zf.namelist() if n.endswith("w600k_r50.onnx"))
                with zf.open(name) as src, open(rec, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            z.unlink(missing_ok=True)
            print("  已解出  w600k_r50.onnx")
        else:
            ok = False

    print("[3/4] 離線地名資料 GeoNames")
    cities = GEO / "cities1000.txt"
    if cities.exists() and cities.stat().st_size > 10_000_000:
        print("  已存在  cities1000.txt")
    else:
        z = GEO / "cities1000.zip"
        if fetch("https://download.geonames.org/export/dump/cities1000.zip", z, 1_000_000):
            with zipfile.ZipFile(z) as zf:
                zf.extract("cities1000.txt", GEO)
            z.unlink(missing_ok=True)
        else:
            ok = False
    ok &= fetch("https://download.geonames.org/export/dump/admin1CodesASCII.txt",
                GEO / "admin1CodesASCII.txt", 10_000)
    ok &= fetch("https://download.geonames.org/export/dump/countryInfo.txt",
                GEO / "countryInfo.txt", 10_000)
    tw = GEO / "TW.txt"   # 台灣細到鄉鎮市區 / 村里
    if tw.exists() and tw.stat().st_size > 1_000_000:
        print("  已存在  TW.txt")
    else:
        z = GEO / "TW.zip"
        if fetch("https://download.geonames.org/export/dump/TW.zip", z, 500_000):
            with zipfile.ZipFile(z) as zf:
                zf.extract("TW.txt", GEO)
            z.unlink(missing_ok=True)
        else:
            ok = False
    (GEO / "places.cache.pkl").unlink(missing_ok=True)

    print("[4/4] 地圖元件 Leaflet")
    base = "https://unpkg.com/leaflet@1.9.4/dist/"
    ok &= fetch(base + "leaflet.js", VENDOR / "leaflet" / "leaflet.js", 50_000)
    ok &= fetch(base + "leaflet.css", VENDOR / "leaflet" / "leaflet.css", 5_000)

    print("完成" if ok else "部分資源下載失敗，請檢查網路後再執行一次")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
