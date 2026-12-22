from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QLineEdit, QWidget

from lumen.events import bus
from lumen.theme import AMBER, INK, INK_DIM, ui_font
from .glass import artwork, draw_art, draw_icon, eyebrow, label, paint_glass_panel, tint


class SearchOverlay(QWidget):
    queryChanged = Signal(str)
    trackChosen = Signal(object)
    menuRequested = Signal(object, object)  # track, screen position
    closed = Signal()
    opened = Signal()
    extentChanged = Signal()
    row = 50
    pill = 48

    def __init__(self, parent=None):
        super().__init__(parent)
        self._open = self._pending = False
        self._results = []
        self._recent = []  # shown while the box is empty
        self._selection = -1
        self._accent = QColor(AMBER)
        self._timer = QTimer(self, interval=250, singleShot=True)
        self._timer.timeout.connect(self._request)
        self._edit = QLineEdit(self)
        self._edit.setAccessibleName("Search Spotify")
        self._edit.setPlaceholderText("Search Spotify")
        self._edit.setFont(ui_font(15))
        self._edit.setStyleSheet("QLineEdit{background:transparent;border:0;color:#faf6f2;selection-background-color:#784e36;}")
        self._edit.installEventFilter(self)
        self._edit.textChanged.connect(self._changed)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Search Spotify")
        self._edit.hide()
        bus.artworkReady.connect(self._art_ready)

    def _art_ready(self, url):
        if self._open:
            self.update()

    def set_accent(self, color):
        self._accent = QColor(color)
        self.update()

    def is_open(self):
        return self._open

    def open(self):
        if not self._open:
            self._open = True
            self.opened.emit()
            self.extentChanged.emit()
        self.show()
        self.raise_()
        self._edit.show()
        self._edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.update()

    def close(self):
        if self._open:
            self._open = False
            self._timer.stop()
            self._edit.hide()
            self._edit.clear()
            self._results = []
            self.closed.emit()
            self.extentChanged.emit()
            self.update()
        return True

    def set_recent(self, tracks):
        self._recent = list(tracks or [])[:8]
        if self._open and not self._edit.text().strip():
            self._results, self._selection = list(self._recent), -1
            self.extentChanged.emit()
            self.update()

    def _showing_recent(self):
        return self._open and bool(self._results) and not self._edit.text().strip()

    def _top(self):
        return self.pill+15+(22 if self._showing_recent() else 0)

    def _changed(self, text):
        self._results, self._selection = [] if text.strip() else list(self._recent), -1
        self._pending = bool(text.strip())
        self._timer.stop()
        if self._open and self._pending:
            self._timer.start()
        self.extentChanged.emit()
        self.update()

    def _request(self):
        q = self._edit.text().strip()
        if q and self._open:
            self.queryChanged.emit(q)

    def set_results(self, query, tracks):
        if not self._open or query.strip() != self._edit.text().strip():
            return
        self._results = list(tracks or [])[:8]
        self._selection = 0 if self._results else -1
        self._pending = False
        self.extentChanged.emit()
        self.update()

    def results(self):
        return list(self._results)

    def preferred_height(self):
        extra = 22 if self._showing_recent() else 0
        return self.pill + (11+max(1, len(self._results))*self.row+12+extra if self._open else 0)

    def _choose(self):
        if 0 <= self._selection < len(self._results):
            self.trackChosen.emit(self._results[self._selection])
            self.close()

    def eventFilter(self, obj, event):
        if obj is self._edit and event.type() == QEvent.Type.KeyPress:
            k = event.key()
            if k == Qt.Key.Key_Escape:
                self.close()
                return True
            if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                if self._results:
                    step = 1 if k == Qt.Key.Key_Down else -1
                    start = self._selection if self._selection >= 0 or step > 0 else 0
                    self._selection = (start + step) % len(self._results)
                    self.update()
                return True
            if k in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
                self._choose()
                return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        self._edit.setGeometry(47, 0, max(10, self.width()-112), self.pill)

    def _at(self, pos):
        y = pos.y()-self._top()
        i = int(y//self.row)
        return i if y >= 0 and i < len(self._results) else -1

    def mouseMoveEvent(self, event):
        i = self._at(event.position())
        if i >= 0 and i != self._selection:
            self._selection = i
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self._open:
            row = self._at(event.position())
            if row >= 0:
                self.menuRequested.emit(self._results[row], event.globalPosition().toPoint())
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self._open:
            self.open()
        elif event.position().y() < self.pill:
            if event.position().x() > self.width()-53:
                self.close()
            else:
                self._edit.setFocus()
        elif self._at(event.position()) >= 0:
            self._selection = self._at(event.position())
            self._choose()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        paint_glass_panel(p, QRectF(0, 0, w, self.pill), 24, self._accent)
        draw_icon(p, "search", QRectF(18, 14, 20, 20), INK_DIM)
        if not self._open:
            label(p, QRectF(47, 0, w-105, self.pill), "Search Spotify", ui_font(15), INK_DIM)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tint(INK, 16))
        tag = QRectF(w-51, 12, 35, 24)
        p.drawRoundedRect(tag, 6, 6)
        label(p, tag, "ESC" if self._open else "/", ui_font(10 if self._open else 13), INK_DIM, Qt.AlignmentFlag.AlignCenter)
        if self._open:
            paint_glass_panel(p, QRectF(0, self.pill+8, w, self.height()-self.pill-8), 18, self._accent)
            if self._showing_recent():
                label(p, QRectF(18, self.pill+13, w-36, 22), "RECENT SEARCHES", eyebrow(9), INK_DIM)
            for i, track in enumerate(self._results):
                y = self._top()+i*self.row
                if i == self._selection:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(tint(self._accent, 28))
                    p.drawRoundedRect(QRectF(7, y, w-14, self.row-2), 10, 10)
                draw_art(p, artwork(track, 96), QRectF(16, y+6, 36, 36), 7)
                label(p, QRectF(64, y+3, w-142, 23), track.title, ui_font(14.5, QFont.Weight.DemiBold))
                label(p, QRectF(64, y+25, w-142, 18), track.artist_album, ui_font(12), INK_DIM)
                label(p, QRectF(w-73, y, 53, self.row), track.duration_label, ui_font(12), INK_DIM, Qt.AlignmentFlag.AlignRight)
            if not self._results:
                message = ("SEARCHING…" if self._pending else "NO RESULTS") if self._edit.text().strip() else "SEARCH BY TRACK, ARTIST OR ALBUM"
                label(p, QRectF(18, self.pill+10, w-36, self.row+9), message, eyebrow(10), INK_DIM)
        p.end()
