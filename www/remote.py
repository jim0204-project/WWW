"""Tailscale 遠端連線、QR code、開機自動啟動。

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

from .config import APP_NAME, HOST, NO_WINDOW, PORT, ROOT, WEB, cfg, find_tailscale, run

log = logging.getLogger("www.remote")

_cache: dict = {"ts": 0.0, "data": None}
serve_error: str | None = None


def local_url() -> str:
    return f"http://{HOST}:{PORT}"


def tailscale_status(force: bool = False) -> dict:
    if not force and _cache["data"] is not None and time.time() - _cache["ts"] < 30:
        return _cache["data"]
    out = {"installed": False, "running": False, "ip": None, "dns": None}
    exe = find_tailscale()
    if exe:
        out["installed"] = True
        try:
            r = run([exe, "status", "--json"], timeout=10)
            d = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
            me = d.get("Self") or {}
            out["running"] = d.get("BackendState") == "Running"
            ips = me.get("TailscaleIPs") or []
            out["ip"] = next((i for i in ips if "." in i), None)
            out["dns"] = (me.get("DNSName") or "").rstrip(".") or None
        except Exception as e:  # noqa: BLE001
            log.warning("tailscale status 失敗：%s", e)
    _cache.update(ts=time.time(), data=out)
    return out


def _serve_config() -> dict:
    exe = find_tailscale()
    if not exe:
        return {}
    try:
        r = run([exe, "serve", "status", "--json"], timeout=10)
        return json.loads(r.stdout.decode("utf-8", "ignore") or "{}") or {}
    except Exception:  # noqa: BLE001
        return {}


def serve_active(st: dict | None = None) -> bool:
    st = st or tailscale_status()
    if not st.get("dns"):
        return False
    web = (_serve_config().get("Web") or {}).get(f"{st['dns']}:{PORT}") or {}
    proxy = ((web.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
    return proxy.endswith(f"127.0.0.1:{PORT}") or proxy.endswith(f"localhost:{PORT}")


def ensure_serve() -> bool:
    """確保 tailscale serve 已把 https://<dns>:8088 轉到本機（只在缺少時設定一次）。"""
    global serve_error
    if not cfg.get("remote_enabled"):
        serve_error = None
        return False
    st = tailscale_status(force=True)
    if not st["installed"]:
        serve_error = "這台電腦沒有安裝 Tailscale"
        return False
    if not st["running"] or not st["dns"]:
        serve_error = "Tailscale 尚未連線"
        return False
    if serve_active(st):
        serve_error = None
        return True
    cfg_now = _serve_config()
    if str(PORT) in (cfg_now.get("TCP") or {}):
        serve_error = f"Tailscale Serve 的 {PORT} 埠已被其他服務使用"
        return False
    try:
        r = run([find_tailscale(), "serve", "--bg", f"--https={PORT}", f"http://127.0.0.1:{PORT}"], timeout=25)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).decode("utf-8", "ignore").strip()[-300:])
    except subprocess.TimeoutExpired:
        serve_error = "Tailscale Serve 設定逾時（tailnet 可能尚未啟用 HTTPS 憑證）"
        return False
    except Exception as e:  # noqa: BLE001
        serve_error = f"Tailscale Serve 設定失敗：{e}"
        return False
    ok = serve_active(st)
    serve_error = None if ok else "Tailscale Serve 設定後仍未生效"
    if ok:
        log.info("Tailscale Serve 已啟用：%s", remote_url())
    return ok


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
    st = tailscale_status()
    if st.get("dns"):
        return f"https://{st['dns']}:{PORT}"
    return None


def info() -> dict:
    st = tailscale_status()
    return {"enabled": bool(cfg.get("remote_enabled")), "port": PORT, "local": local_url(), "remote": remote_url() if st["running"] else None,
            "tailscale": st, "serve_ok": serve_active(st) if st["running"] else False, "error": serve_error}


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


# ---------------------------------------------------------------- 開機自動啟動
def _startup_lnk() -> str:
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs",
                        "Startup", "時地人 WWW.lnk")


def launcher_command() -> tuple[str, str]:
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    return pyw, str(ROOT / "app.pyw")


def make_shortcut(lnk_path: str, open_ui: bool = False) -> bool:
    """建立啟動捷徑。open_ui=True 時啟動後順便打開網頁（手動啟動用）；開機自動啟動則不開。"""
    exe, script = launcher_command()
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:WWW_LNK);"
        "$s.TargetPath=$env:WWW_EXE;$s.Arguments='\"'+$env:WWW_SCRIPT+'\"'+$env:WWW_ARGS;"
        "$s.WorkingDirectory=$env:WWW_DIR;$s.IconLocation=$env:WWW_ICO;"
        "$s.Description=$env:WWW_DESC;$s.Save()"
    )
    env = dict(os.environ, WWW_LNK=lnk_path, WWW_EXE=exe, WWW_SCRIPT=script, WWW_DIR=str(ROOT),
               WWW_ICO=str(WEB / "icons" / "app.ico"), WWW_DESC=APP_NAME,
               WWW_ARGS=" --open" if open_ui else "")
    try:
        r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                timeout=30, env=env)
        return r.returncode == 0 and os.path.exists(lnk_path)
    except Exception as e:  # noqa: BLE001
        log.warning("建立捷徑失敗：%s", e)
        return False


def autostart_enabled() -> bool:
    return os.path.exists(_startup_lnk())


def set_autostart(on: bool) -> bool:
    lnk = _startup_lnk()
    if on:
        return make_shortcut(lnk)
    try:
        if os.path.exists(lnk):
            os.remove(lnk)
        return True
    except OSError:
        return False
