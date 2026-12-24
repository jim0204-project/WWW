"""Windows 系統匣圖示。左鍵開啟網頁，右鍵選單。"""
from __future__ import annotations

import logging
import os
import webbrowser

from PIL import Image

from . import remote
from .config import APP_NAME, WEB, cfg

log = logging.getLogger("www.tray")


_icon = None


def stop() -> None:
    if _icon is not None:
        _icon.stop()


def _open(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        log.exception("open browser failed")


def run_tray(on_quit) -> None:
    import pystray

    icon_img = Image.open(WEB / "icons" / "icon-64.png")

    def open_ui(icon=None, item=None):
        _open(remote.local_url())

    def open_remote(icon, item):
        url = remote.remote_url()
        if url and remote.serve_active():
            _open(url)
        else:
            icon.notify(remote.serve_error or "Tailscale 尚未連線，無法開啟遠端網頁", APP_NAME)

    def show_qr(icon, item):
        _open(remote.local_url() + "/#/connect")

    def copy_url(icon, item):
        url = remote.remote_url()
        if url and remote.copy_to_clipboard(url):
            icon.notify(f"已複製遠端網址\n{url}", APP_NAME)
        else:
            icon.notify("Tailscale 尚未連線，沒有可複製的遠端網址", APP_NAME)

    def open_folder(icon, item, path: str | None = None):
        p = path or cfg.libraries()[0]["photo_dir"]
        if p and os.path.isdir(p):
            os.startfile(p)  # noqa: S606
        else:
            icon.notify("尚未設定照片資料夾，請先在網頁的「設定」中指定", APP_NAME)
            _open(remote.local_url() + "/#/settings")

    def quit_app(icon, item):
        icon.visible = False
        icon.stop()
        on_quit()

    def folder_items():
        """有多位使用者時，子選單列出每個人的資料夾。"""
        def opener(path: str):                     # pystray 只接受最多兩個參數的函式
            return lambda icon, item: open_folder(icon, item, path)

        return [pystray.MenuItem(x["name"], opener(x["photo_dir"])) for x in cfg.libraries()]

    def many(item) -> bool:
        return len(cfg.libraries()) > 1

    menu = pystray.Menu(
        pystray.MenuItem("打開介面", open_ui, default=True),
        pystray.MenuItem("打開遠端網頁（Tailscale）", open_remote),
        pystray.MenuItem("手機掃描連線（QR code）", show_qr),
        pystray.MenuItem("複製遠端網址", copy_url),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("開啟照片資料夾", lambda icon, item: open_folder(icon, item), visible=lambda i: not many(i)),
        pystray.MenuItem("開啟照片資料夾", pystray.Menu(folder_items), visible=many),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("結束 WWW", quit_app),
    )
    icon = pystray.Icon("www_shidiren", icon_img, f"{APP_NAME}　When · Where · Who", menu)
    global _icon
    _icon = icon
    cfg.on_change = icon.update_menu
    icon.run()
