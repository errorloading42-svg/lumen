"""Zip the built app and wrap it in Lumen.exe (see Launcher.cs).

    python packaging/make_launcher.py     # after PyInstaller has filled build/app/Lumen

Uses the C# compiler that ships with Windows.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "build" / "app" / "Lumen"


def main() -> int:
    if not (APP / "Lumen.exe").is_file():
        print(f"{APP} is missing: run PyInstaller first")
        return 1
    payload, build = ROOT / "build" / "payload.zip", ROOT / "build" / "build.txt"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(APP.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(APP).as_posix())
    # A new id for every different build, so it is unpacked afresh.
    build.write_text(hashlib.sha256(payload.read_bytes()).hexdigest()[:16], encoding="ascii")

    compiler = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    target = ROOT / "dist" / "Lumen.exe"
    target.parent.mkdir(exist_ok=True)
    return subprocess.call([
        str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
        f"/out:{target}", f"/win32icon:{ROOT / 'assets' / 'lumen.ico'}",
        f"/resource:{payload},payload", f"/resource:{build},build",
        "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
        "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll", str(ROOT / "packaging" / "Launcher.cs"),
    ])


if __name__ == "__main__":
    sys.exit(main())
