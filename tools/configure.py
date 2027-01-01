"""安裝檔最後一步：寫入埠號與遠端設定、建立捷徑。也可以自己執行來改設定。

  .venv\\Scripts\\python.exe tools\\configure.py --port 8088 --remote 1 --desktop 1 --autostart 1
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from www import remote  # noqa: E402
from www.config import ROOT, cfg, ensure_dirs  # noqa: E402


def main() -> int:
    a = argparse.ArgumentParser()
    for n in ("port", "remote", "desktop", "autostart"):
        a.add_argument(f"--{n}", type=int)
    a.add_argument("--lang", choices=("zh", "en"))
    o = a.parse_args()
    en = os.environ.get("WWW_LANG") == "en"
    ensure_dirs()
    kw = {}
    if o.port:
        if not 1024 <= o.port <= 65535:
            print("The port must be between 1024 and 65535" if en else "埠號要在 1024 到 65535 之間")
            return 1
        kw["port"] = o.port
    if o.remote is not None:
        kw["remote_enabled"] = bool(o.remote)
    if o.lang:
        kw["lang"] = o.lang
    cfg.set(**kw)
    ok = remote.make_shortcut(str(ROOT / "時地人 WWW.lnk"), "--open")
    if o.desktop:
        import ctypes
        buf = ctypes.create_unicode_buffer(300)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)      # 桌面（可能在 OneDrive 裡）
        ok &= remote.make_shortcut(os.path.join(buf.value, "時地人 WWW.lnk"), "--open")
    if o.autostart is not None:
        ok &= remote.set_autostart(bool(o.autostart))
    if en:
        print("Settings saved" if ok else "Settings saved, but a shortcut could not be created")
    else:
        print("設定完成" if ok else "設定已儲存，但有捷徑沒有建立成功")
    return 0


if __name__ == "__main__":
    sys.exit(main())
