"""時地人 WWW 啟動程式（無主控台視窗）。

  .venv\\Scripts\\pythonw.exe app.pyw            啟動並常駐在系統匣
  .venv\\Scripts\\python.exe  app.pyw --no-tray  只啟動伺服器（除錯用，Ctrl+C 結束）
  --open 啟動後打開網頁　--boot 登入 Windows 時啟動　--check 定時檢查：沒有在執行才啟動
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from www.config import APP_NAME, DATA, DEV, LOG_PATH, PORT, STOPPED, ensure_dirs  # noqa: E402

MUTEX = f"Local\\WWW_ShiDiRen_{PORT}"
QUIET = "--boot" in sys.argv or "--revive" in sys.argv         # 自動啟動：不打開網頁，也不跳出視窗


def check() -> None:
    """定時檢查：沒有在執行，也不是使用者自己結束的，就另外啟動一個。"""
    k = ctypes.windll.kernel32
    k.OpenMutexW.restype = ctypes.c_void_p
    if STOPPED.exists() or k.OpenMutexW(0x100000, False, MUTEX):      # SYNCHRONIZE
        return
    subprocess.Popen([sys.executable, str(ROOT / "app.pyw"), "--revive"], cwd=str(ROOT), close_fds=True,
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)


if "--check" in sys.argv:                                      # 要在開啟記錄檔之前，才不會動到執行中的那一份
    check()
    sys.exit(0)

ensure_dirs()

# pythonw 沒有主控台：把未預期的輸出（例如當機訊息）導到 console.log，每次啟動重寫，不會越長越大
HAS_CONSOLE = sys.stderr is not None
if sys.stdout is None or sys.stderr is None:
    _f = open(DATA / "console.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stdout or _f
    sys.stderr = sys.stderr or _f

handler = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[handler] + ([logging.StreamHandler(sys.stderr)] if HAS_CONSOLE else []))
log = logging.getLogger("www.app")


def already_running() -> bool:
    """用具名 mutex 確保只有一個執行個體。"""
    ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX)
    globals()["_mutex"] = handle
    return ctypes.windll.kernel32.GetLastError() == 183     # ERROR_ALREADY_EXISTS


def wait_for_exit() -> None:
    """重新啟動：等前一個程式完全結束。"""
    if "--after" not in sys.argv:
        return
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    p = k.OpenProcess(0x100000, False, int(sys.argv[sys.argv.index("--after") + 1]))      # SYNCHRONIZE
    if p:
        k.WaitForSingleObject(ctypes.c_void_p(p), 90_000)


def port_or_next() -> bool:
    """埠號被別的程式占用時，問要不要換一個空的。"""
    from www import remote
    from www.config import cfg
    from www.lang import L

    if remote.port_free(PORT):
        return True
    new = next((p for p in range(PORT + 1, PORT + 200) if remote.port_free(p)), None)
    if DEV or QUIET or new is None:
        log.error("無法啟動：%d 埠已被其他程式使用", PORT)
        return False
    if ctypes.windll.user32.MessageBoxW(None, L(f"{PORT} 埠已被其他程式使用。\n要改用 {new} 嗎？（之後可在「設定」更改）",
                                                     f"Port {PORT} is used by another program.\nUse {new} instead? (You can change it later in Settings.)"), APP_NAME, 0x24) != 6:
        return False
    cfg.set(port=new)
    remote.on_quit = lambda: os._exit(0)
    remote.quit_soon(restart=True)
    time.sleep(10)
    return False


def main() -> int:
    wait_for_exit()
    no_tray = "--no-tray" in sys.argv
    url = f"http://127.0.0.1:{PORT}"
    if already_running():
        if not QUIET:
            webbrowser.open(url)
        return 0
    STOPPED.unlink(missing_ok=True)
    if "--revive" in sys.argv:
        log.warning("定時檢查發現程式沒有在執行，已自動啟動")

    from www import backup, db, publish, remote, syncer
    from www.config import cfg, use_lib
    from www.lang import L
    from www.scanner import scanners
    from www.server import serve_forever

    if not port_or_next():
        return 1
    backup.apply_pending()
    for lib in cfg.libraries():
        with use_lib(lib["id"]):
            db.init()
    server = serve_forever()
    t = threading.Thread(target=server.run, daemon=True, name="uvicorn")
    t.start()
    for _ in range(100):
        if server.started or not t.is_alive():
            break
        time.sleep(0.1)
    if not server.started:
        log.error("伺服器無法啟動（%d 埠可能被其他程式占用）", PORT)
        if not QUIET:
            ctypes.windll.user32.MessageBoxW(None, L(f"無法啟動：{PORT} 埠已被其他程式使用。", f"WWW cannot start: port {PORT} is used by another program."), APP_NAME, 0x10)
        return 1
    log.info("%s 已啟動：%s", APP_NAME, url)

    scanners.start_all()

    def keep_serve() -> None:
        # 開機時 Tailscale 可能還沒連上：失敗就每分鐘重試，成功後每 10 分鐘確認一次
        while True:
            try:
                ok = remote.ensure_serve()
            except Exception:  # noqa: BLE001
                log.exception("tailscale serve 檢查失敗")
                ok = False
            time.sleep(600 if ok else 60)

    if not DEV:
        threading.Thread(target=keep_serve, daemon=True, name="tailscale-serve").start()
        publish.watch()
        if cfg.get("autostart"):                               # 每次啟動都重建，被刪掉或程式搬了位置也會恢復
            threading.Thread(target=remote.set_autostart, args=(True,), daemon=True, name="autostart").start()
    threading.Thread(target=backup.loop, daemon=True, name="backup").start()
    threading.Thread(target=syncer.auto_loop, daemon=True, name="sync-auto").start()

    def shutdown() -> None:
        log.info("結束中…")
        STOPPED.touch()
        scanners.stop_all()
        server.should_exit = True

    def quit_now() -> None:
        shutdown()
        if not no_tray:
            from www import tray
            tray.stop()

    remote.on_quit = quit_now

    if "--open" in sys.argv:
        webbrowser.open(url)

    if no_tray:
        try:
            while t.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            shutdown()
    else:
        from www.tray import run_tray

        try:
            run_tray(shutdown)
        except Exception:  # noqa: BLE001
            log.exception("系統匣圖示發生錯誤，網頁服務繼續執行")
            while t.is_alive():
                time.sleep(1)
    t.join(timeout=8)
    return 0


if __name__ == "__main__":
    sys.exit(main())
