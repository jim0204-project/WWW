"""多個使用者（照片庫）：每位使用者有自己的照片資料夾與資料庫，互不影響。

* 第 1 位沿用 data/www.db；其餘為 data/www-<id>.db。
* 各庫的項目編號落在不同區間（每庫 10 億），所以 /thumb/<id> 之類的網址只看編號就知道屬於哪一庫，
  瀏覽器快取與縮圖資料夾也不會互相混淆。
"""
from __future__ import annotations

import logging
import os
import threading

from . import db, faces, imaging
from .config import cfg, current_lib, use_lib

log = logging.getLogger("www.libs")


def norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def inside(child, parent) -> bool:
    """child 是否等於或位於 parent 之內。"""
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def check_folder(path: str, lib: int | None) -> None:
    """同一個資料夾不能同時給兩位使用者。（互相包含沒關係，外層掃描時會自動略過別人的資料夾。）"""
    for x in cfg.libraries():
        if x["id"] != lib and x["photo_dir"] and norm(x["photo_dir"]) == norm(path):
            raise ValueError(f"這個資料夾已經是「{x['name']}」的照片資料夾")


def add(name: str, photo_dir: str) -> dict:
    from .scanner import scanners

    if photo_dir:
        check_folder(photo_dir, None)
    lib = cfg.add_library(name, photo_dir)
    with use_lib(lib["id"]):
        db.init()
    scanners.start(lib["id"])
    scanners.request_all()          # 其他使用者的資料夾若包含這個資料夾，要重新掃描把它排除
    return lib


def remove(lib_id: int) -> None:
    """移除使用者：只刪除索引、縮圖與命名，照片原檔完全不動。"""
    from .scanner import scanners

    sc = scanners.pop(lib_id)
    cfg.remove_library(lib_id)
    threading.Thread(target=_purge, args=(lib_id, sc), daemon=True, name=f"purge-{lib_id}").start()


def _purge(lib_id: int, sc) -> None:
    try:
        if sc is not None:
            sc.stop()
            sc.join(120)
        with use_lib(lib_id):
            mids = [r[0] for r in db.q("SELECT id FROM media")]
            fids = [r[0] for r in db.q("SELECT id FROM faces")]
        for m in mids:
            imaging.remove_derived(m)
        for f in fids:
            faces.crop_path(f).unlink(missing_ok=True)
        db.drop(lib_id)
        log.info("已移除使用者 %d 的索引（%d 個項目），照片原檔未更動", lib_id, len(mids))
    except Exception:  # noqa: BLE001
        log.exception("清除使用者 %d 的索引時發生錯誤", lib_id)
    from .scanner import scanners
    scanners.request_all()


__all__ = ["add", "remove", "check_folder", "inside", "norm", "current_lib"]
