from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from lumen.theme import AMBER, clock_font
from .glass import eyebrow, label, tint


class ClockWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._accent = QColor(AMBER)
        self._compact = False
        self._stamp = ""
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        stamp = datetime.now().strftime("%Y%m%d%H%M")
        if self._stamp != stamp:
            self._stamp = stamp
            self.update()

    def set_accent(self, color):
        self._accent = QColor(color)
        self.update()

    def set_compact(self, value):
        self._compact = bool(value)
        self.update()

    def paintEvent(self, event):
        # Big outlined text is slow to draw and only changes once a minute, so keep a picture of it.
        now = datetime.now()
        ratio = self.devicePixelRatioF()
        key = (now.hour, now.minute, now.day, self.width(), self.height(), ratio, self._compact, self._accent.rgba())
        if key != getattr(self, "_face_key", None):
            self._face_key = key
            self._face = QPixmap(self.size() * ratio)
            self._face.setDevicePixelRatio(ratio)
            self._face.fill(Qt.GlobalColor.transparent)
            self._draw_face(now)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._face)
        p.end()

    def _draw_face(self, now):
        p = QPainter(self._face)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        d = min(25, max(16, h*.15))
        date = f"{now:%a %b} {now.day}"
        label(p, QRectF(0, 0, w, d), date.upper(), eyebrow(min(15, d*.57)),
              self._accent.lighter(124), Qt.AlignmentFlag.AlignCenter)
        font = clock_font(min(144 if self._compact else 196, (h-d)*.98, w*.4), QFont.Weight.Light)
        font.setStretch(82)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 95)
        ink = QColor.fromRgbF(*[(.65+v/255*.35) for v in self._accent.getRgb()[:3]])
        label(p, QRectF(0, d-5, w, h-d+5), f"{now.hour % 12 or 12}:{now.minute:02d}", font,
              tint(ink, 194), Qt.AlignmentFlag.AlignCenter)
        p.end()
