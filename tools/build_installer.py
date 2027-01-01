"""製作安裝檔 時地人安裝檔.exe（放在專案資料夾最上層，方便找）。

用 Windows 內建的 .NET Framework 編譯器（csc.exe），不必另外安裝工具。
程式碼有變動時 www/publish.py 會自動呼叫；也可手動執行：
  .venv\\Scripts\\python.exe -m tools.build_installer
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "時地人安裝檔.exe"
INFO = ROOT / "installer" / "build.json"          # 上次製作的版本；不列入內容比對
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
TOP = ("app.pyw", "start.bat", "requirements.txt", "README.md", "README.en.md", "LICENSE")
DIRS = ("www", "web", "tools", "assets")


def files() -> list[Path]:
    out = [ROOT / n for n in TOP]
    for d in DIRS:
        out += [p for p in sorted((ROOT / d).rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    return out


def version() -> str:
    return re.search(r'__version__ = "([^"]+)"', (ROOT / "www" / "__init__.py").read_text(encoding="utf-8"))[1]


def source_hash() -> str:
    h = hashlib.sha256()
    for p in files() + sorted(p for p in (ROOT / "installer").glob("*") if p != INFO):
        h.update(p.relative_to(ROOT).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def build() -> Path:
    ver = version()
    meta = json.loads((ROOT / "tools" / "assets.json").read_text(encoding="utf-8"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files():
            z.write(p, p.relative_to(ROOT).as_posix())
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "payload.zip").write_bytes(buf.getvalue())
        (t / "Version.cs").write_text(
            "using System.Reflection;\n[assembly: AssemblyTitle(\"時地人 WWW Setup\")]\n[assembly: AssemblyProduct(\"時地人 WWW\")]\n"
            f"[assembly: AssemblyVersion(\"{ver}.0\")]\n[assembly: AssemblyFileVersion(\"{ver}.0\")]\n"
            f"static class Build {{ public const string Version = \"{ver}\", Repo = \"{meta['repo']}\"; public const int Setup = {int(meta['setup'])}; }}\n", encoding="utf-8-sig")
        out = t / "setup.exe"
        r = subprocess.run([
            str(CSC), "/nologo", "/target:winexe", "/optimize+", "/codepage:65001", f"/out:{out}",
            f"/win32icon:{ROOT / 'web' / 'icons' / 'app.ico'}", f"/win32manifest:{ROOT / 'installer' / 'app.manifest'}",
            f"/resource:{t / 'payload.zip'},payload.zip", f"/resource:{ROOT / 'web' / 'icons' / 'icon-64.png'},icon.png",
            "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.IO.Compression.dll", "/r:System.Web.Extensions.dll",
            str(ROOT / "installer" / "Setup.cs"), str(t / "Version.cs")],
            capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode or not out.exists():
            raise RuntimeError("安裝檔編譯失敗：" + (r.stdout + r.stderr).decode("mbcs", "replace")[-600:])
        part = EXE.with_suffix(".part")
        part.write_bytes(out.read_bytes())
        part.replace(EXE)
    INFO.write_text(json.dumps({"version": ver, "source": source_hash(), "built": int(time.time())}, ensure_ascii=False), encoding="utf-8")
    return EXE


def build_if_changed() -> bool:
    try:
        if EXE.exists() and json.loads(INFO.read_text(encoding="utf-8"))["source"] == source_hash():
            return False
    except (OSError, ValueError, KeyError):
        pass
    build()
    return True


if __name__ == "__main__":
    p = build()
    print(f"{p}  {p.stat().st_size / 1048576:.1f} MB")
