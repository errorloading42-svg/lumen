"""Lumen's desktop canvas and its glass controls."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication

from lumen.theme import ensure_fonts


def ensure_canvas_fonts():
    """The Windows offscreen plugin can start without enumerating any system fonts."""
    if QGuiApplication.instance() is None:
        return
    ensure_fonts()
    if os.name != "nt" or QFontDatabase.families():
        return
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("segoeui.ttf", "segoeuil.ttf", "seguisb.ttf", "segoeuib.ttf",
                 "SegUIVar.ttf", "bahnschrift.ttf", "georgia.ttf", "georgiab.ttf"):
        file = fonts / name
        if file.is_file():
            QFontDatabase.addApplicationFont(str(file))
    QFont.insertSubstitution("Segoe UI Variable Display", "Segoe UI")
    QFont.insertSubstitution("Segoe UI Variable Text", "Segoe UI")


ensure_canvas_fonts()
