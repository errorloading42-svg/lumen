"""The opening animation: the rings draw themselves, then light opens onto the app.

A layer over the whole window, so nothing underneath has to move. It lasts about a
second and a click skips it.
"""
from __future__ import annotations

from math import hypot

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .glass import INK, eyebrow, label, tint

DURATION = 950
_EDGE = 130  # how soft the opening circle is, in pixels
_DARK = QColor(13, 14, 19)
_RING_IN = QEasingCurve(QEasingCurve.Type.OutCubic)
_OPEN = QEasingCurve(QEasingCurve.Type.InOutCubic)


def _span(t: float, start: float, end: float) -> float:
    return max(0., min(1., (t - start) / (end - start)))


class Intro(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.progress = 0.
        self.accent = QColor(241, 178, 120)
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(DURATION)
        self._motion.setStartValue(0.)
        self._motion.setEndValue(1.)
        self._motion.valueChanged.connect(self.seek)
        self._motion.finished.connect(self.hide)
        # A beat before moving: the app is still starting and would swallow the first frames.
        self._wait = QTimer(self, interval=120, singleShot=True)
        self._wait.timeout.connect(self._motion.start)
        self.hide()

    def play(self, accent: QColor) -> None:
        self._motion.stop()
        self.accent, self.progress = QColor(accent), 0.
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._wait.start()

    def skip(self) -> None:
        self._wait.stop()
        self._motion.stop()
        self.hide()

    def seek(self, progress) -> None:
        self.progress = float(progress)
        self.update()

    def mousePressEvent(self, event):
        self.skip()

    def paintEvent(self, event):
        t = self.progress
        opening = _OPEN.valueForProgress(_span(t, .36, 1.))
        w, h = self.width(), self.height()
        centre = QPointF(w / 2, h / 2)
        hole = opening * (hypot(w, h) / 2 + 20)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Filled as a shape so the window keeps its smooth rounded corners.
        shape, radius = QPainterPath(), self.parentWidget().corner_radius()
        shape.addRoundedRect(QRectF(self.rect()), radius, radius)

        if hole <= 0:
            p.fillPath(shape, _DARK)
        else:
            outer = hole + _EDGE
            cover = QRadialGradient(centre, outer)
            cover.setColorAt(0, tint(_DARK, 0))
            cover.setColorAt(max(0., (hole - _EDGE * .4) / outer), tint(_DARK, 0))
            cover.setColorAt(1, _DARK)
            p.fillPath(shape, cover)
            light = QRadialGradient(centre, outer)
            strength = int(105 * (1 - opening))
            light.setColorAt(max(0., (hole - _EDGE * .7) / outer), tint(self.accent, 0))
            light.setColorAt(hole / outer, tint(self.accent, strength))
            light.setColorAt(1, tint(self.accent, 0))
            p.fillPath(shape, light)

        fade = 1 - _span(t, .42, .72)
        if fade > 0:
            self._paint_mark(p, centre, t, fade)
        p.end()

    def _paint_mark(self, p: QPainter, centre: QPointF, t: float, fade: float) -> None:
        """The three rings from the header, large, and the name under them."""
        scale = 4.2 * (1 + .25 * _span(t, .36, .72))
        glow = QRadialGradient(centre, 76 * scale / 4)
        glow.setColorAt(0, tint(self.accent, int(70 * fade * _span(t, 0., .3))))
        glow.setColorAt(1, tint(self.accent, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(centre, 76 * scale / 4, 76 * scale / 4)

        p.setBrush(Qt.BrushStyle.NoBrush)
        left, top = centre.x() - 11 * scale, centre.y() - 11 * scale
        for i in range(3):
            drawn = _RING_IN.valueForProgress(_span(t, i * .07, i * .07 + .3))
            if drawn <= 0:
                continue
            pen = QPen(tint(self.accent, int(235 * fade)), 1.1 * scale)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            ring = QRectF(left + i * 3 * scale, top + i * 2 * scale, (22 - i * 4) * scale, (22 - i * 4) * scale)
            p.drawArc(ring, 90 * 16, -int(360 * 16 * drawn))

        p.setOpacity(fade * _span(t, .12, .34))
        label(p, QRectF(centre.x() - 150, centre.y() + 14 * scale, 300, 30), "LUMEN", eyebrow(17), INK,
              Qt.AlignmentFlag.AlignCenter)
        p.setOpacity(1.)
