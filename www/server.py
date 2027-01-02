"""FastAPI 網頁伺服器與 API。"""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
import string
import threading
from contextlib import contextmanager, suppress
from datetime import date
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel

from . import (__version__, backup, categories, dates, db, dupes, faces, facecheck, follow, icloud, imaging, learn, libs, ocr, organize,
               publish, remote, search, syncer, twins)
from .config import APP_NAME, FFMPEG, PORT, WEB, WEB_IMAGE_EXT, WEB_VIDEO_EXT, cfg, current_lib, lib_of_item, use_lib
from .geo import geocoder
from .scanner import ensure_thumb, scanner, scanners

log = logging.getLogger("www.server")

app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)

MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".jpe": "image/jpeg", ".jfif": "image/jpeg",
        ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp", ".avif": "image/avif"}
DIRECT_CODECS = {"h264", "vp8", "vp9", "av1", "hevc"}
_thumb_locks = [threading.Lock() for _ in range(32)]
_preview_sem = threading.Semaphore(4)


# ---------------------------------------------------------------- 安全：只接受本機與自己 tailnet 的請求
def _host_ok(host: str) -> bool:
    h = host.rsplit(":", 1)[0].strip("[]").lower() if host else ""
    if h in ("127.0.0.1", "localhost", "::1") or h.endswith(".ts.net"):
        return True
    st = remote.tailscale_status()
    return bool(h) and h in {st.get("ip"), (st.get("dns") or "").split(".")[0]}


_ITEM_URL = re.compile(r"^/(?:thumb|poster|img|orig|video|face|api/media|api/video)/(\d{1,15})(?:/|$)")


def _request_lib(request: Request) -> int | None:
    """這個請求屬於哪一位使用者：項目網址看編號，其餘看 X-Library 標頭（或 lib 參數）。找不到時回傳 None。"""
    m = _ITEM_URL.match(request.url.path)
    if m:
        lib = lib_of_item(int(m.group(1)))
    else:
        v = request.headers.get("x-library") or request.query_params.get("lib") or ""
        if not v or not request.url.path.startswith("/api/"):
            return cfg.libraries()[0]["id"]
        lib = int(v) if v.isdigit() else 0
    return lib if cfg.library(lib) else None


class TextGzip:
    """只壓縮資料與程式（手機在外面用行動網路時少傳很多）；照片影片本來就壓縮過，原樣傳送。"""

    def __init__(self, inner) -> None:
        self.inner, self.gzip = inner, GZipMiddleware(inner, minimum_size=1000, compresslevel=5)

    async def __call__(self, scope, receive, send) -> None:
        path = scope.get("path", "")
        text = path.endswith((".js", ".css", ".svg", ".webmanifest")) or (path.startswith("/api/") and "thumb" not in path and "png" not in path)
        await (self.gzip if scope["type"] == "http" and text else self.inner)(scope, receive, send)


app.add_middleware(TextGzip)


