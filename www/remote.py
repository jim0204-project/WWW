"""Tailscale 遠端連線、QR code、開機後自動檢查並啟動。

程式本身只監聽本機 127.0.0.1（埠號可在設定頁更改，預設 8088）；外出時透過 `tailscale serve` 提供
https://<電腦名>.<tailnet>.ts.net:8088（僅限自己的 tailnet，不對公開網路開放）。
"""
from __future__ import annotations

import io
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import APP_NAME, HOST, NO_WINDOW, PORT, ROOT, WEB, cfg, find_tailscale, run

log = logging.getLogger("www.remote")

_cache: dict = {"ts": 0.0, "data": None}
serve_error: str | None = None


def local_url() -> str:
    return f"http://{HOST}:{PORT}"


def _ask(*args: str) -> dict:
    r = run([find_tailscale(), *args, "--json"], timeout=10)
    return json.loads(r.stdout.decode("utf-8", "ignore") or "{}") or {}


def tailscale_status(force: bool = False) -> dict:
    if not force and _cache["data"] is not None and time.time() - _cache["ts"] < 30:
        return _cache["data"]
    out = {"installed": False, "running": False, "ip": None, "dns": None}
    if find_tailscale():
        out["installed"] = True
        try:
            d = _ask("status")
            me = d.get("Self") or {}
            out["running"] = d.get("BackendState") == "Running"
            out["ip"] = next((i for i in me.get("TailscaleIPs") or [] if "." in i), None)
            out["dns"] = (me.get("DNSName") or "").rstrip(".") or None
        except Exception as e:  # noqa: BLE001
            log.warning("tailscale status 失敗：%s", e)
    _cache.update(ts=time.time(), data=out)
    return out


def _serve_config() -> dict:
    try:
        return _ask("serve", "status")
    except Exception:  # noqa: BLE001
        return {}


def serve_active(st: dict | None = None) -> bool:
    st = st or tailscale_status()
    if not st.get("dns"):
        return False
    web = (_serve_config().get("Web") or {}).get(f"{st['dns']}:{PORT}") or {}
    proxy = ((web.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
    return proxy.endswith((f"127.0.0.1:{PORT}", f"localhost:{PORT}"))


def ensure_serve() -> bool:
    """確保 tailscale serve 已把 https://<dns>:8088 轉到本機（只在缺少時設定一次）。"""
    global serve_error
    serve_error = _start_serve() if cfg.get("remote_enabled") else None
    return bool(cfg.get("remote_enabled")) and serve_error is None


def _start_serve() -> str | None:
    """回傳錯誤訊息；成功則是 None。"""
    st = tailscale_status(force=True)
    if not st["installed"]:
        return "這台電腦沒有安裝 Tailscale"
    if not st["running"] or not st["dns"]:
        return "Tailscale 尚未連線"
    if serve_active(st):
        return None
    if str(PORT) in (_serve_config().get("TCP") or {}):
        return f"Tailscale Serve 的 {PORT} 埠已被其他服務使用"
    try:
        r = run([find_tailscale(), "serve", "--bg", f"--https={PORT}", f"http://127.0.0.1:{PORT}"], timeout=25)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).decode("utf-8", "ignore").strip()[-300:])
    except subprocess.TimeoutExpired:
        return "Tailscale Serve 設定逾時（tailnet 可能尚未啟用 HTTPS 憑證）"
    except Exception as e:  # noqa: BLE001
        return f"Tailscale Serve 設定失敗：{e}"
    if not serve_active(st):
        return "Tailscale Serve 設定後仍未生效"
    log.info("Tailscale Serve 已啟用：%s", remote_url())
    return None


def stop_serve() -> bool:
    """取消遠端連線。只取消轉到本程式的那一個設定，不動別的服務。"""
    if not serve_active(tailscale_status(force=True)):
        return True
    try:
        r = run([find_tailscale(), "serve", f"--https={PORT}", "off"], timeout=25)
        if r.returncode == 0:
            log.info("Tailscale Serve 已停用（%d 埠）", PORT)
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        log.warning("停用 Tailscale Serve 失敗：%s", e)
        return False


def port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


on_quit = None                                                # 由 app.pyw 設定：結束程式


