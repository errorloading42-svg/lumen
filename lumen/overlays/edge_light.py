"""Non-interactive, animated screen-edge lighting."""
from __future__ import annotations

import math
import random
import sys
import time

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

from lumen.config import get_settings
from lumen.events import bus
from lumen.models import DEFAULT_PALETTE


_SIDES = ("top", "bottom", "left", "right")
_SPARK_REACH = 12.6  # the furthest a spark's light reaches from its middle


class _EdgeStrip(QWidget):
    """One side of one screen's border.

    Four thin windows stand in for one the size of the screen. Windows redraws every pixel of a
    see-through window on every frame, and a screen-sized one makes the mouse pointer drag.
    """

    def __init__(self, screen, side, manager):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
                 Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput |
                 Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.manager = manager
        self.side = side
        self.area = screen.geometry()
        self.part = QRect()  # this strip's piece of the screen, measured from the screen's corner
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.place()
        rng = random.Random(screen.name())
        self.particles = [(rng.random(), rng.random(), rng.random()) for _ in range(50)]

    def place(self):
        width, height, deep = self.area.width(), self.area.height(), self.manager.reach()
        part = {"top": QRect(0, 0, width, deep),
                "bottom": QRect(0, height - deep, width, deep),
                "left": QRect(0, deep, deep, height - 2 * deep),
                "right": QRect(width - deep, deep, deep, height - 2 * deep)}[self.side]
        if part != self.part:
            self.part = part
            self.setGeometry(part.translated(self.area.topLeft()))

    def paintEvent(self, event):
        m = self.manager
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Draw as if on the whole screen; only the part under this strip is kept.
        p.translate(-self.part.x(), -self.part.y())
        w, h = self.area.width(), self.area.height()
        shown = QRectF(self.part)
        depth = max(2.0, m.thickness * (1 + m.energy * .3) + m.glow * .42)
        alpha = m.level * (.47 + .32 * m.energy)
        color = QColor(*m.palette.glow)
        color.setAlphaF(min(1.0, alpha))
        clear = QColor(color)
        clear.setAlpha(0)
        for rect, start, end in (
            (QRectF(0, 0, w, depth), QPointF(0, 0), QPointF(0, depth)),
            (QRectF(0, h-depth, w, depth), QPointF(0, h), QPointF(0, h-depth)),
            (QRectF(0, 0, depth, h), QPointF(0, 0), QPointF(depth, 0)),
            (QRectF(w-depth, 0, depth, h), QPointF(w, 0), QPointF(w-depth, 0)),
        ):
            gradient = QLinearGradient(start, end)
            gradient.setColorAt(0, color)
            middle = QColor(color)
            middle.setAlphaF(alpha * .32)
            gradient.setColorAt(.28, middle)
            gradient.setColorAt(1, clear)
            p.fillRect(rect, gradient)
        perimeter = 2 * (w + h)
        now = time.monotonic()
        for pos, speed, phase in self.particles:
            d = ((pos + now * (.0008 + speed * .0008)) % 1) * perimeter
            if d < w:
                x, y = d, 2 + depth * .24
            elif d < w + h:
                x, y = w - 2 - depth * .24, d - w
            elif d < 2*w + h:
                x, y = 2*w + h - d, h - 2 - depth * .24
            else:
                x, y = 2 + depth * .24, perimeter - d
            radius = 2.2 + 2 * speed
            if not shown.intersects(QRectF(x - radius*3, y - radius*3, radius*6, radius*6)):
                continue
            strength = m.level * (.3 + .45 * (.5 + .5 * math.sin(now*2 + phase*6.28)))
            spark = QColor(*m.palette.accent)
            spark.setAlphaF(min(1., strength))
            transparent = QColor(spark)
            transparent.setAlpha(0)
            gradient = QRadialGradient(QPointF(x, y), radius * 3)
            gradient.setColorAt(0, spark)
            gradient.setColorAt(1, transparent)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(gradient)
            p.drawEllipse(QPointF(x, y), radius*3, radius*3)
        p.end()


class EdgeLightManager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.windows = []
        self.palette = DEFAULT_PALETTE
        self.energy = 0.0
        self.level = 0.0
        self.playing = False
        self.enabled = False
        self.always_on = False
        self.thickness = 18
        self.glow = 75
        self._last_tick = time.monotonic()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        bus.colorsChanged.connect(self._colors)
        bus.energyChanged.connect(self._energy)
        bus.playbackStateChanged.connect(self._state)
        bus.settingsChanged.connect(self.apply_settings)
        app = QGuiApplication.instance()
        if app:
            app.screenAdded.connect(self._screens_changed)
            app.screenRemoved.connect(self._screens_changed)
        self.apply_settings()

    def reach(self) -> int:
        """How far in from a screen's edge anything is ever drawn at these settings."""
        depth = max(2.0, self.thickness * 1.3 + self.glow * .42)  # the loudest moment
        return math.ceil(max(depth, 2 + depth * .24 + _SPARK_REACH)) + 1

    def _screens_changed(self, *_):
        self._rebuild()

    def _rebuild(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.windows = []
        if self.enabled:
            for screen in QGuiApplication.screens():
                for side in _SIDES:
                    window = _EdgeStrip(screen, side, self)
                    self.windows.append(window)
                    if self.level > .01 or self.playing or self.always_on:
                        window.show()

    def apply_settings(self, *_):
        settings = get_settings()
        enabled = bool(settings.get("edge_light", True))
        self.thickness = max(8, min(40, int(settings.get("edge_thickness", 18))))
        self.glow = max(0, min(100, int(settings.get("edge_glow", 75))))
        self.always_on = bool(settings.get("edge_always_on", False))
        changed = enabled != self.enabled
        self.enabled = enabled
        if changed:
            self._rebuild()
        else:
            for window in self.windows:
                window.place()  # a thicker or brighter edge needs wider strips
        if self.enabled:
            self.timer.start()
        else:
            self.timer.stop()
            self.level = 0

    def _colors(self, palette):
        self.palette = palette or DEFAULT_PALETTE
        for window in self.windows:
            window.update()

    def _energy(self, value):
        self.energy = max(0., min(1., float(value)))

    def _state(self, state):
        self.playing = bool(getattr(state, "is_playing", False))
        if self.enabled:
            self.timer.start()

    def _tick(self):
        now = time.monotonic()
        elapsed = max(0., min(1., now - self._last_tick))
        self._last_tick = now
        target = 1.0 if self.playing or self.always_on else 0.0
        step = elapsed / .7
        self.level = min(target, self.level + step) if target else max(0., self.level - step)
        if target and self.level > .01:
            for window in self.windows:
                if not window.isVisible():
                    window.show()
        if not target and self.level < .015:
            self.level = 0
            for window in self.windows:
                window.hide()
            self.timer.stop()
        else:
            for window in self.windows:
                window.update()

    def shutdown(self):
        self.timer.stop()
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.windows.clear()