@app.middleware("http")
async def guard(request: Request, call_next):
    host = request.headers.get("host", "")
    if not _host_ok(host):
        return JSONResponse({"detail": "forbidden host"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc.lower() != host.lower():
            return JSONResponse({"detail": "cross-origin request blocked"}, status_code=403)
    path = request.url.path
    lib = _request_lib(request)
    if lib is None:
        return JSONResponse({"detail": "這位使用者已經被移除", "code": "no_library"}, status_code=410)
    with use_lib(lib):
        resp = await call_next(request)
    if path.startswith("/static/") or path in ("/", "/sw.js", "/manifest.webmanifest"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@contextmanager
def refuse():
    """功能模組用 ValueError 表示「填的內容不對」、RuntimeError 表示「現在不能做」→ 把訊息顯示給使用者。"""
    try:
        yield
    except publish.PublicRepo as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e


# ---------------------------------------------------------------- 篩選條件 → SQL
def _like(text: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", text)


def build_where(p) -> tuple[str, list]:
    w: list[str] = []
    a: list = []

    def add(sql: str, *args) -> None:
        w.append(sql)
        a.extend(args)

    def ints(key: str) -> list[int]:
        return [int(x) for x in (p.get(key) or "").split(",") if x.strip().lstrip("-").isdigit()]

    add(twins.SHOWN)                        # 同一張有好幾份時只顯示一份
    if p.get("kind") in ("image", "video"):
        add("m.kind=?", int(p["kind"] == "video"))
    for key, col in (("y", "m.year"), ("mo", "m.month"), ("d", "m.day")):
        if (p.get(key) or "").isdigit():
            add(f"{col}=?", int(p[key]))
    if p.get("from"):
        add("m.taken_at >= ?", p["from"][:10] + " 00:00:00")
    if p.get("to"):
        add("m.taken_at <= ?", p["to"][:10] + " 23:59:59")
    if p.get("on"):                         # 歷史上的今天：這一天以前各年份的同月同日
        try:
            day = date.fromisoformat(p["on"])
        except ValueError as e:
            raise HTTPException(400, "日期格式不對") from e
        same = [day.day] + ([29] if (day.month, day.day) == (2, 28) and not calendar.isleap(day.year) else [])      # 平年的 2/28 一起顯示 2/29
        add(f"m.month=? AND m.day IN ({db.marks(same)}) AND m.year < ?", day.month, *same, day.year)
        add(f"{dates.DAY_SURE} AND COALESCE(m.category, '') NOT IN ({db.marks(categories.NOT_MEMORY)})", *categories.NOT_MEMORY)
    persons = ints("persons")
    for who in [persons] if persons and p.get("pmode") == "any" else [[x] for x in persons]:      # 任一人，或每個人都要有
        add(f"m.id IN (SELECT media_id FROM faces WHERE person_id IN ({db.marks(who)}))", *who)
    if p.get("cat"):
        add("m.category=?", p["cat"])
    if p.get("faces") == "none":
        add("m.kind=0 AND NOT EXISTS(SELECT 1 FROM faces f WHERE f.media_id=m.id)")
    if places := ints("place"):
        add(f"m.place_id IN ({db.marks(places)})", *places)
    if p.get("cc"):
        area = [p["cc"]] + ([p["region"]] if p.get("region") else [])
        add(f"m.place_id IN (SELECT id FROM places WHERE cc=?{' AND region=?' if len(area) > 1 else ''})", *area)
    if p.get("bbox"):
        try:
            west, south, east, north = (float(x) for x in p["bbox"].split(","))
            add("m.lat BETWEEN ? AND ?", south, north)
            if west > east:                 # 跨過國際換日線
                add("(m.lon >= ? OR m.lon <= ?)", west, east)
            elif east - west < 360:
                add("m.lon BETWEEN ? AND ?", west, east)
        except ValueError:
            pass
    if p.get("gps") in ("0", "1"):
        add(f"m.lat IS {'NOT ' if p['gps'] == '1' else ''}NULL")
    if p.get("src") == "mtime":
        add("m.taken_src='mtime'")
    elif p.get("src") == "auto":
        add(f"m.taken_src IN {dates.AUTO}")
    if p.get("batch"):                      # 同一分鐘整批存檔、沒有拍攝時間的
        add(f"m.taken_at BETWEEN ? AND ? AND m.taken_src IN {dates.GUESSED}", p["batch"][:16], p["batch"][:16] + ":99")
    if folder := (p.get("folder") or "").strip("/"):              # 別的地方也存了一份的，以任一份的位置為準
        cond = "path NOT LIKE '%/%'" if folder == "." else "path LIKE ? ESCAPE '\\'"
        args = [] if folder == "." else [_like(folder) + "/%"] * 2
        add(f"(m.{cond} OR m.id IN (SELECT twin_of FROM media WHERE {cond}))", *args)
    if q := (p.get("q") or "").strip():
        like = f"%{_like(q)}%"
        add("(m.path LIKE ? ESCAPE '\\' OR m.id IN (SELECT twin_of FROM media WHERE path LIKE ? ESCAPE '\\'))", like, like)
    if text := (p.get("text") or "").strip():                    # 圖片裡的文字
        sql, args = ocr.where(text[:200])
        add(f"m.id IN ({sql})", *args)
    if look := (p.get("look") or "").strip():                    # 照片內容；一定要放最後，media_list 用最後一個參數排順序
        sql = " WHERE " + " AND ".join(w)
        en = search.english(look[:200])[0]
        ids = search.engine.rank(en, db.col(f"SELECT m.id FROM media m{sql}", a), (sql, *a)) if en and search.engine.available else []
        add("m.id IN (SELECT value FROM json_each(?))", json.dumps(ids))
    return " WHERE " + " AND ".join(w), a


def _media_path(mid: int) -> tuple[dict, str]:
    r = db.q1("SELECT * FROM media WHERE id=?", (mid,))
    root = scanner.root()
    if r is None or root is None:
        raise HTTPException(404, "找不到這個項目")
    full = os.path.join(str(root), r["path"])
    if not os.path.exists(full):
        raise HTTPException(404, "檔案不存在（可能已被移動或刪除）")
    return dict(r), full


# ---------------------------------------------------------------- 頁面與靜態檔
def _page(url: str, file: str, mime: str) -> None:
    app.add_api_route(url, lambda: FileResponse(WEB / file, media_type=mime), methods=["GET"])


_page("/", "index.html", "text/html")
_page("/manifest.webmanifest", "manifest.webmanifest", "application/manifest+json")
_page("/sw.js", "sw.js", "text/javascript")
_page("/favicon.ico", "icons/favicon.ico", "image/x-icon")
_page("/apple-touch-icon.png", "icons/apple-touch-icon.png", "image/png")
_page("/apple-touch-icon-precomposed.png", "icons/apple-touch-icon.png", "image/png")
app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


# ---------------------------------------------------------------- 狀態與設定
@app.get("/api/status")
def status():
    c = db.q1(f"SELECT COALESCE(SUM({twins.SHOWN}),0) total, COALESCE(SUM(kind=0 AND {twins.SHOWN}),0) images, "
              f"COALESCE(SUM(kind=1 AND {twins.SHOWN}),0) videos, COUNT(twin_of) copies, "
              f"COALESCE(SUM(lat IS NOT NULL AND {twins.SHOWN}),0) gps, COALESCE(SUM(size),0) bytes, "
              "COALESCE(SUM(taken_src='mtime'),0) undated FROM media m")
    pd = cfg.photo_dir
    return {
        "version": __version__,
        "library": current_lib(),
        "libraries": [{"id": x["id"], "name": x["name"], "photo_dir": x["photo_dir"]} for x in cfg.libraries()],
        "photo_dir": str(pd) if pd else "",
        "dir_ok": bool(pd and pd.is_dir()),
        "counts": {**dict(c), "faces": db.count("faces"), "persons": db.count("persons WHERE hidden=0"),
                   "named": db.count("persons WHERE name != ''")},
        "scan": scanner.state,
        "organize_running": organize.st()["running"],
        "features": {"faces": faces.engine.available, "faces_error": faces.engine.error,
                     "geo": geocoder.ready, "ffmpeg": bool(FFMPEG)},
        "settings": {"faces_enabled": bool(cfg.get("faces_enabled")),
                     "rescan_minutes": cfg.get("rescan_minutes"),
                     "geo_auto_download": bool(cfg.get("geo_auto_download")),
                     "memories": bool(cfg.get("memories"))},
        "geo_packs": geocoder.installed(),
    }


class SettingsIn(BaseModel):
    photo_dir: str | None = None
    faces_enabled: bool | None = None
    rescan_minutes: int | None = None
    geo_auto_download: bool | None = None
    memories: bool | None = None
    lang: str | None = None                            # 系統匣選單的語言；網頁的記在各自的裝置上


def _clean_folder(path: str, own: str = "不能選擇本程式自己的資料夾") -> str:
    p = path.strip().strip('"')
    if not p:
        return ""
    if not os.path.isdir(p):
        raise HTTPException(400, "找不到這個資料夾，請確認路徑")
    if libs.inside(p, WEB.parent):
        raise HTTPException(400, own)
    return os.path.abspath(p)


def _photo_folder(path: str, lib: int | None) -> str:
    p = _clean_folder(path)
    if p:
        with refuse():
            libs.check_folder(p, lib)
    return p


@app.post("/api/settings")
def set_settings(s: SettingsIn):
    kw = s.model_dump(exclude_none=True)
    if not kw:
        return {"ok": True}
    if "photo_dir" in kw:
        if organize.st()["running"]:
            raise HTTPException(409, "正在整理資料夾，請稍後再更換")
        cfg.set_library(current_lib(), photo_dir=_photo_folder(kw.pop("photo_dir"), current_lib()))
    if "rescan_minutes" in kw:
        kw["rescan_minutes"] = max(1, min(1440, kw["rescan_minutes"]))
    if kw.get("lang") not in (None, "zh", "en"):
        kw.pop("lang")
    cfg.set(**kw)
    if set(kw) != {"lang"}:
        scanners.request_all()
    return {"ok": True}


# ---------------------------------------------------------------- 使用者（照片庫）
class LibraryIn(BaseModel):
    name: str = ""
    photo_dir: str = ""


def _clean_name(name: str, lib: int | None) -> str:
    n = name.strip()[:30]
    if not n:
        raise HTTPException(400, "請輸入名稱")
    if any(x["name"].lower() == n.lower() and x["id"] != lib for x in cfg.libraries()):
        raise HTTPException(400, "已經有同名的使用者")
    return n


@app.post("/api/libraries")
def library_add(body: LibraryIn):
    name = _clean_name(body.name, None)
    p = _photo_folder(body.photo_dir, None)
    if not p:
        raise HTTPException(400, "請選擇照片資料夾")
    return {"ok": True, "id": libs.add(name, p)["id"]}


def _library(lib_id: int) -> None:
    if cfg.library(lib_id) is None:
        raise HTTPException(404, "找不到這位使用者")


@app.post("/api/libraries/{lib_id}/rename")
def library_rename(lib_id: int, body: LibraryIn):
    _library(lib_id)
    cfg.set_library(lib_id, name=_clean_name(body.name, lib_id))
    return {"ok": True}


@app.post("/api/libraries/{lib_id}/remove")
def library_remove(lib_id: int):
    _library(lib_id)
    if len(cfg.libraries()) < 2:
        raise HTTPException(400, "至少要保留一位使用者")
    if _working(lib_id):
        raise HTTPException(409, "這位使用者正在整理或同步，請稍後再移除")
    libs.remove(lib_id)
    return {"ok": True}


@app.post("/api/scan")
def scan_now():
    scanner.request()
    return {"ok": True}


@app.get("/api/fs")
def fs_list(path: str = ""):
    """資料夾選擇器：列出磁碟機或某資料夾底下的子資料夾。"""
    if not path:
        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        home = os.path.expanduser("~")
        return {"path": "", "parent": None, "dirs": [{"name": d, "path": d} for d in drives],
                "quick": [{"name": n, "path": p} for n in ("Pictures", "Videos", "Desktop", "Downloads")
                          if os.path.isdir(p := os.path.join(home, n))]}
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise HTTPException(400, "找不到這個資料夾")
    dirs = []
    try:
        with os.scandir(path) as it:
            for e in it:
                with suppress(OSError):
                    if e.is_dir() and not e.name.startswith(("$", ".")) and e.name != "System Volume Information":
                        dirs.append({"name": e.name, "path": e.path})
    except OSError as e:
        raise HTTPException(400, f"無法讀取：{e.strerror}") from e
    dirs.sort(key=lambda d: d["name"].lower())
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else "", "dirs": dirs[:2000]}


# ---------------------------------------------------------------- 修正日期
@app.get("/api/dates")
def date_check():
    return {"suggest": dates.suggestions(), "batches": dates.batches(),
            "guessed": db.count(f"media WHERE taken_src IN {dates.GUESSED}"),
            "auto": db.count(f"media WHERE taken_src IN {dates.AUTO}"),
            "rough": db.count("media WHERE taken_src IN ('about','era')")}


class DatesIn(BaseModel):
    ids: list[int]
    when: str | None = None


@app.post("/api/dates/{action}")
def date_fix(action: str, body: DatesIn):
    if organize.any_running():
        raise HTTPException(409, "正在整理資料夾，請完成後再修改日期")
    try:
        if action == "apply":
            n = dates.apply_suggestions(body.ids)
            twins.share_date(body.ids)
        elif action == "set":
            n = dates.set_date(body.ids, body.when or "")
            twins.share_date(body.ids)
        elif action == "reset":
            n = dates.reset(twins.family(body.ids))
        else:
            raise HTTPException(404, "沒有這個動作")
    except ValueError as e:
        raise HTTPException(400, str(e) if "日期" in str(e) else "日期格式不正確") from e
    twins.refresh()
    return {"ok": True, "count": n}


@app.get("/api/icloud")
def icloud_status():
    return icloud.job().view()


class ICloudIn(BaseModel):
    path: str = ""
    ids: list[int] = []


@app.post("/api/icloud/{action}")
def icloud_do(action: str, body: ICloudIn):
    j = icloud.job()
    if action == "cancel":
        j.stop = True
        return {"ok": True}
    if organize.any_running():
        raise HTTPException(409, "正在整理資料夾，請完成後再試")
    with refuse():
        if action == "scan":
            j.start(body.path)
            return {"ok": True}
        if action == "apply":
            return {"ok": True, "count": j.apply(body.ids)}
    raise HTTPException(404, "沒有這個動作")


# ---------------------------------------------------------------- 時間軸與清單
class ScreenIn(BaseModel):
    when: str
    screen: list[int]
    inner: list[int]
    safe: list[int]
    bar: int
    doc: int


@app.post("/api/screen")
def screen_report(b: ScreenIn):
    """手機 App 回報自己的畫面尺寸（只寫在這台電腦的紀錄檔，用來檢查版面有沒有被切到）。"""
    log.info("手機畫面 %s：螢幕 %s，可用 %s，安全區 %s，底部列到 %d，頁面高 %d", b.when[:10], b.screen[:2], b.inner[:2], b.safe[:2], b.bar, b.doc)
    return {"ok": True}


@app.get("/api/days")
def days(request: Request):
    where, args = build_where(request.query_params)
    rows = db.q(f"SELECT substr(m.taken_at,1,10) d, COUNT(*) n FROM media m{where} GROUP BY d ORDER BY d DESC", args)
    return {"days": [[r["d"], r["n"]] for r in rows], "total": sum(r["n"] for r in rows)}


@app.get("/api/memories")
def memories(on: str):
    """歷史上的今天：每個年份的張數與一張代表照（優先挑有命名人物的照片）。"""
    where, args = build_where({"on": on})
    years: dict[int, dict] = {}
    for r in db.q("SELECT m.id, m.year y, (SELECT COUNT(*) FROM faces f JOIN persons p ON p.id=f.person_id WHERE f.media_id=m.id AND p.name != '') n "
                  f"FROM media m{where} ORDER BY y DESC, m.kind, n DESC, m.id", args):
        years.setdefault(r["y"], {"year": r["y"], "count": 0, "cover": r["id"]})["count"] += 1
    return {"years": list(years.values())}


@app.get("/api/media")
def media_list(request: Request, offset: int = 0, limit: int = 240):
    where, args = build_where(request.query_params)
    limit, offset = max(1, min(1000, limit)), max(0, offset)
    sql = f"SELECT m.id, m.kind, m.taken_at, m.width, m.height, m.duration, m.name, m.size FROM media m{where} "
    if request.query_params.get("look"):                         # 從最像的排起
        at = {i: n for n, i in enumerate(json.loads(args[-1]))}
        rows = sorted(db.q(sql, args), key=lambda r: at[r["id"]])[offset:offset + limit]
    else:
        rows = db.q(sql + "ORDER BY m.taken_at DESC, m.id DESC LIMIT ? OFFSET ?", args + [limit, offset])
    return {"offset": offset, "items": [list(r) for r in rows]}


@app.get("/api/search")
def search_info(request: Request, q: str = ""):
    """搜尋「圖片裡的文字」和「照片內容」各有幾個。"""
    p = {k: v for k, v in request.query_params.items() if k not in ("q", "text", "look")}
    out = {"read": ocr.progress(), "look_available": search.engine.available, "text": 0, "look": 0, "english": "", "lost": []}
    if q.strip():
        for k in ("text", "look"):
            where, args = build_where({**p, k: q})
            out[k] = db.val(f"SELECT COUNT(*) FROM media m{where}", args)
        out["english"], out["lost"] = search.english(q[:200])
        out["visual"] = search.visual(q[:200])
    return out


@app.get("/api/folders")
def folder_list(request: Request):
    """照片資料夾裡的每個子資料夾與張數（含下層）；「.」是放在最外層的檔案。"""
    where, args = build_where(request.query_params)
    shown = set(db.col(f"SELECT m.id FROM media m{where}", args))
    found: dict[str, set[int]] = {}
    for r in db.q("SELECT path, COALESCE(twin_of, id) i FROM media"):
        if r["i"] in shown:
            parts = r["path"].split("/")[:-1]
            for n in range(1, len(parts) + 1):
                found.setdefault("/".join(parts[:n]), set()).add(r["i"])
            if not parts:
                found.setdefault(".", set()).add(r["i"])
    return {"folders": [[k, len(v)] for k, v in sorted(found.items())]}


@app.get("/api/media/ids")
def media_ids(request: Request):
    """符合篩選條件的全部編號與大小（全選用）。"""
    where, args = build_where(request.query_params)
    return {"ids": [list(r) for r in db.q(f"SELECT m.id, m.size FROM media m{where}", args)]}


@app.get("/api/media/{mid}")
def media_detail(mid: int):
    r = db.q1("SELECT * FROM media WHERE id=?", (mid,))
    if r is None:
        raise HTTPException(404, "找不到這個項目")
    d = dict(r)
    d.pop("dhash")
    place = db.q1("SELECT cc, country, region, city FROM places WHERE id=?", (d["place_id"],))
    d["place"] = dict(place) if place else None
    d["text"] = db.val("SELECT text FROM media_text WHERE media_id IN (?, ?)", (mid, d["twin_of"] or mid)) or ""
    d["category_name"] = categories.NAMES.get(d.get("category") or "", "")
    d["faces"] = [dict(f) for f in db.q(
        "SELECT f.id, f.x, f.y, f.w, f.h, f.person_id, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
        "WHERE f.media_id=? ORDER BY f.x", (mid,))]
    d["copies"] = [dict(r) for r in db.q(
        "SELECT id, path, size FROM media WHERE id != ? AND (twin_of = ? OR id = ? OR twin_of = ?) ORDER BY id",
        (mid, mid, d["twin_of"], d["twin_of"]))]
    if d["kind"] == 1:
        d["play"] = "direct" if d["ext"] in WEB_VIDEO_EXT and (d.get("vcodec") or "") in DIRECT_CODECS else "transcode"
    else:
        d["web"] = d["ext"] in WEB_IMAGE_EXT
    return d


def _made(key: int, path, make, mime: str, missing: str) -> FileResponse:
    """縮圖之類的衍生檔：還沒有就先做出來（同一個不要重複做），瀏覽器可以保留 30 天。"""
    if not path.exists():
        with _thumb_locks[key % len(_thumb_locks)]:
            if not path.exists():
                make()
    if not path.exists():
        raise HTTPException(404, missing)
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=2592000"})


@app.get("/thumb/{mid}")
def thumb(mid: int):
    return _made(mid, imaging.thumb_path(mid), lambda: ensure_thumb(mid), "image/webp", "無法產生縮圖")


@app.get("/poster/{mid}")
def poster(mid: int):
    def make() -> None:
        r, full = _media_path(mid)
        imaging.make_poster(full, mid, r["duration"])

    return _made(mid, imaging.poster_path(mid), make, "image/jpeg", "無法產生影片封面")


@app.get("/img/{mid}")
def image_view(mid: int, w: int = 2048):
    """顯示用圖片：轉正、縮到指定大小的 JPEG（HEIC / RAW / TIFF 也能在瀏覽器顯示，遠端也省流量）。"""
    r, full = _media_path(mid)
    if r["kind"] != 0:
        raise HTTPException(400, "不是圖片")
    w = max(320, min(6000, w))
    if r["ext"] == ".gif":
        return FileResponse(full, media_type="image/gif")
    try:
        with _preview_sem:
            data = imaging.render_preview(full, w)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"無法讀取圖片：{e}") from e
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/orig/{mid}")
def original(mid: int, dl: int = 0):
    r, full = _media_path(mid)
    if dl:
        return FileResponse(full, media_type="application/octet-stream", filename=r["name"])
    return FileResponse(full, media_type=MIME.get(r["ext"], "application/octet-stream"))


@app.get("/video/{mid}")
def video(mid: int, t: int = 0):
    r, full = _media_path(mid)
    if r["kind"] != 1:
        raise HTTPException(400, "不是影片")
    if t:
        out = imaging.transcoder.out_path(mid)
        if not out.exists():
            raise HTTPException(404, "尚未轉檔")
        return FileResponse(out, media_type="video/mp4")
    return FileResponse(full, media_type=MIME.get(r["ext"], "application/octet-stream"))


@app.post("/api/video/{mid}/prepare")
def video_prepare(mid: int):
    r, full = _media_path(mid)
    return imaging.transcoder.start(mid, full, r["duration"])


@app.get("/api/video/{mid}/status")
def video_status(mid: int):
    return imaging.transcoder.status(mid)


# ---------------------------------------------------------------- 人物
def _person_rows(where: str = "", args=()) -> list[dict]:
    best = {r["person_id"]: r["id"] for r in db.q(
        # 封面：清楚、夠大、而且不在照片邊緣（邊緣的小圖會有補邊條紋）
        "SELECT person_id, id, MAX(score * MIN(size_px, 200) * MIN(COALESCE(quality, 20), 25) * "
        "CASE WHEN x < 0.56*w OR x + 1.56*w > 1 OR y < 0.41*h OR y + 1.29*h > 1 THEN 0.3 ELSE 1 END) "
        "FROM faces WHERE person_id IS NOT NULL GROUP BY person_id")}
    rows = db.q("SELECT p.id, p.name, p.hidden, p.nonhuman, p.cover_face, "
                f"(SELECT COUNT(DISTINCT f.media_id) FROM faces f WHERE f.person_id=p.id AND {twins.SHOWN_FACE}) cnt, "
                f"(SELECT COUNT(*) FROM faces f WHERE f.person_id=p.id AND {twins.SHOWN_FACE}) nfaces "
                f"FROM persons p {where}", args)
    valid_cover = {r["id"]: r["person_id"] for r in db.q(
        "SELECT id, person_id FROM faces WHERE id IN (SELECT cover_face FROM persons WHERE cover_face IS NOT NULL)")}
    out = []
    for r in rows:
        cover = r["cover_face"] if valid_cover.get(r["cover_face"]) == r["id"] else best.get(r["id"])
        out.append({"id": r["id"], "name": r["name"] or "", "hidden": r["hidden"], "nonhuman": r["nonhuman"], "count": r["cnt"],
                    "faces": r["nfaces"], "cover": cover})
    return out


def _person(pid: int) -> dict:
    rows = _person_rows("WHERE p.id=?", (pid,))
    if not rows:
        raise HTTPException(404, "找不到這個人物")
    return rows[0]


_FREE = f"person_id IS NULL AND guess IS NULL AND locked=0 AND {twins.SHOWN_FACE}"
LOOSE = {"loose": f"{_FREE} AND {facecheck.CLEAR_SQL} AND COALESCE(fake, 0) < {facecheck.FAKE_FACE}",
         "weak": f"{_FREE} AND NOT ({facecheck.CLEAR_SQL})",
         "fake": f"{_FREE} AND {facecheck.CLEAR_SQL} AND COALESCE(fake, 0) >= {facecheck.FAKE_FACE}"}


@app.get("/api/persons")
def persons():
    rows = [p for p in _person_rows() if p["count"] or p["name"]]
    rows.sort(key=lambda p: (0 if p["name"] else 1, -p["count"]))
    ask = {p: n for p, n in db.q("SELECT COALESCE(guess, hint) p, COUNT(*) FROM faces WHERE (guess IS NOT NULL OR "
                                 f"(hint IS NOT NULL AND person_id IS NULL)) AND {twins.SHOWN_FACE} GROUP BY p")}
    for p in rows:
        p["unsure"] = ask.get(p["id"], 0)
    return {"persons": rows, "loose": db.count(f"faces WHERE {LOOSE['loose']}"), "total_faces": db.count("faces")}


@app.get("/api/persons/{pid}")
def person_detail(pid: int, suggest: int = 1):
    out = _person(pid)
    if suggest:
        sug = faces.suggestions(pid)
        others = {p["id"]: p for p in _person_rows()} if any(s["type"] == "person" for s in sug) else {}
        for s in sug:
            p = others.get(s["id"], s) if s["type"] == "person" else {"cover": s["id"], "count": s["count"]}
            s.update(cover=p.get("cover"), count=p["count"])
        out["suggestions"] = [s for s in sug if s["cover"]]
    near = learn.linked(pid)
    out["evidence"] = learn.evidence(pid)
    out["linked"] = [{"id": r["id"], "name": r["name"] or "未命名"} for r in db.q(
        f"SELECT id, name FROM persons WHERE id IN ({db.marks(near)})", near)]
    out["unsure"] = db.count(f"faces WHERE {follow.unsure_where([pid, *near])} AND {twins.SHOWN_FACE}")
    u = learn.undo_info()
    out["can_undo_split"] = bool(u and pid in (u["person"], u["other"]))
    return out


class MergeIn(BaseModel):
    sources: list[int]
    target: int


@app.post("/api/persons/merge")
def person_merge(body: MergeIn):
    def run() -> None:
        faces.merge_persons(body.sources, body.target)
        faces.cluster_pass()

    src = db.col(f"SELECT id FROM faces WHERE person_id IN ({db.marks(body.sources)})", body.sources)
    _, more = follow.act(run, src, body.target)
    return {"ok": True, **more}


class RejectIn(BaseModel):
    person: int
    other: int | None = None
    face: int | None = None


@app.post("/api/persons/reject")
def person_reject(body: RejectIn):
    if body.other:
        faces.reject_pair(body.person, body.other)
    if body.face:
        return {"ok": True, **follow.act(lambda: faces.unassign_faces([body.face], [body.person]), [body.face], off={body.person})[1]}
    return {"ok": True}


class PersonIn(BaseModel):
    name: str | None = None
    hidden: bool | None = None
    cover: int | None = None
    nonhuman: bool | None = None


@app.post("/api/persons/{pid}")
def person_update(pid: int, body: PersonIn):
    if not db.count("persons WHERE id=?", (pid,)):
        raise HTTPException(404, "找不到這個人物")
    final = pid
    if body.name is not None:
        final = faces.rename_person(pid, body.name)
        if body.name.strip():
            faces.cluster_pass()
    if body.hidden is not None:
        db.execute("UPDATE persons SET hidden=? WHERE id=?", (int(body.hidden), final))
    if body.nonhuman is not None:
        facecheck.set_nonhuman(final, body.nonhuman)
    if body.cover is not None:
        db.execute("UPDATE persons SET cover_face=? WHERE id=?", (body.cover, final))
    return {"ok": True, "id": final}


FACE_COLS = "f.id, f.media_id, f.x, f.y, f.w, f.h, m.width mw, m.height mh, m.kind"


@app.get("/api/persons/{pid}/unsure")
def person_unsure(pid: int, limit: int = 300):
    """待確認的臉：程式在這個人和容易搞混的人之間沒有把握。"""
    who = [pid, *learn.linked(pid)]
    rows = db.q(f"SELECT {FACE_COLS}, COALESCE(f.guess, f.hint) guess FROM faces f JOIN media m ON m.id=f.media_id "
                f"WHERE {follow.unsure_where(who)} AND {twins.SHOWN} ORDER BY COALESCE(f.guess, f.hint) != ?, f.hint_sim DESC, f.size_px DESC LIMIT ?", (pid, limit))
    return {"faces": [dict(r) for r in rows]}


@app.post("/api/persons/{pid}/split")
def person_split(pid: int):
    with refuse():
        return learn.split(pid)


class SplitIn(BaseModel):
    token: int
    keep: str
    name: str


@app.post("/api/persons/{pid}/split/apply")
def person_split_apply(pid: int, body: SplitIn):
    name = body.name.strip()
    if not name or body.keep not in ("a", "b"):
        raise HTTPException(400, "請輸入另一個人的名字")
    with refuse():
        return {"ok": True, **faces.split_person(pid, body.token, body.keep, name)}


@app.post("/api/persons/split/undo")
def person_split_undo():
    with refuse():
        return {"ok": True, "faces": faces.undo_split()}


@app.get("/api/persons/{pid}/faces")
def person_faces(pid: int, offset: int = 0, limit: int = 300):
    rows = db.q(f"SELECT {FACE_COLS}, f.manual FROM faces f JOIN media m ON m.id=f.media_id "
                f"WHERE f.person_id=? AND {twins.SHOWN} ORDER BY m.taken_at DESC LIMIT ? OFFSET ?", (pid, limit, offset))
    return {"faces": [dict(r) for r in rows]}


@app.get("/api/faces/loose")
def loose_faces(offset: int = 0, limit: int = 300, kind: str = "loose"):
    where = LOOSE.get(kind, LOOSE["loose"])
    rows = db.q(f"SELECT id, media_id FROM faces WHERE {where} "
                "ORDER BY (score * MIN(size_px, 200)) DESC LIMIT ? OFFSET ?", (limit, offset))
    return {"faces": [dict(r) for r in rows],
            "total": db.count(f"faces WHERE {where}"), "counts": {k: db.count(f"faces WHERE {w}") for k, w in LOOSE.items()}}


@app.get("/api/faces/{fid}")
def face_detail(fid: int):
    """這張臉所在的照片影片（格式同 /api/media 的項目）。"""
    r = db.q1("SELECT m.id, m.kind, m.taken_at, m.width, m.height, m.duration, f.x, f.y, f.w, f.h FROM faces f "
              "JOIN media m ON m.id=f.media_id WHERE f.id=?", (fid,))
    if r is None:
        raise HTTPException(404, "這張臉的照片已經不在了")
    return {"id": fid, "item": r[:6], "box": r[6:]}


class NameFaceIn(BaseModel):
    face_id: int
    name: str


@app.post("/api/faces/name")
def face_name(body: NameFaceIn):
    with refuse():
        res, more = follow.act(lambda: faces.name_face(body.face_id, body.name), [body.face_id])
    return {"ok": True, "person": _person(res["person_id"]), "stats": res["stats"], **more}


class FacesIn(BaseModel):
    face_ids: list[int]
    person_id: int | None = None
    name: str | None = None
    not_persons: list[int] | None = None


@app.post("/api/faces/assign")
def faces_assign(body: FacesIn):
    name = (body.name or "").strip()
    if body.person_id is None and not name:
        raise HTTPException(400, "請輸入名字")

    def run() -> dict:
        pid = body.person_id or faces.find_person_by_name(name) or faces.create_person(name)
        if body.not_persons:                              # 「不是這個人，是另一個人」：兩件事都記下來
            learn.record_reject(body.face_ids, [p for p in body.not_persons if p != pid])
        return {"person_id": pid, "learned": faces.assign_faces(body.face_ids, pid)}

    res, more = follow.act(run, body.face_ids)
    return {"ok": True, **res, **more}


@app.post("/api/faces/unassign")
def faces_unassign(body: FacesIn):
    off = {*(body.not_persons or ()), *db.col(
        f"SELECT person_id FROM faces WHERE person_id IS NOT NULL AND id IN ({db.marks(body.face_ids)})", body.face_ids)}
    res, more = follow.act(lambda: faces.unassign_faces(body.face_ids, body.not_persons), body.face_ids, off=off)
    return {"ok": True, "learned": res, **more}


@app.post("/api/faces/undo/{token}")
def faces_undo(token: int):
    """復原最近一次確認 / 排除 / 合併。"""
    with refuse():
        return {"ok": True, "faces": follow.undo(token)}


@app.get("/face/{fid}")
def face_crop(fid: int):
    return _made(fid, faces.crop_path(fid), lambda: faces.ensure_crop(fid), "image/jpeg", "找不到臉部圖片")


# ---------------------------------------------------------------- 分類
@app.get("/api/categories")
def category_list():
    return categories.summary()


class CategorySetIn(BaseModel):
    ids: list[int]
    category: str | None = None


@app.post("/api/categories/set")
def category_set(body: CategorySetIn):
    with refuse():
        return {"ok": True, "count": categories.set_category(twins.family(body.ids[:100_000]), body.category)}


# ---------------------------------------------------------------- 地點
@app.get("/api/places/en")
def places_en():
    """這個照片庫用到的地名的英文：{中文: 英文}"""
    return geocoder.english([tuple(r) for r in db.q("SELECT DISTINCT cc, country, region, city FROM places")])


@app.get("/api/places")
def places(request: Request):
    where, args = build_where(request.query_params)
    join = " AND " if where else " WHERE "
    rows = db.q(
        "SELECT p.id, p.cc, p.country, p.region, p.city, COUNT(*) n, AVG(m.lat) lat, AVG(m.lon) lon, "
        "MIN(m.lat) s, MAX(m.lat) nn, MIN(m.lon) w, MAX(m.lon) e, MAX(m.taken_at) latest, m.id cover "
        f"FROM media m JOIN places p ON p.id=m.place_id{where}{join}m.lat IS NOT NULL "
        "GROUP BY p.id ORDER BY n DESC", args)
    tot = db.q1(f"SELECT COALESCE(SUM(m.lat IS NOT NULL),0) g, COUNT(*) t FROM media m{where}", args)
    return {"places": [{**{k: r[k] for k in ("id", "cc", "country", "region", "city", "lat", "lon", "cover")}, "count": r["n"],
                        "bounds": [r["w"], r["s"], r["e"], r["nn"]]} for r in rows],
            "with_gps": tot["g"], "total": tot["t"]}


@app.get("/api/map")
def map_clusters(request: Request, zoom: float = 5):
    """依目前地圖範圍與縮放層級，把照片聚合成格子（每格回傳數量、中心點與代表照片）。"""
    where, args = build_where(request.query_params)
    join = " AND " if where else " WHERE "
    z = max(0.0, min(22.0, zoom))
    cell = 360.0 / (2 ** z) * (76.0 / 256.0)
    rows = db.q(
        "SELECT AVG(m.lat) lat, AVG(m.lon) lon, COUNT(*) n, MAX(m.taken_at) latest, m.id cover, "
        "MIN(m.lat) s, MAX(m.lat) nn, MIN(m.lon) w, MAX(m.lon) e "
        f"FROM media m{where}{join}m.lat IS NOT NULL "
        "GROUP BY CAST((m.lat + 90.0) / ? AS INTEGER), CAST((m.lon + 180.0) / ? AS INTEGER) "
        "ORDER BY n DESC LIMIT 600", args + [cell * 0.8, cell])
    return {"clusters": [[r["lat"], r["lon"], r["n"], r["cover"], r["w"], r["s"], r["e"], r["nn"]] for r in rows]}


# ---------------------------------------------------------------- 整理 / 重複 / 大檔案 / 刪除
class OrganizeIn(BaseModel):
    include_estimated: bool = True


def _can_organize() -> None:
    if scanner.root() is None:
        raise HTTPException(400, "尚未設定照片資料夾")
    if scanner.state["phase"] in ("index", "meta"):
        raise HTTPException(409, "正在讀取拍攝資訊，請等掃描完成後再整理")


@app.post("/api/organize/preview")
def organize_preview(body: OrganizeIn):
    _can_organize()
    return organize.preview(body.include_estimated)


@app.post("/api/organize/apply")
def organize_apply(body: OrganizeIn):
    _can_organize()
    if not organize.start("apply", body.include_estimated):
        raise HTTPException(409, "整理或備份正在進行中，請稍後再試")
    return {"ok": True}


@app.post("/api/organize/undo")
def organize_undo():
    if not organize.start("undo"):
        raise HTTPException(409, "目前無法復原（沒有紀錄或正在整理中）")
    return {"ok": True}


@app.get("/api/organize/status")
def organize_status():
    return {**organize.st(), "last_batch": organize.last_batch()}


@app.get("/api/dupes")
def dupes_list(mode: str = "same"):
    groups = dupes.similar_groups() if mode == "similar" else dupes.same_groups()
    return {"groups": groups[:500] if mode == "similar" else groups, "total_groups": len(groups), "waste": sum(g["waste"] for g in groups),
            "hashing": db.count("media WHERE sha IS NULL AND size IN (SELECT size FROM media GROUP BY size HAVING COUNT(*) > 1)"),
            "unprocessed": db.count("media WHERE (processed & 1)=0")}


@app.get("/api/large")
def large_list(kind: str = "", offset: int = 0, limit: int = 100):
    return dupes.largest({"image": 0, "video": 1}.get(kind), max(0, offset), max(1, min(500, limit)))


class DeleteIn(BaseModel):
    ids: list[int]
    copies: bool = False                                # 同一張的其他份也一起刪除


@app.post("/api/copies")
def copies_of(body: DeleteIn):
    """這些項目另外還有幾份、多大（刪除前要告訴使用者）。"""
    more = sorted(set(twins.family(body.ids[:100_000])) - set(body.ids))
    return {"count": len(more), "size": sum(db.val(f"SELECT COALESCE(SUM(size),0) FROM media WHERE id IN ({db.marks(p)})", p)
                                            for p in (more[i:i + 500] for i in range(0, len(more), 500)))}


@app.post("/api/delete")
def delete_media(body: DeleteIn):
    """把選取的項目移到 Windows 資源回收筒（可以從回收筒還原）。"""
    from send2trash import send2trash

    root = scanner.root()
    if root is None:
        raise HTTPException(400, "尚未設定照片資料夾")
    deleted, failed, freed = [], [], 0
    for mid in (twins.family(body.ids[:5000]) if body.copies else body.ids[:5000]):
        r = db.q1("SELECT path, size FROM media WHERE id=?", (mid,))
        if r is None:
            continue
        full = os.path.normpath(os.path.join(str(root), r["path"]))
        try:
            if os.path.exists(full):
                send2trash(full)
            scanner.forget(mid)
            deleted.append(mid)
            freed += r["size"]
        except Exception as e:  # noqa: BLE001
            log.warning("刪除失敗 %s: %s", full, e)
            failed.append({"id": mid, "path": r["path"], "error": str(e)[:120]})
    faces.cleanup_persons()
    twins.refresh()
    return {"deleted": deleted, "failed": failed, "freed": freed}


# ---------------------------------------------------------------- 備份照片
class SyncIn(BaseModel):
    src: str
    dst: str


class SyncRunIn(BaseModel):
    job: int
    ids: list[int] = []
    types: list[str] = []


@app.get("/api/sync")
def sync_info():
    lib = cfg.library(current_lib()) or {}
    return {**syncer.job().info(), "saved_src": lib.get("sync_src") or lib.get("photo_dir") or "",
            "saved_dst": lib.get("sync_dst") or "", "auto": syncer.auto_info()}


class SyncAutoIn(BaseModel):
    enabled: bool
    src: str = ""
    dst: str = ""
    time: str = syncer.AUTO_AT


@app.post("/api/sync/auto")
def sync_auto(body: SyncAutoIn):
    with refuse():
        syncer.set_auto(body.enabled, body.src, body.dst, body.time)
    return syncer.auto_info()


@app.post("/api/sync/auto/run")
def sync_auto_run(confirm: bool = False):
    """立即備份；confirm：一次更動或少了很多檔案時，由使用者確認照做。"""
    with refuse():
        syncer.auto_now(confirm)
    return syncer.auto_info()


@app.post("/api/sync/compare")
def sync_compare(body: SyncIn):
    with refuse():
        syncer.start_compare(body.src, body.dst)
    return {"ok": True}


@app.get("/api/sync/items")
def sync_items(type: str = "missing", offset: int = 0, limit: int = 100, ids: int = 0):  # noqa: A002
    j = syncer.job()
    rows = [i for i in j.items if i["type"] == type and not i["done"]]
    if ids:                                            # 全選用：只回傳編號與大小
        return {"job": j.token, "ids": [[i["n"], i["size"]] for i in rows]}
    rows.sort(key=lambda i: i["err"] is None)          # 失敗的排前面
    return {"job": j.token, "total": len(rows), "items": rows[max(0, offset):max(0, offset) + max(1, min(500, limit))]}


@app.post("/api/sync/run")
def sync_run(body: SyncRunIn):
    with refuse():
        return {"ok": True, "total": syncer.start_run(body.job, body.ids, body.types)}


@app.post("/api/sync/cancel")
def sync_cancel():
    syncer.job().cancel()
    return {"ok": True}


@app.get("/api/sync/thumb/{n}")
def sync_thumb(n: int, job: int, side: str = "a"):
    """差異清單的小圖（直接從檔案產生，不寫入快取資料夾）。"""
    j = syncer.job()
    if job != j.token or not 0 <= n < len(j.items) or j.items[n]["kind"] != 0:
        raise HTTPException(404, "沒有預覽")
    it = j.items[n]
    if it["type"] == "extra" or side == "b":
        full = os.path.join(j.dst, it.get("dst_path") or it["path"])
    else:
        full = os.path.join(j.src, it["path"])
    try:
        with _preview_sem:
            data = imaging.render_preview(full, 240)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(404, "無法產生預覽") from e
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------- 遠端連線 / 自動啟動
@app.get("/api/remote")
def remote_info():
    return {**remote.info(), "autostart": bool(cfg.get("autostart"))}


@app.get("/api/qr.png")
def qr(url: str = ""):
    target = url or remote.remote_url() or remote.local_url()
    if len(target) > 300 or not target.startswith(("http://", "https://")):
        raise HTTPException(400, "bad url")
    return Response(remote.qr_png(target), media_type="image/png", headers={"Cache-Control": "no-store"})


class AutostartIn(BaseModel):
    enabled: bool


@app.post("/api/autostart")
def autostart(body: AutostartIn):
    return {"ok": remote.set_autostart(body.enabled)}


@app.post("/api/remote/enable")
def remote_enable():
    cfg.set(remote_enabled=True)
    return {"ok": remote.ensure_serve(), **remote.info()}


@app.post("/api/remote/disable")
def remote_disable():
    cfg.set(remote_enabled=False)
    return {"ok": remote.stop_serve()}


class PortIn(BaseModel):
    port: int


@app.post("/api/port")
def change_port(body: PortIn):
    """改埠號：存檔後自動重新啟動，遠端連線也跟著換。"""
    if not 1024 <= body.port <= 65535:
        raise HTTPException(400, "埠號要在 1024 到 65535 之間")
    if body.port == PORT:
        raise HTTPException(400, "已經是這個埠號了")
    if not remote.port_free(body.port):
        raise HTTPException(400, f"{body.port} 埠已被其他程式使用，請換一個")
    _idle()
    remote.stop_serve()
    cfg.set(port=body.port)
    remote.quit_soon(restart=True)
    return {"ok": True, "port": body.port}


def _idle() -> None:
    """搬檔案、同步到一半時不能重新啟動。"""
    if any(_working(x["id"]) for x in cfg.libraries()):
        raise HTTPException(409, "正在整理資料夾或備份照片，請等它完成再試")


def _working(lib_id: int) -> bool:
    with use_lib(lib_id):
        return organize.st()["running"] or syncer.job().running


@app.post("/api/quit")
def quit_app(request: Request):
    """安裝檔更新程式前用來結束程式；只接受本機。"""
    if not request.client or request.client.host != "127.0.0.1" or request.headers.get("x-forwarded-for"):
        raise HTTPException(403, "只能在這台電腦上操作")
    _idle()
    remote.quit_soon()
    return {"ok": True}


# ---------------------------------------------------------------- 資料庫備份
class BackupIn(BaseModel):
    dir: str | None = None
    days: int | None = None
    models: bool | None = None


@app.get("/api/backup")
def backup_info():
    return backup.info()


@app.post("/api/backup/settings")
def backup_settings(b: BackupIn):
    kw = {}
    if b.dir is not None:
        kw["backup_dir"] = _clean_folder(b.dir, "請選本程式以外的資料夾，最好在另一顆硬碟")
        backup.state["error"] = None
    if b.days is not None:
        kw["backup_days"] = max(0, min(30, b.days))
    if b.models is not None:
        kw["backup_models"] = b.models
    cfg.set(**kw)
    return backup.info()


@app.post("/api/backup/run")
def backup_run():
    try:
        return {"ok": True, "name": backup.run()}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e


class RestoreIn(BaseModel):
    name: str


@app.post("/api/backup/restore")
def backup_restore(b: RestoreIn):
    _idle()
    with refuse():
        backup.prepare_restore(b.name)
    remote.quit_soon(restart=True)
    return {"ok": True}


# ---------------------------------------------------------------- 程式碼備份與安裝檔（只有開發用的那一份才有）
class GitHubIn(BaseModel):
    url: str | None = None
    auto: bool | None = None
    allow_public: bool = False


@app.get("/api/publish")
def publish_info():
    return publish.info()


@app.post("/api/publish/settings")
def publish_settings(b: GitHubIn):
    if b.url is not None:
        with refuse():
            publish.set_remote(b.url, b.allow_public)
    if b.auto is not None:
        cfg.set(github_auto=b.auto)
    return publish.info()


@app.post("/api/publish/run")
def publish_run():
    publish.start(interactive=True)
    return {"ok": True}


@app.get("/api/installer")
def installer_file():
    p = publish.EXE
    if not publish.available() or not p.exists():
        raise HTTPException(404, "還沒有安裝檔")
    return FileResponse(p, media_type="application/octet-stream", filename=p.name, headers={"Cache-Control": "no-store"})


def serve_forever():
    """建立 uvicorn 伺服器物件（由 app.pyw 在背景執行緒啟動）。"""
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False,
                            proxy_headers=True, forwarded_allow_ips="127.0.0.1", timeout_keep_alive=30)
    return uvicorn.Server(config)
