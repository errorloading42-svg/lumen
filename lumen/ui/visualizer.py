"""Audio bounce: a glow and spectrum in the app that move with what is playing."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from time import monotonic

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPixmap, QRadialGradient, QRegion

from lumen.services.loopback import BANDS, LoopbackMeter
from .glass import tint


_STEPS = 16
_FRAME_MS = 40  # 25 frames a second: smooth for soft light, and a fifth cheaper than 30
_BAR_STEP = 4   # bar heights are rounded to this many pixels, so each shape is drawn only once
_WINDOWS = os.name == "nt"

if _WINDOWS:
    _user32 = ctypes.WinDLL("user32")
    _user32.WindowFromPoint.argtypes, _user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def _covered(window) -> bool:
    """Whether other programs hide all of ``window``, such as a game or a browser on top of it."""
    if not _WINDOWS or QGuiApplication.platformName() != "windows":
        return False
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(int(window.winId()), ctypes.byref(rect)):
        return False
    owner = wintypes.DWORD()
    for across in (.08, .3, .5, .7, .92):
        for down in (.08, .5, .92):
            point = wintypes.POINT(int(rect.left + (rect.right - rect.left) * across),
                                   int(rect.top + (rect.bottom - rect.top) * down))
            _user32.GetWindowThreadProcessId(_user32.WindowFromPoint(point), ctypes.byref(owner))
            if owner.value == os.getpid():
                return False  # some of Lumen is still showing
    return True


class _NoAudio:
    """Stand-in where there is no screen to draw on, so nothing listens."""
    level, bands = 0.0, [0.0] * BANDS

    def start(self):
        pass

    def stop(self):
        pass


class Bounce(QObject):
    """Listens only while music is playing and the window is on screen."""

    def __init__(self, window, meter=None):
        super().__init__(window)
        self._window = window
        headless = QGuiApplication.platformName() in ("offscreen", "minimal")
        self.meter = meter or (_NoAudio() if headless else LoopbackMeter())
        self.level = 0.0
        self.bands = [0.0] * BANDS
        self.enabled = self.playing = False
        self.bars = self.glow = True  # which of the two effects are drawn
        self._halo_color = None
        self._halos = {}
        self._bar_key, self._bar_shapes = None, {}
        self._hidden, self._looked = False, 0.0
        self.timer = QTimer(self, interval=_FRAME_MS)
        self.timer.timeout.connect(self.tick)

    def set_enabled(self, enabled: bool):
        self.enabled = bool(enabled)
        self._wake()

    def set_parts(self, bars: bool, glow: bool):
        self.bars, self.glow = bool(bars), bool(glow)
        if not self.glow:
            self._window.coverflow.set_pulse(0.0)
        self.set_enabled(self.bars or self.glow)

    def set_playing(self, playing: bool):
        self.playing = bool(playing)
        self._wake()

    def shutdown(self):
        self.timer.stop()
        self.meter.stop()

    def _wake(self):
        if not self.timer.isActive() and (self.enabled and self.playing or self.level or any(self.bands)):
            self.timer.start()

    def tick(self):
        window = self._window
        shown = window.isVisible() and not window.isMinimized()
        if shown and monotonic() - self._looked >= 1.0:
            self._looked = monotonic()
            self._hidden = _covered(window)
        shown = shown and not self._hidden
        mini = getattr(window, "mini", None)
        small = bool(mini and mini.isVisible())
        visible = shown or small
        listening = self.enabled and self.playing and visible
        if listening:
            self.meter.start()
        else:
            self.meter.stop()

        def follow(now, target, fall):  # jump up with the hit, sink back gently
            value = target if target > now else now + (target - now) * fall
            return value if value > .004 else 0.0

        before = self.level, self.bands
        self.level = follow(self.level, self.meter.level if listening else 0.0, .24)
        heard = self.meter.bands if listening else [0.0] * BANDS
        self.bands = [follow(now, target, .22) for now, target in zip(self.bands, heard)]
        window.coverflow.set_pulse(self.level if self.glow else 0.0)
        if (self.level, self.bands) != before:
            if shown:
                window.update(self.region())
            if small:
                mini.update()
        if not (self.enabled and self.playing) and not self.level and not any(self.bands):
            self.timer.stop()
        else:
            self.timer.setInterval(_FRAME_MS if visible else 500)

    def _card(self) -> tuple[QPointF, float]:
        flow = self._window.coverflow
        return (QPointF(flow.x() + flow.width() / 2, flow.y() + flow.height() / 2 - 10), flow._card_width())

    def region(self) -> QRegion:
        """The parts of the window the effect can touch."""
        width, height = self._window.width(), self._window.height()
        area = QRegion()
        if self.glow:
            center, card = self._card()
            reach = int(card * 1.7)
            area = area.united(QRect(int(center.x()) - reach, int(center.y()) - reach, reach * 2, reach * 2))
        if self.bars:
            area = area.united(QRect(0, int(height * .74), width, height - int(height * .74)))
        return area

    def _halo_for(self, color: QColor, strength: int) -> QPixmap:
        """A soft disc of light. Kept at a few strengths: fading it while drawing is far slower."""
        if self._halo_color != color.rgb():
            self._halo_color, self._halos = color.rgb(), {}
        if strength not in self._halos:
            halo = QPixmap(512, 512)
            halo.fill(Qt.GlobalColor.transparent)
            gradient = QRadialGradient(256, 256, 256)
            for stop, alpha in ((0, 235), (.34, 190), (.58, 80), (.8, 22), (1, 0)):
                gradient.setColorAt(stop, tint(color, int(alpha * strength / _STEPS)))
            painter = QPainter(halo)
            painter.fillRect(halo.rect(), gradient)
            painter.end()
            self._halos[strength] = halo
        return self._halos[strength]

    def paint(self, p: QPainter, palette):
        if not self.level and not any(self.bands):
            return
        width, height = self._window.width(), self._window.height()
        glow, accent = QColor(*palette.glow), QColor(*palette.accent)
        level = self.level
        center, card = self._card()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self.glow:
            self._paint_glow(p, glow, level, center, card)
        if self.bars:
            self._paint_bars(p, glow, accent, level, width, height)
        p.restore()

    def _paint_glow(self, p, glow, level, center, card):
        # Halo swelling behind the centre card, then a tight rim of light around it.
        radius = card * (1.02 + .62 * level)
        halo = self._halo_for(glow, round(_STEPS * min(1.0, .12 + .88 * level)))
        p.drawPixmap(QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2), halo,
                     QRectF(halo.rect()))
        grow = 1 + .055 * level
        rect = QRectF(0, 0, card * grow, card * 1.18 * grow)
        rect.moveCenter(center)
        for spread, alpha in ((22, 24), (13, 45), (6, 90), (2, 150)):
            p.setBrush(tint(glow, int(alpha * level)))
            spread *= .5 + level / 2
            p.drawRoundedRect(rect.adjusted(-spread, -spread, spread, spread),
                              card * .078 + spread, card * .078 + spread)

    def _paint_bars(self, p, glow, accent, level, width, height):
        # Spectrum along the floor, bass in the middle.
        tallest = height * .19
        span = min(width * .94, 1700)
        slot = span / (BANDS * 2)
        bar = slot * .6
        wash = QLinearGradient(0, height - tallest * 1.3, 0, height)
        wash.setColorAt(0, tint(glow, 0))
        wash.setColorAt(1, tint(glow, int(95 * level)))
        p.fillRect(QRectF(0, height - tallest * 1.3, width, tallest * 1.3), wash)
        margin = int(slot * .55) + 2
        for i, value in enumerate(self.bands):
            if not value:
                continue
            tall = max(bar, value * tallest)
            shape = self._bar_shape(glow, accent, slot, bar, tallest, round(tall / _BAR_STEP) * _BAR_STEP, margin)
            top = height - 3 - round(tall / _BAR_STEP) * _BAR_STEP - margin
            for x in (width / 2 + i * slot + (slot - bar) / 2, width / 2 - (i + 1) * slot + (slot - bar) / 2):
                p.drawPixmap(QPointF(x - margin, top), shape)

    def _bar_shape(self, glow, accent, slot, bar, tallest, tall, margin) -> QPixmap:
        """One bar with its light around it, drawn once and then copied wherever it is needed."""
        ratio = self._window.devicePixelRatioF()
        key = (glow.rgb(), accent.rgb(), round(slot, 2), round(tallest, 1), ratio)
        if key != self._bar_key:
            self._bar_key, self._bar_shapes = key, {}
        if tall not in self._bar_shapes:
            shape = QPixmap(int((bar + margin * 2) * ratio) + 1, int((tall + margin * 2) * ratio) + 1)
            shape.setDevicePixelRatio(ratio)
            shape.fill(Qt.GlobalColor.transparent)
            p = QPainter(shape)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            body = QRectF(margin, margin, bar, max(bar, tall))
            strength = .35 + .65 * min(1.0, tall / tallest)
            for spread, alpha in ((slot * .55, 26), (slot * .25, 52)):
                p.setBrush(tint(glow, int(alpha * strength)))
                p.drawRoundedRect(body.adjusted(-spread, -spread, spread, spread), bar / 2 + spread, bar / 2 + spread)
            floor = margin + tall  # the colour runs from the floor up, whatever the bar's height
            fill = QLinearGradient(0, floor - tallest, 0, floor)
            fill.setColorAt(0, tint(accent, 245))
            fill.setColorAt(1, tint(glow, 130))
            p.setBrush(fill)
            p.drawRoundedRect(body, bar / 2, bar / 2)
            p.end()
            self._bar_shapes[tall] = shape
        return self._bar_shapes[tall]
