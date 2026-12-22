"""Rounded corners from Windows itself (Windows 11).

The other way to get them is a see-through window, and a large one that keeps redrawing
makes the mouse pointer drag on many PCs. Windows 10 has no rounding of its own, so it
still gets the see-through window.
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QGuiApplication

_CORNERS, _BORDER = 33, 34  # DWMWA_WINDOW_CORNER_PREFERENCE, DWMWA_BORDER_COLOR
_SQUARE, _ROUND = 1, 2
_RIM = 0x00404650  # a faint warm edge, as 0x00BBGGRR


def native_corners() -> bool:
    return (sys.platform == "win32" and sys.getwindowsversion().build >= 22000
            and QGuiApplication.platformName() == "windows")


def round_native(window, rounded: bool) -> None:
    """Ask Windows to round (or not) this window's corners. Call once it has a native window."""
    dwm = ctypes.windll.dwmapi
    handle = ctypes.c_void_p(int(window.winId()))
    for attribute, value in ((_CORNERS, _ROUND if rounded else _SQUARE), (_BORDER, _RIM)):
        setting = ctypes.c_int(value)
        dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(setting), ctypes.sizeof(setting))
