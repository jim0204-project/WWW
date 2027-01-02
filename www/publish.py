"""程式碼備份到 GitHub、自動重做安裝檔。只有「原始的那一份」（有 .git 的資料夾）才會動作，安裝出來的電腦不會。

程式碼有變動 → 更新說明與介紹圖 → 重做安裝檔 → 記錄一個版本（commit）→ 有設定 GitHub 就上傳。
照片、資料庫、模型、設定都在 data\\，被 .gitignore 排除；只上傳 ALLOW 列出的位置與檔案種類，
上傳前再檢查一次沒有混進私人資料。倉庫是公開的話，要使用者在設定頁確認過才會上傳。
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .config import DEV, NO_WINDOW, ROOT, cfg

log = logging.getLogger("www.publish")

EXE = ROOT / "時地人安裝檔.exe"
BUILD_INFO = ROOT / "installer" / "build.json"
URL = re.compile(r"^(?:https://)?(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")
MAX_FILE = 20 * 1024 * 1024
# 放在專案資料夾裡的其他東西（照片、文件…）一律不上傳
ALLOW = (".gitignore", ".gitattributes", "README.md", "README.en.md", "LICENSE", "docs", "app.pyw", "start.bat", "requirements.txt", "時地人安裝檔.exe",
         "www", "web", "tools", "assets", "installer")
INTRO = ("docs/intro.zh-TW.png", "docs/intro.en.png")        # 介紹圖：由 tools/build_intro.py 畫出來的，沒有用到照片
TEXT = (".py", ".pyw", ".ps1", ".js", ".css", ".html", ".md", ".txt", ".json", ".bat", ".cs", ".webmanifest", ".manifest", ".svg", "")

_lock = threading.Lock()
state: dict = {"running": False, "message": "", "error": None, "last_push": None, "public": None}


def git(*args: str, timeout: float = 60, interactive: bool = False, check: bool = True) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if not interactive:
        env["GCM_INTERACTIVE"] = "never"                     # 背景上傳時不要突然跳出登入視窗
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=ROOT, env=env, capture_output=True,
                       timeout=timeout, creationflags=NO_WINDOW)
    out = r.stdout.decode("utf-8", "replace").strip()
    if check and r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-400:] or out[-400:] or "git 執行失敗")
    return out


def available() -> bool:
    return (ROOT / ".git").is_dir()


def remote_url() -> str:
    u = git("remote", "get-url", "origin", check=False)
    return re.sub(r"//[^/@]*@", "//", u) if u and not u.startswith("error") else ""


def info() -> dict:
    if not available():
        return {"available": False}
    try:
        built = json.loads(BUILD_INFO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        built = None
    try:
        url = remote_url()
        ahead = git("rev-list", "--count", "@{u}..HEAD", check=False) if url else ""
    except (OSError, subprocess.SubprocessError) as e:
        return {"available": True, "url": "", "error": f"找不到 git：{e}"}
    return {"available": True, "url": url, "auto": bool(cfg.get("github_auto")), "installer": built if EXE.exists() else None,
            "installer_size": EXE.stat().st_size if EXE.exists() else 0,
            "ahead": int(ahead) if ahead.isdigit() else None, "last_push": state["last_push"] or cfg.get("github_last_push"),
            **{k: state[k] for k in ("running", "message", "error")},
            "public": bool(cfg.get("github_public_ok")) if state["public"] is None else state["public"]}


def _is_public(owner: str, repo: str) -> bool:
    """不帶任何身分去問 GitHub：看得到就是公開的。"""
    req = urllib.request.Request(f"https://api.github.com/repos/{owner}/{repo}", headers={"User-Agent": "git-backup"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise ValueError(f"無法向 GitHub 確認這個倉庫是不是私人的（{e.code}），請稍後再試") from e
    except OSError as e:
        raise ValueError("連不上 GitHub，請確認網路後再試") from e


class PublicRepo(ValueError):
    """公開的倉庫，還沒有確認要用。"""


def set_remote(url: str, allow_public: bool = False) -> None:
    if not available():
        raise ValueError("這一份程式不是原始資料夾，不能設定上傳")
    if not url.strip():
        if remote_url():
            git("remote", "remove", "origin")
        return
    m = URL.match(url.strip())
    if not m:
        raise ValueError("網址格式不對，應該像 https://github.com/帳號/倉庫名稱")
    public = _is_public(m[1], m[2])
    if public and not allow_public:
        raise PublicRepo("這個倉庫是公開的，任何人都看得到程式碼、下載得到安裝檔。")
    cfg.set(github_public_ok=public)
    state["public"] = public
    full = f"https://{m[1]}@github.com/{m[1]}/{m[2]}.git"      # 帶帳號：電腦上有好幾個 GitHub 帳號時選對的那個
    git("remote", *(["set-url"] if remote_url() else ["add"]), "origin", full)
    state["error"] = None


def _private_words() -> list[str]:
    from . import remote
    home = str(Path.home())
    words = [home, home.replace("\\", "/"), home.replace("\\", "\\\\")]
    dns = remote.tailscale_status().get("dns")
    if dns:
        words.append(dns)
    mail = git("config", "--global", "user.email", check=False)
    if "@" in mail:
        words.append(mail)
    words = [w for w in words if len(w) > 4]
    for p in (ROOT / "data").glob("www*.db"):                  # 命名過的人名（太短的容易和一般文字混淆，不列入）
        if not re.fullmatch(r"www(-\d+)?\.db", p.name):
            continue
        try:
            c = sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True)
            try:
                words += [r[0].strip() for r in c.execute("SELECT name FROM persons WHERE name IS NOT NULL") if len(r[0].strip()) >= 3]
            finally:
                c.close()
        except sqlite3.Error as e:
            raise RuntimeError(f"無法讀取人名來檢查隱私，先不上傳（{e}）") from e
    words += [str(x["photo_dir"]) for x in cfg.libraries() if len(str(x["photo_dir"] or "")) > 4]
    words += [cfg.get("backup_dir")] if len(cfg.get("backup_dir") or "") > 4 else []
    return [w.lower() for w in words]


def check_private(files: list[str]) -> list[str]:
    """準備上傳的檔案裡有沒有私人資料；回傳有問題的說明。"""
    bad, words = [], _private_words()
    for f in files:
        p = ROOT / f
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if not (ext in TEXT or f == EXE.name or f in INTRO or f.startswith("web/icons/") and ext in (".png", ".ico") or f.startswith("assets/models/") and ext == ".npz"):
            bad.append(f"{f}（不該上傳的檔案）")
        elif p.stat().st_size > MAX_FILE:
            bad.append(f"{f}（檔案太大）")
        elif ext in TEXT:
            text = p.read_text(encoding="utf-8", errors="ignore").lower()
            if any(w in text for w in words):
                bad.append(f"{f}（內容有這台電腦的路徑、網址、信箱或人名）")
    return bad


def commit() -> bool:
    """有變動就重做安裝檔並記錄一個版本。"""
    from tools import build_installer, build_intro, i18n

    lack = i18n.missing()
    if lack:
        raise RuntimeError(f"還有 {len(lack)} 條文字沒有英文，先不上傳：{'、'.join(lack[:3])}")
    state["message"] = "重畫介紹圖"
    build_intro.build_if_changed()                           # 說明的更新內容、中英文介紹圖；要在做安裝檔之前
    state["message"] = "重做安裝檔"
    build_installer.build_if_changed()
    git("add", "-A", "--", *(a for a in ALLOW if (ROOT / a).exists() or git("ls-files", "--", a)))
    names = [n for n in git("diff", "--cached", "--name-only", "-z").split("\0") if n]
    if not names:
        return False
    bad = check_private(names)
    if bad:
        git("reset", "-q", check=False)
        raise RuntimeError(f"為了保護隱私，先不上傳：{'、'.join(bad[:5])}")
    git("commit", "-q", "-m", f"版本 {__version__}：更新 {len(names)} 個檔案")
    log.info("已記錄版本 %s（%d 個檔案）", __version__, len(names))
    return True


def run(interactive: bool = False) -> None:
    if not available() or not _lock.acquire(blocking=False):
        return
    try:
        state.update(running=True, error=None)
        commit()
        if remote_url() and (interactive or cfg.get("github_auto")):
            branch = git("rev-parse", "--abbrev-ref", "HEAD")
            tip = git("rev-parse", "HEAD")
            if interactive or git("rev-parse", "@{u}", check=False) != tip:
                m = URL.match(remote_url())
                if m:
                    state["public"] = _is_public(m[1], m[2])
                    if state["public"] and not cfg.get("github_public_ok"):
                        raise RuntimeError("這個倉庫變成公開的了，先不上傳。確定要公開的話，到設定頁再按一次「儲存」並確認。")
                state["message"] = "上傳到 GitHub"
                git("push", "-u", "origin", branch, timeout=600, interactive=interactive)
                state["last_push"] = time.time()
                cfg.set(github_last_push=state["last_push"])
                log.info("程式碼已上傳到 GitHub")
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if re.search(r"authentication|could not read|credential|403|interactive", msg, re.I):
            msg = "GitHub 沒有登入或沒有權限。請在這台電腦按「立即上傳」，會跳出 GitHub 登入視窗。"
        elif re.search(r"not found|404", msg, re.I):
            msg = "找不到這個倉庫，請確認網址，或登入的帳號有沒有權限。"
        elif re.search(r"rejected|fetch first|non-fast-forward", msg, re.I):
            msg = "GitHub 上有這台電腦沒有的內容（例如建立倉庫時加了 README），為避免蓋掉所以沒有上傳。請換一個空的倉庫。"
        state["error"] = msg
        log.warning("程式碼備份失敗：%s", e)
    finally:
        state.update(running=False, message="")
        _lock.release()


def start(interactive: bool = False) -> None:
    threading.Thread(target=run, args=(interactive,), daemon=True, name="publish").start()


def watch() -> None:
    """啟動後一分鐘檢查一次，之後每小時檢查一次程式碼有沒有變動。"""
    if not available() or DEV:
        return

    def loop() -> None:
        time.sleep(60)
        while True:
            run()
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="publish-watch").start()