def quit_soon(restart: bool = False) -> None:
    """回應送出後再結束；restart：另外啟動一個，等這個結束後接手。"""
    def go() -> None:
        time.sleep(0.8)
        if restart:
            exe, script = launcher_command()
            subprocess.Popen([exe, script, "--after", str(os.getpid())], cwd=str(ROOT), close_fds=True,
                             creationflags=NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        if on_quit:
            on_quit()
    threading.Thread(target=go, daemon=True, name="quit").start()


def remote_url() -> str | None:
    dns = tailscale_status()["dns"]
    return f"https://{dns}:{PORT}" if dns else None


def info() -> dict:
    st = tailscale_status()
    return {"enabled": bool(cfg.get("remote_enabled")), "port": PORT, "local": local_url(), "remote": st["running"] and remote_url() or None,
            "tailscale": st, "serve_ok": st["running"] and serve_active(st), "error": serve_error}


def qr_png(text: str) -> bytes:
    import qrcode

    q = qrcode.QRCode(border=2, box_size=10, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(text)
    q.make(fit=True)
    img = q.make_image(fill_color="#121C3F", back_color="white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def copy_to_clipboard(text: str) -> bool:
    try:
        p = subprocess.run(["clip"], input=text.encode("mbcs", "ignore"), creationflags=NO_WINDOW, timeout=5)
        return p.returncode == 0
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 開機後自動檢查並啟動
TASK = APP_NAME                                               # 工作排程器裡的名稱
CHECK_MINUTES = 5


def _startup_lnk() -> str:
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs",
                        "Startup", f"{TASK}.lnk")


def launcher_command() -> tuple[str, str]:
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    return pyw, str(ROOT / "app.pyw")


def _powershell(script: str, what: str, **env: str) -> bool:
    """執行一段 PowerShell；路徑等內容用環境變數傳入，不必處理引號。"""
    exe, app = launcher_command()
    env = {**os.environ, "WWW_EXE": exe, "WWW_SCRIPT": f'"{app}"', "WWW_DIR": str(ROOT), **env}
    try:
        r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                 "$ErrorActionPreference='Stop';" + script], timeout=60, env=env)
        if r.returncode == 0:
            return True
        log.warning("%s失敗：%s", what, r.stderr.decode("mbcs", "replace").strip()[:300])
    except Exception as e:  # noqa: BLE001
        log.warning("%s失敗：%s", what, e)
    return False


def make_shortcut(lnk_path: str, args: str) -> bool:
    """建立啟動捷徑。args：--open 啟動後順便打開網頁（手動啟動用）；--boot 登入 Windows 時用，不打開網頁。"""
    return _powershell(
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:WWW_LNK);"
        "$s.TargetPath=$env:WWW_EXE;$s.Arguments=$env:WWW_SCRIPT+' '+$env:WWW_ARGS;"
        "$s.WorkingDirectory=$env:WWW_DIR;$s.IconLocation=$env:WWW_ICO;$s.Description=$env:WWW_DESC;$s.Save()",
        "建立捷徑", WWW_LNK=lnk_path, WWW_ARGS=args, WWW_ICO=str(WEB / "icons" / "app.ico"), WWW_DESC=APP_NAME,
    ) and os.path.exists(lnk_path)


def _make_task() -> bool:
    """Windows 工作排程：每幾分鐘看一次程式有沒有在執行，沒有就打開。不需要系統管理員權限。"""
    return _powershell(
        "$a=New-ScheduledTaskAction -Execute $env:WWW_EXE -Argument ($env:WWW_SCRIPT+' --check') -WorkingDirectory $env:WWW_DIR;"
        f"$t=New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes {CHECK_MINUTES});"
        "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-Priority 5 -ExecutionTimeLimit (New-TimeSpan -Minutes 5);"            # 預設的優先權太低，會拖慢程式
        "Register-ScheduledTask -TaskName $env:WWW_TASK -Action $a -Trigger $t -Settings $s "
        "-Description $env:WWW_DESC -Force | Out-Null",
        "建立定時檢查", WWW_TASK=TASK, WWW_DESC=f"每 {CHECK_MINUTES} 分鐘檢查{APP_NAME}有沒有在執行，沒有就自動啟動（在程式的設定頁可以關閉）")


def _drop_task() -> bool:
    return _powershell("Get-ScheduledTask | Where-Object TaskName -eq $env:WWW_TASK | Unregister-ScheduledTask -Confirm:$false",
                       "取消定時檢查", WWW_TASK=TASK)


def set_autostart(on: bool) -> bool:
    cfg.set(autostart=on)
    if on:
        lnk, task = make_shortcut(_startup_lnk(), "--boot"), _make_task()
        return lnk and task
    try:
        Path(_startup_lnk()).unlink(missing_ok=True)
    except OSError as e:
        log.warning("移除開機捷徑失敗：%s", e)
        return False
    return _drop_task()
