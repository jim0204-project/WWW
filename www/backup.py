"""資料庫備份與還原：把每位使用者的資料庫和設定壓成一個 ZIP，放到使用者選的資料夾。

* 照片原檔、縮圖不在備份裡（縮圖會自動重建）。
* 沒辦法重新下載的模型只複製一次，放在備份資料夾的「模型」裡，換新電腦還原時一起帶過去。
* 還原：先解壓縮並檢查，重新啟動時才換上；換下來的資料庫留在 data\\還原前-<時間>。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__, db
from .config import CONFIG_PATH, DATA, FACE_CROPS, MODELS, cfg, use_lib

log = logging.getLogger("www.backup")

NAME = re.compile(r"^時地人備份_(\d{4}-\d\d-\d\d_\d{6})\.zip$")
DB_NAME = re.compile(r"^www(-\d+)?\.db$")
KEEP = 10
MODEL_DIR = "模型"
MODEL_FILES = ("clip_vitb16_visual.onnx", "face_junk.npy")
TMP = DATA / "backup-tmp"
PENDING = DATA / "restore-ready"
LOCAL_KEYS = ("port", "remote_enabled", "backup_dir", "backup_days", "backup_models", "github_auto", "github_public_ok")   # 這台電腦自己的設定，不隨備份還原

_lock = threading.Lock()
state: dict = {"running": False, "message": "", "error": None}


def folder() -> Path | None:
    p = (cfg.get("backup_dir") or "").strip()
    return Path(p) if p else None


def listing() -> list[dict]:
    d = folder()
    out = []
    try:
        files = list(d.iterdir()) if d else []
    except OSError:
        return []
    for p in files:
        m = NAME.match(p.name)
        if not m:
            continue
        try:
            with zipfile.ZipFile(p) as z:
                info = json.loads(z.read("備份資訊.json"))
        except Exception:  # noqa: BLE001
            info = {"bad": True}
        out.append({"name": p.name, "size": p.stat().st_size, "at": datetime.strptime(m[1], "%Y-%m-%d_%H%M%S").timestamp(),
                    "version": info.get("version"), "libraries": info.get("libraries", []), "bad": bool(info.get("bad"))})
    return sorted(out, key=lambda x: -x["at"])


def info() -> dict:
    d = folder()
    return {"dir": str(d) if d else "", "dir_ok": bool(d and d.is_dir()), "days": cfg.get("backup_days"),
            "models": bool(cfg.get("backup_models")), "keep": KEEP,
            "same_drive": bool(d and os.path.splitdrive(str(d))[0].lower() == os.path.splitdrive(str(DATA))[0].lower()),
            "backups": listing(), **state}


def _snapshot(lib: int, dest: Path) -> dict:
    """在程式使用中也能取得一致的資料庫複本。"""
    src = sqlite3.connect(str(db.db_path(lib)), timeout=60)
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("DELETE FROM media_text")                 # 圖片裡讀出來的文字（帳號等）不放進備份；還原後會重新讀
        dst.commit()
        dst.execute("VACUUM")
        _check(dst)
        one = lambda q: dst.execute(q).fetchone()[0]          # noqa: E731
        return {"media": one("SELECT COUNT(*) FROM media"), "named": one("SELECT COUNT(*) FROM persons WHERE name != ''")}
    finally:
        dst.close()
        src.close()


def _check(c: sqlite3.Connection) -> None:
    r = c.execute("PRAGMA quick_check").fetchone()[0]
    if r != "ok":
        raise RuntimeError(f"資料庫檢查沒有通過：{r}")
    c.execute("SELECT COUNT(*) FROM media").fetchone()


def run() -> str:
    """備份一次，回傳檔名。"""
    d = folder()
    if d is None:
        raise ValueError("請先選擇備份資料夾")
    if not d.is_dir():
        raise ValueError("找不到備份資料夾（可能是外接硬碟沒有接上）")
    if not _lock.acquire(blocking=False):
        raise ValueError("正在備份或還原，請稍候")
    part = None
    try:
        state.update(running=True, message="複製資料庫", error=None)
        shutil.rmtree(TMP, ignore_errors=True)
        TMP.mkdir(parents=True)
        libs = cfg.libraries()
        need = sum(db.db_path(x["id"]).stat().st_size for x in libs)
        if shutil.disk_usage(d).free < need * 1.1:
            raise RuntimeError("備份資料夾所在的磁碟空間不足")
        meta = [{"id": x["id"], "name": x["name"], **_snapshot(x["id"], TMP / db.db_path(x["id"]).name)} for x in libs]
        name = f"時地人備份_{datetime.now():%Y-%m-%d_%H%M%S}.zip"
        part = d / (name + ".part")
        state["message"] = "壓縮"
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            z.writestr("備份資訊.json", json.dumps({"app": "WWW", "version": __version__, "libraries": meta}, ensure_ascii=False))
            z.write(CONFIG_PATH, "config.json")
            for x in libs:
                n = db.db_path(x["id"]).name
                z.write(TMP / n, n)
        with zipfile.ZipFile(part) as z:                      # 寫到外接硬碟 / 網路磁碟後讀回來核對一次
            if z.testzip():
                raise RuntimeError("備份檔讀回來核對時有錯誤")
        part.replace(d / name)
        if cfg.get("backup_models"):
            _copy_models(MODELS, d / MODEL_DIR)
        for old in listing()[KEEP:]:
            (d / old["name"]).unlink(missing_ok=True)
        log.info("資料庫已備份：%s", name)
        return name
    except Exception as e:
        state["error"] = str(e)
        if part is not None:
            part.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
        state.update(running=False, message="")
        _lock.release()


def _copy_models(src: Path, dst: Path) -> None:
    for n in MODEL_FILES:
        a, b = src / n, dst / n
        if a.exists() and not (b.exists() and b.stat().st_size == a.stat().st_size):
            state["message"] = "複製分類模型（只需一次）"
            dst.mkdir(parents=True, exist_ok=True)
            t = b.with_name(n + ".part")
            shutil.copyfile(a, t)
            t.replace(b)


def due() -> bool:
    days, d = int(cfg.get("backup_days") or 0), folder()
    if days <= 0 or d is None or not d.is_dir():
        return False
    have = listing()
    if not have:
        return True
    if time.time() - have[0]["at"] <= days * 86400 - 1800:
        return False
    good = max((sum(x.get("media", 0) for x in b["libraries"]) for b in have), default=0)
    now = 0
    for x in cfg.libraries():
        with use_lib(x["id"]):
            now += db.count("media")
    if now < good * 0.5:                                      # 新電腦還沒還原、或資料出了問題：別讓空的把好的擠掉
        state["error"] = f"目前只有 {now:,} 個項目，備份裡有 {good:,} 個，所以先不自動備份。確定要備份現在的資料，請按「立即備份」。"
        return False
    return True


def loop() -> None:
    """依設定自動備份（外接硬碟沒接上時就等下次）。"""
    time.sleep(120)
    while True:
        try:
            if due():
                run()
        except ValueError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("自動備份失敗")
        time.sleep(1800)


# ---------------------------------------------------------------- 還原
def prepare_restore(name: str) -> dict:
    """解壓縮並檢查；真正換上要等重新啟動（apply_pending）。"""
    d = folder()
    if not NAME.match(name) or d is None or not (d / name).is_file():
        raise ValueError("找不到這個備份檔")
    if not _lock.acquire(blocking=False):
        raise ValueError("正在備份或還原，請稍候")
    try:
        state.update(running=True, message="檢查備份檔", error=None)
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(PENDING, ignore_errors=True)
        TMP.mkdir(parents=True)
        with zipfile.ZipFile(d / name) as z:
            files = [n for n in z.namelist() if DB_NAME.match(n) or n == "config.json"]
            if "www.db" not in files or "config.json" not in files:
                raise ValueError("備份檔不完整")
            for n in files:
                z.extract(n, TMP)
        json.loads((TMP / "config.json").read_text(encoding="utf-8"))
        for n in files:
            if n.endswith(".db"):
                c = sqlite3.connect(str(TMP / n))
                try:
                    _check(c)
                finally:
                    c.close()
        if (d / MODEL_DIR).is_dir():
            _copy_models(d / MODEL_DIR, MODELS)
        TMP.replace(PENDING)
        return {"files": files}
    except (zipfile.BadZipFile, sqlite3.DatabaseError, OSError) as e:
        shutil.rmtree(TMP, ignore_errors=True)
        raise ValueError(f"無法讀取備份檔：{e}") from e
    except Exception:
        shutil.rmtree(TMP, ignore_errors=True)
        raise
    finally:
        state.update(running=False, message="")
        _lock.release()


def _stale(old: Path, new: Path) -> tuple[list[int], list[int]]:
    """編號相同但其實是別張照片 / 別張臉的，要重做縮圖。"""
    def rows(p: Path, sql: str) -> dict:
        if not p.exists():
            return {}
        c = sqlite3.connect(str(p))
        try:
            return {r[0]: r[1:] for r in c.execute(sql)}
        except sqlite3.DatabaseError:
            return {}
        finally:
            c.close()
    out = []
    for sql in ("SELECT id, size, CAST(mtime AS INTEGER), name FROM media", "SELECT id, media_id, x, y FROM faces"):
        a, b = rows(old, sql), rows(new, sql)
        out.append([i for i, v in a.items() if b.get(i) != v])
    return out[0], out[1]


def apply_pending() -> bool:
    """啟動時（資料庫還沒打開前）呼叫：有準備好的還原就換上。"""
    if not (PENDING / "www.db").exists():
        return False
    from . import imaging

    keep = DATA / f"還原前-{datetime.now():%Y%m%d-%H%M%S}"
    keep.mkdir()
    new = json.loads((PENDING / "config.json").read_text(encoding="utf-8"))
    here = {x["id"]: x["photo_dir"] for x in cfg.libraries()}
    libs = new.get("libraries") or [{"id": 1, "name": "我的照片", "photo_dir": new.get("photo_dir") or ""}]
    for x in libs:                                            # 換了電腦、舊路徑不存在 → 用這台已經設定好的資料夾
        if not os.path.isdir(x["photo_dir"] or "") and here.get(x["id"]) and os.path.isdir(here[x["id"]]):
            x["photo_dir"] = here[x["id"]]
    try:
        if CONFIG_PATH.exists():
            shutil.copy2(CONFIG_PATH, keep / "config.json")
        for p in list(DATA.iterdir()):
            if DB_NAME.match(p.name.removesuffix("-wal").removesuffix("-shm")):
                p.replace(keep / p.name)
        for p in PENDING.glob("*.db"):
            for i in (s := _stale(keep / p.name, p))[0]:
                imaging.remove_derived(i)
            for f in s[1]:
                (FACE_CROPS / f"{f // 1000:05d}" / f"{f}.jpg").unlink(missing_ok=True)
            p.replace(DATA / p.name)
            c = sqlite3.connect(str(DATA / p.name))
            c.execute("INSERT OR REPLACE INTO kv(key, value) VALUES('restored', '1')")
            c.commit()
            c.close()
    except Exception:
        log.exception("還原失敗，換回原本的資料庫")
        for p in keep.iterdir():
            shutil.copy2(p, DATA / p.name)
        shutil.rmtree(PENDING, ignore_errors=True)
        return False
    cfg.set(**{k: v for k, v in new.items() if k not in LOCAL_KEYS and k != "libraries"}, libraries=libs)
    shutil.rmtree(PENDING, ignore_errors=True)
    for p in sorted(DATA.glob("還原前-*"))[:-2]:
        shutil.rmtree(p, ignore_errors=True)
    log.info("已還原備份，原本的資料庫放在 %s", keep.name)
    return True
