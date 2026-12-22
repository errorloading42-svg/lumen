"""A small always-on-top player: cover, controls and the audio glow."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget

from lumen import config
from lumen.events import bus
from lumen.models import DEFAULT_PALETTE
from lumen.services.loopback import BANDS
from lumen.theme import INK, INK_DIM, ui_font
from .glass import IconButton, artwork, draw_art, label, round_window, tint

_W, _H, _RADIUS = 390, 138, 22


class MiniPlayer(QWidget):
    def __init__(self, window):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Lumen mini player")
        self.setFixedSize(_W, _H)
        self._window = window
        self._state = window.controller.state()
        self._palette = window._palette
        self._press = None
        controller = window.controller
        self.heart, self.previous, self.play, self.next, self.expand, self.close_button = (
            IconButton(icon, title, self) for icon, title in (
                ("heart", "Like track"), ("prev", "Previous track"), ("play", "Play / pause"),
                ("next", "Next track"), ("expand", "Back to the full window"),
                ("close", "Close Lumen and Spotify")))
        self.heart.clicked.connect(self._like)
        self.previous.clicked.connect(controller.previous)
        self.play.clicked.connect(controller.toggle_play)
        self.next.clicked.connect(controller.next)
        self.expand.clicked.connect(window.leave_mini)
        self.close_button.clicked.connect(window.close)
        self.play.emphasis = True
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for button in (self.heart, self.previous, self.play, self.next, self.expand, self.close_button):
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # no ring until someone tabs to it
        self.heart.setGeometry(132, 86, 32, 32)
        self.previous.setGeometry(178, 86, 32, 32)
        self.play.setGeometry(222, 83, 38, 38)
        self.next.setGeometry(272, 86, 32, 32)
        self.expand.setGeometry(_W-70, 10, 28, 28)
        self.close_button.setGeometry(_W-40, 10, 28, 28)
        bus.playbackStateChanged.connect(self._state_changed)
        bus.positionChanged.connect(self._position_changed)
        bus.colorsChanged.connect(self._colors)
        bus.artworkReady.connect(lambda _url: self.update())
        bus.savedChanged.connect(lambda *_: self._sync())
        bus.likedChanged.connect(lambda _ids: self._sync())
        self._sync()

    def _state_changed(self, state):
        self._state = state
        self._sync()

    def _position_changed(self, position):
        self._state.position_ms = position
        if self.isVisible():
            self.update()

    def _colors(self, palette):
        self._palette = palette or DEFAULT_PALETTE
        self._sync()

    def _like(self):
        track = self._state.track
        if track:
            self._window.set_liked(track, not self._window.player_bar.is_liked(track))
            self._sync()

    def _sync(self):
        state = self._state
        liked = self._window.player_bar.is_liked(state.track)
        self.heart.icon_name = "heart_filled" if liked else "heart"
        self.heart.active = liked
        self.play.icon_name = "pause" if state.is_playing else "play"
        for button in (self.heart, self.previous, self.play, self.next):
            button.accent = QColor(*self._palette.accent)
            button.setEnabled(bool(state.track))
            button.update()
        self.update()

    def showEvent(self, event):
        self._state = self._window.controller.state()
        self._palette = self._window._palette
        self._sync()
        saved = config.get_settings().get("mini_pos") or []
        point = QPoint(*saved) if len(saved) == 2 else None
        screens = QGuiApplication.screens()
        if point is None or not any(s.availableGeometry().contains(point + QPoint(_W//2, 20)) for s in screens):
            area = self._window.screen().availableGeometry()
            point = QPoint(area.right() - _W - 24, area.bottom() - _H - 24)
        self.move(point)
        super().showEvent(event)
        self.setFocus()  # otherwise the first button opens highlighted

    def hideEvent(self, event):
        position = [self.x(), self.y()]
        if position != config.get_settings().get("mini_pos"):
            config.save_settings({"mini_pos": position})
        super().hideEvent(event)

    def closeEvent(self, event):  # Alt+F4 means the same as its close button
        event.ignore()
        self._window.close()

    # Empty space drags the window.
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()

    def mouseMoveEvent(self, event):
        if (self._press is not None and self.windowHandle()
                and (event.position() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            self.windowHandle().startSystemMove()

    def mouseReleaseEvent(self, event):
        self._press = None

    def mouseDoubleClickEvent(self, event):
        self._window.leave_mini()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Space:
            self._window.controller.toggle_play()
        elif key in (Qt.Key.Key_Escape, Qt.Key.Key_M):
            self._window.leave_mini()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        palette, track = self._palette, self._state.track
        clip = QPainterPath()
        clip.addRoundedRect(r, _RADIUS, _RADIUS)
        p.fillPath(clip, QColor(16, 15, 20))
        bounce = self._window.bounce
        glow, accent = QColor(*palette.glow), QColor(*palette.accent)
        level, bands = bounce.level, bounce.bands
        p.save()
        p.setClipPath(clip)
        p.setPen(Qt.PenStyle.NoPen)
        for step in range(10, 0, -1) if bounce.glow else ():  # light round the cover, many faint layers
            spread = step * 2.4 * (.55 + .65*level)
            p.setBrush(tint(glow, int((4 + (10 - step) * 2.6) * (.25 + .75*level))))
            p.drawRoundedRect(QRectF(18, 21, 96, 96).adjusted(-spread, -spread, spread, spread),
                              12 + spread, 12 + spread)
        slot = (_W - 24) / BANDS
        for i, value in enumerate(bands if bounce.bars else ()):
            if value:
                tall = value * 30
                p.setBrush(tint(glow, 95))
                p.drawRoundedRect(QRectF(12 + i*slot + 2, _H - tall, slot - 4, tall + 4), 3, 3)
        p.restore()
        draw_art(p, artwork(track, 256), QRectF(18, 21, 96, 96), 12)
        label(p, QRectF(132, 26, _W-214, 24), track.title if track else "Not Playing",
              ui_font(15, QFont.Weight.DemiBold))
        label(p, QRectF(132, 50, _W-152, 20), track.artist if track else "Play something in Spotify",
              ui_font(12.5), INK_DIM)
        duration = self._state.duration_ms
        if duration:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint(INK, 40))
            p.drawRoundedRect(QRectF(132, 74, _W-152, 3), 1.5, 1.5)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(132, 74, (_W-152)*min(1., self._state.position_ms/duration), 3), 1.5, 1.5)
        round_window(p, self.rect(), _RADIUS)
        p.end()
