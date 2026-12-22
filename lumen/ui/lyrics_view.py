from __future__ import annotations

from bisect import bisect_right
from math import floor

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from lumen.events import bus
from lumen.models import DEFAULT_PALETTE
from lumen.theme import INK, INK_DIM, serif_font, ui_font
from .glass import IconButton, blurred_art, draw_art, eyebrow, label, round_window, tint


class LyricsOverlay(QWidget):
    closeRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._track = self._doc = self._back = None
        self._times, self._lines = [], []
        self._palette = DEFAULT_PALETTE
        self._ms = 0
        self._index = -1
        self._scroll = 0.
        self._manual = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(340)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._frame)
        self._close = IconButton("close", "Close lyrics (Esc)", self)
        self._close.clicked.connect(self.closeRequested)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Lyrics")
        bus.artworkReady.connect(self._art_ready)

    def _frame(self, value):
        self._scroll = float(value)
        self.update()

    def _art_ready(self, url):
        if self._track and self._track.artwork_url == url:
            self._back = blurred_art(self._track)
            self.update()

    def set_track(self, track):
        old = self._track
        self._track = track
        if (getattr(old, "id", ""), getattr(old, "title", "")) != (
                getattr(track, "id", ""), getattr(track, "title", "")):
            self._ms = 0
            self.set_doc(None)
        self._back = blurred_art(track) if track else None
        self.update()

    def set_doc(self, doc):
        self._anim.stop()
        self._doc = doc
        self._lines = [line for line in (doc.lines if doc else []) if line.text.strip()]
        if doc and doc.synced:
            self._lines.sort(key=lambda line: line.time_ms)
        self._times = [line.time_ms for line in self._lines]
        self._index, self._scroll, self._manual = -1, 0., False
        self.set_position(self._ms)
        self.update()

    def set_palette(self, palette):
        self._palette = palette or DEFAULT_PALETTE
        self.update()

    def _move_to(self, index):
        self._anim.stop()
        old = self._index
        self._index = index
        dest = float(max(0, index))
        if not self.isVisible() or abs(self._scroll-dest) > 5 or old == -1:
            self._frame(dest)
            return
        self._anim.setStartValue(self._scroll)
        self._anim.setEndValue(dest)
        self._anim.start()

    def set_position(self, ms):
        self._ms = max(0, ms)
        if not self._lines or self._manual:
            return
        if self._doc.synced:
            index = bisect_right(self._times, self._ms)-1
        else:
            duration = getattr(self._track, "duration_ms", 0)
            index = min(len(self._lines)-1, self._ms*len(self._lines)//duration) if duration else 0
        if index != self._index:
            self._move_to(index)

    def wheelEvent(self, event):
        if self._doc and not self._doc.synced and self._lines:
            self._manual = True
            step = -1 if event.angleDelta().y() > 0 else 1
            self._move_to(max(0, min(len(self._lines)-1, self._index+step)))
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.closeRequested.emit()
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        # in a window, sit below the window's own buttons
        top = 72 if getattr(self.window(), "windowed", False) else 32
        self._close.setGeometry(self.width()-77, top, 40, 40)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(self.rect())
        p.fillRect(r, QColor(*self._palette.background))
        draw_art(p, self._back, r)
        gradient = QLinearGradient(0, 0, w*.68, h)
        gradient.setColorAt(0, QColor(8, 8, 12, 228))
        gradient.setColorAt(.54, QColor(12, 10, 12, 168))
        gradient.setColorAt(1, QColor(6, 6, 9, 231))
        p.fillRect(r, gradient)
        accent = QColor(*self._palette.accent).lighter(115)
        margin = max(32, (w-min(w*.8, 980))/2)
        width = max(1., w-2*margin)
        label(p, QRectF(margin, 29, width, 21), "LUMEN   /   LYRICS", eyebrow(11), accent)
        if self._track:
            label(p, QRectF(margin, 54, width, 27), self._track.title+"   ·   "+self._track.artist, ui_font(17), INK_DIM)
        if self._lines:
            flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap)
            start = max(0, floor(self._scroll)-5)
            end = min(len(self._lines), floor(self._scroll)+7)
            boxes = {}
            y = 0.
            gap = min(28, max(12, h*.029))
            for i in range(start, end):
                focus = max(0., 1-abs(self._scroll-i)) if self._index >= 0 else 0.
                px = max(18, min(34, width*.04, h*.043))*(1+focus*.55)
                font = serif_font(px, focus > .45)
                fm = QFontMetricsF(font)
                height = max(fm.height(), fm.boundingRect(QRectF(0, 0, width, 3000), flags, self._lines[i].text).height())+4
                boxes[i] = (QRectF(margin, y, width, height), font, focus)
                y += height+gap
            base = floor(self._scroll)
            center = boxes[base][0].center().y()
            if base+1 in boxes:
                center += (self._scroll-base)*(boxes[base+1][0].center().y()-center)
            p.save()
            p.setClipRect(QRectF(margin-3, 103, width+6, max(0, h-169)))
            for i, (box, font, focus) in boxes.items():
                box.translate(0, h*.49-center)
                if box.bottom() < 100 or box.top() > h-63:
                    continue
                p.setFont(font)
                if focus > .65:
                    p.setPen(tint(accent, 28))
                    p.drawText(box.translated(0, 2), flags, self._lines[i].text)
                p.setPen(tint(accent if focus > .5 else INK,
                              (77 if i < self._scroll else 113)+124*focus))
                p.drawText(box, flags, self._lines[i].text)
            p.restore()
        else:
            title = "Instrumental" if self._doc and self._doc.instrumental else "No lyrics for this one"
            label(p, QRectF(margin, h*.4, width, 90), title, serif_font(min(49, width*.075)), accent)
            label(p, QRectF(margin, h*.4+88, width, 25), getattr(self._track, "title", "") or "Start a track to see its lyrics",
                  ui_font(16), INK_DIM)
        hint = "SCROLL TO READ    ·    ESC TO CLOSE" if self._lines and not self._doc.synced else "ESC TO CLOSE"
        label(p, QRectF(margin, h-56, width, 25), hint, eyebrow(10), INK_DIM)
        radius = getattr(self.window(), "corner_radius", lambda: 0)()
        if radius:
            round_window(p, self.rect(), radius)
        p.end()
