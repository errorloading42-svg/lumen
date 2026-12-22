from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from lumen.events import bus
from lumen.theme import AMBER, INK, INK_DIM, ui_font
from .glass import artwork, draw_art, draw_icon, label, paint_glass_panel, tint


class QueuePanel(QWidget):
    trackActivated = Signal(object)
    menuRequested = Signal(object, object)  # track, screen position
    header = 70
    row = 59

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tracks, self._index = [], -1
        self._source = "Up next in Lumen"
        self.title, self.collapsible = "Continue Playing", True
        self.empty_text = "Your queue is empty"
        self._accent = QColor(AMBER)
        self._offset = self._goal = 0.
        self._hover = self._pressed = -1
        self._collapsed = False
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(155)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setMouseTracking(True)
        self.setAccessibleName("Continue Playing")
        bus.artworkReady.connect(self._refresh)

    def _refresh(self, url):
        self.update()

    def _set_offset(self, value):
        self._offset = float(value)
        self.update()

    offset = Property(float, lambda self: self._offset, _set_offset)

    def _max_scroll(self):
        return max(0, len(self._tracks)*self.row - max(0, self.height()-self.header))

    def _scroll(self, dest, animate=False):
        self._anim.stop()
        self._goal = max(0., min(dest, self._max_scroll()))
        if animate:
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(self._goal)
            self._anim.start()
        else:
            self._set_offset(self._goal)

    def set_tracks(self, tracks, active_index=-1):
        old = self._tracks
        self._tracks = list(tracks or [])
        self._index = active_index if 0 <= active_index < len(self._tracks) else -1
        if len(old) != len(self._tracks) or (old and self._tracks and old[0].id != self._tracks[0].id):
            self._scroll(0)
        if self._index >= 0:
            y = self._index*self.row
            viewport = max(self.row, self.height()-self.header)
            if y < self._goal or y+self.row > self._goal+viewport:
                self._scroll(y if y < self._goal else y+self.row-viewport)
        self._hover = -1
        self.update()

    def source_label(self):
        return self._source

    def set_source_label(self, value):
        self._source = value
        self.update()

    def set_accent(self, color):
        self._accent = QColor(color)
        self.update()

    def _at(self, pos):
        if self._collapsed or pos.y() < self.header:
            return -1
        i = int((pos.y()-self.header+self._offset)//self.row)
        return i if 0 <= i < len(self._tracks) else -1

    def mouseMoveEvent(self, event):
        hover = self._at(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor
                       if hover >= 0 or (self.collapsible and event.position().y() < self.header)
                       else Qt.CursorShape.ArrowCursor)
        if hover != self._hover:  # the mouse reports far more often than the row under it changes
            self._hover = hover
            self.update()

    def enterEvent(self, event):
        self.update()  # shows the scroll bar

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            row = self._at(event.position())
            if row >= 0:
                self.menuRequested.emit(self._tracks[row], event.globalPosition().toPoint())
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._at(event.position())
            if event.position().y() < self.header and self.collapsible:
                self._collapsed = not self._collapsed
                self.update()

    def mouseReleaseEvent(self, event):
        idx = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and idx >= 0 and idx == self._pressed:
            self.trackActivated.emit(self._tracks[idx])
        self._pressed = -1

    def wheelEvent(self, event):
        if not self._collapsed:
            self._scroll(self._goal - (event.pixelDelta().y() or event.angleDelta().y()*.68), True)
        event.accept()

    def resizeEvent(self, event):
        self._scroll(self._goal)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        item = self._tracks[max(0, self._index)] if self._tracks else None
        draw_art(p, artwork(item, 96), QRectF(7, 9, 44, 44), 10)
        label(p, QRectF(62, 7, w-85, 26), self.title, ui_font(19, QFont.Weight.DemiBold))
        label(p, QRectF(62, 33, w-70, 19), self._source, ui_font(12), INK_DIM)
        if self.collapsible:
            p.save()
            p.translate(w-15, 23)
            p.rotate(0 if self._collapsed else 90)
            draw_icon(p, "chevron", QRectF(-7, -7, 14, 14), INK_DIM)
            p.restore()
        if not self._collapsed:
            viewport = QRectF(0, self.header, w, h-self.header)
            clip = QPainterPath()
            clip.addRoundedRect(viewport, 13, 13)
            p.setClipPath(clip)
            if not self._tracks:
                label(p, viewport.adjusted(9, 0, -6, 0).adjusted(0, 0, 0, -max(0, viewport.height()-40)),
                      self.empty_text, ui_font(13), INK_DIM)
            start = int(self._offset//self.row)
            for i in range(start, min(len(self._tracks), start+int(max(0, viewport.height())/self.row)+2)):
                y = self.header+i*self.row-self._offset
                track = self._tracks[i]
                active = i == self._index
                r = QRectF(1, y+1, w-7, self.row-3)
                if active:
                    paint_glass_panel(p, r, 13, self._accent)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(self._accent)
                    p.drawRoundedRect(QRectF(2, y+18, 2.5, 21), 1.2, 1.2)
                elif i == self._hover:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(tint(INK, 20))
                    p.drawRoundedRect(r, 13, 13)
                draw_art(p, artwork(track, 96), QRectF(11, y+7, 43, 43), 8)
                label(p, QRectF(65, y+6, w-83, 23), track.title,
                      ui_font(15, QFont.Weight.DemiBold), self._accent.lighter(118) if active else INK)
                label(p, QRectF(65, y+29, w-83, 20), track.artist, ui_font(12.5), INK_DIM)
            if self.underMouse() and self._max_scroll():
                thumb = max(20, viewport.height()**2/(len(self._tracks)*self.row))
                y = self.header + self._offset/self._max_scroll()*(viewport.height()-thumb)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tint(INK, 88))
                p.drawRoundedRect(QRectF(w-3, y, 2, thumb), 1, 1)
        p.end()
