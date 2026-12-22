"""Circular, pointer-driven album carousel."""
from __future__ import annotations

from math import ceil, copysign, floor

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient, QTransform
from PySide6.QtWidgets import QWidget

from lumen.events import bus
from lumen.theme import AMBER, INK, INK_DIM, ui_font
from .glass import artwork, draw_art, eyebrow, label, paint_glass_panel, tint


class Coverflow(QWidget):
    albumSelected = Signal(object)
    albumActivated = Signal(object)
    shelfChosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._albums = []
        self._pos = 0.
        self._target = 0
        self._settled = None
        self._pressed = None
        self._dragged = False
        self._hits = []
        self._accent = QColor(AMBER)
        self._pulse = 0.  # 0..1 from the audio bounce
        self._tabs, self._shelf, self._tab_hits = [], "", []
        self.empty_text = "Loading your library"
        self._layers = self._layers_key = None
        self._art_version = 0
        self._anim = QPropertyAnimation(self, b"slide", self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._settle)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Albums")
        self.setToolTip("Scroll to browse · double-click to play")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        bus.artworkReady.connect(self._art_ready)

    def _art_ready(self, url):
        if any(a.artwork_url == url for a in self._albums):
            self._art_version += 1
            self.update()

    def set_accent(self, color):
        self._accent = QColor(color)
        self.update()

    def set_tabs(self, tabs, current):
        """Switches under the cards, as (key, label) pairs; none when there is only one shelf."""
        tabs = list(tabs)
        if (tabs, current) != (self._tabs, self._shelf):
            self._tabs, self._shelf = tabs, current
            self._tab_hits = []
            self.update()

    def set_pulse(self, value):
        if abs(value - self._pulse) > .004 or (not value and self._pulse):
            self._pulse = value
            self.update()

    def set_albums(self, albums):
        prior = self.current_album()
        self._anim.stop()
        self._albums = list(albums or [])
        idx = next((i for i, a in enumerate(self._albums) if prior and a.id == prior.id), 0)
        self._target = idx
        self._set_pos(idx)
        self._settle()

    def albums(self):
        return list(self._albums)

    def current_album(self):
        return self._albums[self._target % len(self._albums)] if self._albums else None

    def set_current_album(self, album_id_or_title):
        name = str(album_id_or_title or "").casefold()
        if not name:
            return
        for i, a in enumerate(self._albums):
            if name in (a.id.casefold(), a.title.casefold()):
                count = len(self._albums)
                self._go(i + count * round((self._pos-i)/count))
                return

    def _set_pos(self, value):
        self._pos = float(value)
        self.update()

    # Not "pos": that is the widget's own screen position, and animating it dragged the shelf into a corner.
    slide = Property(float, lambda self: self._pos, _set_pos)

    def _settle(self):
        if self._albums:
            self._target %= len(self._albums)
            self._set_pos(self._target)
            album = self.current_album()
            if album.id != self._settled:
                self._settled = album.id
                self.albumSelected.emit(album)

    def _go(self, target):
        if not self._albums:
            return
        self._anim.stop()
        self._target = int(target)
        if abs(self._pos-self._target) < .001 or not self.isVisible():
            self._settle()
        else:
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(float(target))
            self._anim.start()

    def step(self, delta):
        if len(self._albums) > 1:
            self._go(self._target + int(delta))

    def _card_width(self):
        return max(42., min(312., self.height()*.72, self.width()*.34))

    def paintEvent(self, event):
        p = QPainter(self)
        resting = abs(self._pos - round(self._pos)) < .001
        if self._albums and self._pulse and resting:
            # Bouncing: reuse the drawn cards and only scale the middle one.
            under, face, rect = self._resting_layers()
            p.drawPixmap(0, 0, under)
            grow = 1 + .055*self._pulse
            target = QRectF(0, 0, rect.width()*grow, rect.height()*grow)
            target.moveCenter(rect.center())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(target, face, QRectF(face.rect()))
        else:
            self._hits = []
            self._draw(p)
        p.end()

    def _resting_layers(self):
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, round(self._pos), self._accent.rgba(), self._art_version,
               self._shelf, tuple(self._tabs), tuple((a.id, a.title, a.caption) for a in self._albums))
        if key != self._layers_key:
            card = self._card_width()
            rect = QRectF(0, 0, card, card*1.18)
            rect.moveCenter(QPointF(self.width()/2, self.height()/2 - 10))
            under = QPixmap(self.size()*ratio)
            face = QPixmap((rect.size()*1.055*ratio).toSize())
            self._hits = []
            for surface, part in ((under, "under"), (face, "face")):
                surface.setDevicePixelRatio(ratio)
                surface.fill(Qt.GlobalColor.transparent)
                painter = QPainter(surface)
                if part == "face":  # drawn at full bounce size, so scaling only ever shrinks it
                    painter.scale(1.055, 1.055)
                    painter.translate(-rect.topLeft())
                self._draw(painter, part)
                painter.end()
            self._layers, self._layers_key = (under, face, rect), key
        return self._layers

    def _draw(self, p, part="all"):
        """Paint the shelf: everything, everything but the middle card, or that card alone."""
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self._albums)
        h, w = self.height(), self.width()
        if not n:
            label(p, self.rect(), self.empty_text, ui_font(19), INK_DIM, Qt.AlignmentFlag.AlignCenter)
            self._draw_tabs(p, "")
            return
        card = self._card_width()
        ch = card*1.18
        cx, cy = w/2, h/2-10
        floor_rect = QRectF(cx-card*1.35, cy+ch*.31, card*2.7, ch*.34)
        if part == "face":
            floor_rect = QRectF()
        p.save()
        p.translate(floor_rect.center())
        p.scale(floor_rect.width()/2, floor_rect.height()/2)
        shade = QRadialGradient(0, 0, 1)
        shade.setColorAt(0, tint(self._accent, 33))
        shade.setColorAt(.54, QColor(0, 0, 0, 71))
        shade.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shade)
        p.drawEllipse(QRectF(-1, -1, 2, 2))
        p.restore()
        indices = sorted(range(floor(self._pos)-3, ceil(self._pos)+4), key=lambda j: abs(j-self._pos))
        visible = {}
        for j in indices:
            if abs(j-self._pos) <= 2.6:
                visible.setdefault(j % n, j)
        for idx, j in reversed(list(visible.items())):
            a = self._albums[idx]
            d, dist = j-self._pos, abs(j-self._pos)
            if (part == "face" and dist > .5) or (part == "under" and dist < .5):
                continue
            s = 1/(1+.27*dist)
            if part == "all":
                s *= 1 + .055*self._pulse*max(0., 1-dist)
            fw = card*s/(1+.16*dist)
            fh = ch*s
            shift = copysign(card*(.66*min(dist, 1)+.48*max(0., min(dist-1, 1))+.33*max(0., dist-2)), d)
            left, top = cx+shift-fw/2, cy+min(dist, 2)*5-fh/2
            skew = min(dist, 1)*ch*.045
            quad = QPolygonF([QPointF(left, top+(skew if d<0 else 0)),
                              QPointF(left+fw, top+(skew if d>0 else 0)),
                              QPointF(left+fw, top+fh-(skew if d>0 else 0)),
                              QPointF(left, top+fh-(skew if d<0 else 0))])
            src = QPolygonF([QPointF(0, 0), QPointF(card, 0), QPointF(card, ch), QPointF(0, ch)])
            transform = QTransform()
            if not QTransform.quadToQuad(src, quad, transform):
                continue
            p.save()
            p.setTransform(transform, True)
            r = QRectF(0, 0, card, ch)
            rad = card*.078
            paint_glass_panel(p, r, rad, self._accent)
            pad = max(4, card*.026)
            art = QRectF(pad, pad, card-pad*2, card-pad*2)
            draw_art(p, artwork(a, 512), art, rad*.74)
            mid = card + (ch-card)*.37
            title_font = ui_font(card*.069, QFont.Weight.DemiBold)
            label(p, QRectF(pad*2, mid-card*.054, card-pad*4, card*.11), a.title,
                  title_font, INK, Qt.AlignmentFlag.AlignCenter)
            label(p, QRectF(pad, mid+card*.032, card-pad*2, card*.085), a.caption,
                  ui_font(card*.045), INK_DIM, Qt.AlignmentFlag.AlignCenter)
            p.setPen(QPen(tint(self._accent, max(0, 85-90*dist)), 1.1))
            p.setBrush(QColor(4, 5, 8, min(123, int(dist*52))))
            p.drawRoundedRect(r.adjusted(.6, .6, -.6, -.6), rad, rad)
            p.restore()
            self._hits.append((quad, j))
        if h > 180 and part != "face":
            album = self.current_album()
            counter = f"{self._target % n+1:02d}   /   {n:02d}"
            if self._tabs:
                self._draw_tabs(p, counter)
            else:
                text = f"{counter}     ·     {'YOUR ARTISTS' if album.source == 'artist' else album.artist.upper()}"
                label(p, QRectF(0, h-21, w, 19), text, eyebrow(9), tint(INK, 150), Qt.AlignmentFlag.AlignCenter)

    def _draw_tabs(self, p, counter):
        self._tab_hits = []
        if not self._tabs:
            return
        w, h, segment = self.width(), self.height(), 112
        left, top = w/2 - segment*len(self._tabs)/2, h - 25
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(10, 10, 14, 150))
        p.drawRoundedRect(QRectF(left-3, top, segment*len(self._tabs)+6, 24), 12, 12)
        for i, (key, title) in enumerate(self._tabs):
            box = QRectF(left+i*segment, top+2.5, segment, 19)
            current = key == self._shelf
            if current:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tint(self._accent, 58))
                p.drawRoundedRect(box, 9.5, 9.5)
            label(p, box, title, eyebrow(9), INK if current else tint(INK, 130), Qt.AlignmentFlag.AlignCenter)
            self._tab_hits.append((box, key))
        label(p, QRectF(left+segment*len(self._tabs)+14, top+2.5, 90, 19), counter, eyebrow(9), tint(INK, 120))

    def wheelEvent(self, event):
        delta = event.angleDelta()
        value = delta.y() or delta.x()
        if value:
            self.step(-1 if value > 0 else 1)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            key = next((key for box, key in self._tab_hits if box.contains(event.position())), "")
            if key:
                self.shelfChosen.emit(key)
                return
            self._anim.stop()
            self._pressed = event.position().x(), self._pos
            self._dragged = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._pressed and len(self._albums) > 1:
            dx = event.position().x()-self._pressed[0]
            if abs(dx) > 5 or self._dragged:
                self._dragged = True
                self._set_pos(self._pressed[1]-dx/(self._card_width()*.67))

    def mouseReleaseEvent(self, event):
        if self._pressed is None:
            return
        self._pressed = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if self._dragged:
            self._go(round(self._pos))
            return
        hit = next((j for poly, j in reversed(self._hits)
                    if poly.containsPoint(event.position(), Qt.FillRule.OddEvenFill)), None)
        if hit is not None and hit == self._target and self.current_album():
            self.albumSelected.emit(self.current_album())
        self._go(hit if hit is not None else round(self._pos))

    def mouseDoubleClickEvent(self, event):
        if self.current_album() and any(j == self._target and poly.containsPoint(
                event.position(), Qt.FillRule.OddEvenFill) for poly, j in self._hits):
            self.albumActivated.emit(self.current_album())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self.current_album():
            self.albumActivated.emit(self.current_album())
        else:
            super().keyPressEvent(event)
