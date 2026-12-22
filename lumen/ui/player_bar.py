from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from lumen import config
from lumen.events import bus
from lumen.models import PlaybackState, ms_to_clock
from lumen.theme import AMBER, INK, INK_DIM, ui_font
from .glass import IconButton, artwork, draw_art, label, paint_glass_panel, paint_shadow, tint


class PlayerBar(QWidget):
    playPauseClicked = Signal()
    nextClicked = Signal()
    prevClicked = Signal()
    shuffleToggled = Signal(bool)
    repeatClicked = Signal()
    seekRequested = Signal(int)
    volumeChanged = Signal(int)
    heartClicked = Signal()
    heartWanted = Signal(object, bool)  # track, whether it should be liked
    devicesClicked = Signal()
    searchClicked = Signal()
    lyricsClicked = Signal()
    queueClicked = Signal()
    dotsClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = PlaybackState()
        self._accent = QColor(AMBER)
        self._ms, self._volume = 0, 70
        self._unmuted = 70
        self._liked = set(config.get("liked") or [])
        self._saved = {}      # track id -> in Spotify's Liked Songs
        self._device = ""     # set while another device has the music
        self._drag = self._hover = ""
        self._buttons = {}
        defs = (("shuffle", "Shuffle", lambda: self.shuffleToggled.emit(not self._state.shuffle)),
                ("prev", "Previous track", self.prevClicked.emit), ("play", "Play / pause", self.playPauseClicked.emit),
                ("next", "Next track", self.nextClicked.emit), ("repeat", "Repeat", self.repeatClicked.emit),
                ("heart", "Like track", self._toggle_heart), ("search", "Search", self.searchClicked.emit),
                ("lyrics", "Lyrics", self.lyricsClicked.emit), ("queue", "Queue", self.queueClicked.emit),
                ("dots", "Settings", self.dotsClicked.emit), ("volume", "Mute / unmute", self._mute),
                ("devices", "Play on another device", self.devicesClicked.emit))
        for key, title, callback in defs:
            b = IconButton(key, title, self)
            b.clicked.connect(callback)
            self._buttons[key] = b
        self._buttons["play"].emphasis = True
        self._meta = self._seek = self._vol = QRectF()
        self.setMouseTracking(True)
        self.setAccessibleName("Playback controls")
        bus.artworkReady.connect(self._art_ready)
        bus.likedChanged.connect(self._set_liked)
        bus.savedChanged.connect(self._set_saved)
        self.set_state(self._state)

    def _set_liked(self, ids):
        self._liked = set(ids or [])
        self._sync_buttons()

    def _set_saved(self, track_id, saved):
        self._saved[track_id] = bool(saved)
        self._sync_buttons()

    def is_liked(self, track):
        return bool(track and self._saved.get(track.id, track.id in self._liked))

    def set_device(self, name):
        if name != self._device:
            self._device = name
            self.update()

    def button(self, key):
        return self._buttons[key]

    def _toggle_heart(self):
        track = self._state.track
        if track:
            self.heartWanted.emit(track, not self.is_liked(track))

    def toggle_local(self, key):
        """A like kept inside Lumen, for songs Spotify cannot store."""
        ordered = list(config.get("liked") or [])
        if key in ordered:
            ordered = [v for v in ordered if v != key]
        else:
            ordered.append(key)
        config.save_settings({"liked": ordered})
        bus.likedChanged.emit(ordered)
        self.heartClicked.emit()

    def _mute(self):
        if self._volume:
            self._unmuted = self._volume
            volume = 0
        else:
            volume = self._unmuted or 70
        self._volume = volume
        self.volumeChanged.emit(volume)
        self.update()

    def set_accent(self, color):
        self._accent = QColor(color)
        self._sync_buttons()
        self.update()

    def _art_ready(self, url):
        if self._state.track and self._state.track.artwork_url == url:
            self.refresh_art()

    def refresh_art(self):
        self.update()

    def set_state(self, state):
        self._state = state or PlaybackState()
        if self._drag != "seek":
            self._ms = self._state.position_ms
        if self._drag != "volume":
            self._volume = self._state.volume
            if self._volume:
                self._unmuted = self._volume
        self._sync_buttons()
        self.update()

    def set_position(self, ms):
        if self._drag != "seek" and ms != self._ms:  # paused: nothing to redraw
            self._ms = ms
            self.update()

    def _sync_buttons(self):
        s, buttons = self._state, self._buttons
        liked = self.is_liked(s.track)
        buttons["shuffle"].active = s.shuffle
        buttons["repeat"].active = s.repeat != "off"
        buttons["repeat"].icon_name = "repeat_one" if s.repeat == "one" else "repeat"
        buttons["heart"].icon_name = "heart_filled" if liked else "heart"
        buttons["heart"].active = liked
        buttons["play"].icon_name = "pause" if s.is_playing else "play"
        buttons["volume"].setEnabled(s.can_volume)
        buttons["volume"].setToolTip("Mute / unmute" if s.can_volume else "Play something in Spotify to set its volume")
        for key, b in buttons.items():
            b.accent = self._accent
            if key == "devices":
                b.active = bool(self._device)
            if key in ("shuffle", "repeat", "heart", "play", "next", "prev"):
                b.setEnabled(bool(s.track) and (key != "next" or s.can_next) and (key != "prev" or s.can_prev))
            b.update()

    def resizeEvent(self, event):
        w, h = self.width(), self.height()
        step = 35 if w >= 810 else (29 if w >= 570 else 25)
        y = h//2
        left, right = 14, w-14
        for k in ("shuffle", "prev", "play", "next", "repeat"):
            b = self._buttons[k]
            visible = w >= 490 or k not in ("shuffle", "repeat")
            b.setVisible(visible)
            if visible:
                side = step+2 if k == "play" else step-2
                b.setGeometry(left, y-side//2, side, side)
                left += side+3
        vol_width = 65 if w >= 840 else (41 if w >= 690 else 0)
        self._vol = QRectF(right-vol_width, y-13, vol_width, 26)
        right -= vol_width+(4 if vol_width else 0)
        for k in ("volume", "devices", "dots", "queue", "lyrics", "search", "heart"):
            b = self._buttons[k]
            visible = ((k != "dots" or w >= 790) and (k not in ("heart", "volume") or w >= 540)
                       and (k != "queue" or w >= 400) and (k != "devices" or w >= 690))
            b.setVisible(visible)
            if visible:
                right -= step
                b.setGeometry(right, y-step//2, step, step)
        self._meta = QRectF(left+10, y-26, max(0, right-left-20), 45)
        self._seek = QRectF(self._meta.left(), y+17, self._meta.width(), 16)

    def _control(self, pos):
        if self._seek.contains(pos) and self._state.track and self._duration():
            return "seek"
        return "volume" if self._vol.contains(pos) and self._state.can_volume else ""

    def _duration(self):
        return self._state.duration_ms or getattr(self._state.track, "duration_ms", 0)

    def _adjust(self, pos, commit):
        rect = self._seek if self._drag == "seek" else self._vol
        fraction = min(1., max(0., (pos.x()-rect.x())/max(1, rect.width())))
        if self._drag == "seek":
            self._ms = round(fraction*self._duration())
            if commit:
                self.seekRequested.emit(self._ms)
        elif self._drag == "volume":
            self._volume = round(fraction*100)
            if commit:
                self.volumeChanged.emit(self._volume)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = self._control(event.position())
            if self._drag:
                self._adjust(event.position(), False)

    def mouseMoveEvent(self, event):
        hover = self._control(event.position())
        changed, self._hover = hover != self._hover, hover
        if self._drag:
            self._adjust(event.position(), False)
        self.setCursor(Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor)
        if changed or self._drag:
            self.update()

    def leaveEvent(self, event):
        self._hover = ""
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag:
            self._adjust(event.position(), True)
        self._drag = ""

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shell = QRectF(self.rect()).adjusted(2, 2, -2, -4)
        paint_shadow(p, shell, 26)
        paint_glass_panel(p, shell, 26, self._accent)
        t, r = self._state.track, self._meta
        icon_size = 40 if r.width() >= 136 else 0
        if icon_size:
            draw_art(p, artwork(t, 96), QRectF(r.x(), r.y()+1, icon_size, icon_size), 8)
        tx = r.x()+icon_size+(10 if icon_size else 0)
        tw = max(0., r.right()-tx)
        label(p, QRectF(tx, r.y(), tw, 23), t.title if t else "Not Playing", ui_font(15, QFont.Weight.DemiBold))
        info = t.artist_album if t else "Play something in Spotify"
        if self._device:
            info = f"Playing on {self._device}  ·  {info}"
        if self._hover == "seek" or self._drag == "seek":
            info = f"{ms_to_clock(self._ms)}  /  {ms_to_clock(self._duration())}"
        label(p, QRectF(tx, r.y()+22, tw, 19), info, ui_font(12.5), INK_DIM)
        p.setPen(Qt.PenStyle.NoPen)
        for rect, frac, name in ((self._seek, self._ms/max(1, self._duration()), "seek"),
                                  (self._vol, self._volume/100 if self._state.can_volume else 0, "volume")):
            if rect.width() < 1:
                continue
            y = rect.center().y()
            fill = rect.width()*min(1., max(0., frac))
            p.setBrush(tint(INK, 48))
            p.drawRoundedRect(QRectF(rect.x(), y-1.5, rect.width(), 3), 1.5, 1.5)
            p.setBrush(self._accent if name == "seek" else INK_DIM)
            p.drawRoundedRect(QRectF(rect.x(), y-1.5, fill, 3), 1.5, 1.5)
            if self._hover == name or self._drag == name:
                p.drawEllipse(QPointF(rect.x()+fill, y), 3.5, 3.5)
        p.end()
