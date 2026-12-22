"""Visual tokens for the Lumen look: dark glass, warm amber light."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase

# Core surfaces
BG = QColor(5, 6, 8)
BG_SOFT = QColor(12, 13, 17)
INK = QColor(245, 243, 239)
INK_DIM = QColor(245, 243, 239, 150)
INK_FAINT = QColor(245, 243, 239, 84)

# Accent (overridden at runtime by album palette where useful)
AMBER = QColor(255, 154, 60)
AMBER_HOT = QColor(255, 206, 140)
EMBER = QColor(255, 98, 42)

# Glass
GLASS_TOP = QColor(42, 44, 54, 150)
GLASS_BOTTOM = QColor(14, 15, 20, 196)
GLASS_BORDER = QColor(255, 255, 255, 34)
GLASS_HOVER = QColor(255, 255, 255, 22)
GLASS_ACTIVE = QColor(255, 255, 255, 30)

# Typography
FONT_UI = "Segoe UI Variable Display"
FONT_TEXT = "Segoe UI Variable Text"
FONT_FALLBACK = "Segoe UI"
FONT_CLOCK = "Bahnschrift"
FONT_SERIF = "Georgia"
FONT_MONO = "Cascadia Mono"

RADIUS_PILL = 20
RADIUS_CARD = 26
RADIUS_CONTROL = 14


def ensure_fonts() -> None:
    """Seed the font database when the platform reports no families (headless Qt)."""
    try:
        if QFontDatabase.families():
            return
    except Exception:
        return
    import os
    from pathlib import Path

    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf", "SegUIVar.ttf",
                 "bahnschrift.ttf", "georgia.ttf", "georgiab.ttf", "consola.ttf"):
        path = fonts_dir / name
        if path.exists():
            try:
                QFontDatabase.addApplicationFont(str(path))
            except Exception:
                pass


def ui_font(size: float, weight: int = QFont.Weight.Normal, family: str = FONT_UI) -> QFont:
    f = QFont(family)
    f.setFamilies([family, "Segoe UI Variable", "Segoe UI"])
    f.setPixelSize(max(1, int(round(size))))
    f.setWeight(QFont.Weight(weight) if isinstance(weight, int) else weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def clock_font(size: float, weight: int = 200) -> QFont:
    f = QFont(FONT_CLOCK)
    f.setPixelSize(int(round(size)))
    try:
        f.setWeight(QFont.Weight(weight))
    except Exception:
        f.setWeight(QFont.Weight.Thin)
    f.setStretch(QFont.Stretch.Unstretched)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def serif_font(size: float, bold: bool = True) -> QFont:
    f = QFont(FONT_SERIF)
    f.setPixelSize(int(round(size)))
    f.setBold(bold)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def rgba(rgb: tuple[int, int, int], alpha: float = 1.0) -> QColor:
    a = max(0, min(255, int(round(alpha * 255))))
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), a)


def qss_slider(accent: str = "#FF9A3C") -> str:
    return f"""
    QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,0.16); border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; background: #fff; }}
    """
