# -*- mode: python ; coding: utf-8 -*-
# PyInstaller windowed build of the app itself, into build/app/Lumen.
# make_launcher.py then wraps that folder in the single Lumen.exe people download.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
# collect_submodules imports the package while the spec is evaluated, before pathex applies.
sys.path.insert(0, str(ROOT))

# winsdk is imported lazily and pulls its namespaces in from native code, which
# static analysis cannot follow, so the whole package is collected.
winsdk_datas, winsdk_binaries, winsdk_hidden = collect_all("winsdk")

# Qt plugins (platforms, multimedia, image formats) come from PyInstaller's PySide6 hooks.
# collect_all("PySide6") is avoided: it would drag in QtWebEngine and every other module.
hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtNetwork",
    *collect_submodules("lumen"),
    *winsdk_hidden,
]

a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    binaries=winsdk_binaries,
    datas=winsdk_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # cryptography is only an optional extra of urllib3; TLS comes from Python itself.
    excludes=["tkinter", "pytest", "PyQt5", "PyQt6", "PySide2", "cryptography", "OpenSSL", "PIL._avif"],
    noarchive=False,
)

# Lumen paints with plain widgets, in English: leave out what it never loads.
UNUSED = ("opengl32sw.dll", "qt6pdf", "qt6quick", "qt6qml", "qt6virtualkeyboard",
          "qpdf.dll", "qtvirtualkeyboardplugin", "/translations/")


def wanted(entry):
    name = entry[0].replace("\\", "/").lower()
    return not any(part in name for part in UNUSED)


a.binaries = [entry for entry in a.binaries if wanted(entry)]
a.datas = [entry for entry in a.datas if wanted(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Lumen",
    icon=str(ROOT / "assets" / "lumen.ico"),
    console=False,
    debug=False,
    strip=False,
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name="Lumen", strip=False, upx=False)
