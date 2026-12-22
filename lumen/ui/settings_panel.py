from __future__ import annotations

from PySide6.QtCore import QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from lumen import __version__, config
from lumen.events import bus
from lumen.theme import AMBER, ui_font
from .glass import IconButton, eyebrow, paint_glass_panel


class _Switch(QAbstractButton):
    def __init__(self, title, parent):
        super().__init__(parent)
        self.setFixedSize(41, 25)
        self.setCheckable(True)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(AMBER if self.isChecked() else QColor(89, 87, 91))
        p.drawRoundedRect(QRectF(1, 2, 39, 21), 10.5, 10.5)
        p.setBrush(QColor("#2a2019") if self.isChecked() else QColor("#eee8e4"))
        p.drawEllipse(QRectF(21 if self.isChecked() else 4, 5, 15, 15))
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor("#f7daba"))
            p.drawRoundedRect(QRectF(.5, 1, 40, 23), 11, 11)
        p.end()


class SettingsPanel(QWidget):
    closed = Signal()
    spotifyConnectRequested = Signal(str)
    spotifyLogoutRequested = Signal()
    sourceModeChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Lumen settings")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._switches, self._sliders, self._modes = {}, {}, {}
        self._auth = False
        self._open = False
        self.setStyleSheet("""
        QLabel{color:#f3efea;background:transparent;}
        QScrollArea,QScrollArea>QWidget>QWidget{background:transparent;border:0;}
        QScrollBar:vertical{background:transparent;width:4px;margin:0;}
        QScrollBar::handle:vertical{background:#615953;min-height:30px;border-radius:2px;}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}
        QPushButton{color:#e2dcd7;background-color:#363236;border:1px solid #534b48;border-radius:9px;padding:6px 10px;}
        QPushButton:hover,QPushButton:focus{border-color:#a38a74;background-color:#464043;}
        QPushButton:checked,QPushButton#connect{background:#ffd09d;color:#29201a;border-color:#ffd09d;}
        QPushButton#connect:hover{background:#ffddb9;}
        QLineEdit{background:#1c1c20;color:#f5ede6;border:1px solid #514b4b;border-radius:8px;padding:8px;}
        QLineEdit:focus{border-color:#dca571;}
        QSlider::groove:horizontal{height:3px;background:#534e50;border-radius:1px;}
        QSlider::sub-page:horizontal{background:#f1b278;border-radius:1px;}
        QSlider::handle:horizontal{background:#f7d5b5;width:12px;margin:-5px 0;border-radius:6px;}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 23, 20, 20)
        outer.setSpacing(6)
        self._text("LUMEN   /   PREFERENCES", outer, 10, "#d4aa84", spaced=True)
        head = QHBoxLayout()
        outer.addLayout(head)
        self._text("Settings", head, 30, weight=QFont.Weight.DemiBold)
        head.addStretch()
        close = IconButton("close", "Close settings (Esc)", self)
        close.setFixedSize(32, 32)
        close.clicked.connect(self.close)
        head.addWidget(close)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self._scroll)
        body = QWidget()
        self._scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self._layout = QVBoxLayout(body)
        self._layout.setContentsMargins(0, 0, 7, 0)
        self._layout.setSpacing(7)
        self._section("Light")
        self._switch("Edge light", "edge_light")
        self._slider("Thickness", "edge_thickness", 8, 40, " px")
        self._slider("Glow", "edge_glow", 0, 100, "%")
        self._section("Audio bounce")
        self._switch("Sound bars", "bounce_bars")
        self._switch("Glow around the cover", "bounce_glow")
        self._section("Window")
        self._switch("Full screen", "fullscreen")
        self._section("Appearance")
        self._switch("Album cover background", "wallpaper")
        self._slider("Background blur", "wallpaper_blur", 0, 30, "")
        self._switch("Clock", "clock")
        self._switch("Lyrics", "lyrics")
        self._switch("Run in background at login", "run_at_login")
        self._switch("Open Spotify with Lumen", "launch_spotify")
        self._section("Playback")
        group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(5)
        self._layout.addLayout(row)
        for key, title in (("auto", "Auto"), ("demo", "Demo"), ("spotify", "Spotify app")):
            b = QPushButton(title)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(ui_font(12, QFont.Weight.DemiBold))
            b.clicked.connect(lambda checked, mode=key: self.sourceModeChanged.emit(mode))
            group.addButton(b)
            row.addWidget(b, 1)
            self._modes[key] = b
        self._text("Auto follows the Spotify desktop app when it’s playing.", self._layout, 12, "#b4aba8")
        self._section("Spotify Web API")
        self._status = self._text("", self._layout, 12, "#d4bda4")
        self._client = QLineEdit()
        self._client.setPlaceholderText("Spotify Client ID")
        self._client.setAccessibleName("Spotify Client ID")
        self._client.setMaxLength(160)
        self._client.setFont(ui_font(13))
        self._layout.addWidget(self._client)
        self._redirect = self._text("", self._layout, 11, "#aaa29e")
        self._redirect.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._connect = QPushButton("Save && Connect")
        self._connect.setObjectName("connect")
        self._connect.setFixedHeight(32)
        self._connect.setFont(ui_font(13, QFont.Weight.DemiBold))
        self._connect.setCursor(Qt.CursorShape.PointingHandCursor)
        self._connect.clicked.connect(self._auth_action)
        self._client.returnPressed.connect(self._auth_action)
        self._layout.addWidget(self._connect)
        self._section("Updates")
        self._switch("Update automatically", "auto_update")
        self._version = self._text(f"Lumen {__version__}", self._layout, 12, "#d4bda4")
        self._update = QPushButton("Check for updates")
        self._update.setObjectName("connect")
        self._update.setFixedHeight(32)
        self._update.setFont(ui_font(13, QFont.Weight.DemiBold))
        self._update.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update.clicked.connect(self._update_action)
        self._update_state = ""
        bus.updateStatus.connect(self._update_status)
        self._layout.addWidget(self._update)
        self._layout.addStretch()
        self.set_spotify_auth(False)
        self.hide()

    def _update_action(self):
        bus.updateRequested.emit("restart" if self._update_state == "ready" else "check")

    def _update_status(self, state, version):
        self._update_state = state
        self._update.setText("Restart to update" if state == "ready" else "Check for updates")
        self._update.setEnabled(state != "checking")
        note = {"checking": "checking…", "current": "up to date", "ready": f"{version} downloaded",
                "available": f"{version} is on GitHub", "failed": "could not check just now"}.get(state, "")
        self._version.setText(f"Lumen {__version__}  ·  {note}" if note else f"Lumen {__version__}")

    @staticmethod
    def _text(text, layout, size, color="#f4ede7", weight=QFont.Weight.Normal, spaced=False):
        widget = QLabel(text)
        widget.setWordWrap(True)
        widget.setFont(eyebrow(size) if spaced else ui_font(size, weight))
        widget.setStyleSheet(f"color:{color};background:transparent;")
        layout.addWidget(widget)
        return widget

    def _section(self, name):
        self._layout.addSpacing(10)
        self._text(name.upper(), self._layout, 10, "#d4aa84", spaced=True)

    def _switch(self, title, key):
        row = QHBoxLayout()
        self._layout.addLayout(row)
        self._text(title, row, 14)
        row.addStretch()
        switch = _Switch(title, self)
        row.addWidget(switch)
        switch.toggled.connect(lambda v: config.save_settings({key: bool(v)}))
        self._switches[key] = switch

    def _slider(self, title, key, low, high, unit):
        row = QHBoxLayout()
        self._layout.addLayout(row)
        self._text(title, row, 12, "#beb7b5")
        row.addStretch()
        value = self._text("", row, 12, "#ddc7b2")
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName(title)
        slider.setRange(low, high)
        slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        slider.setFixedHeight(16)
        self._layout.addWidget(slider)
        slider.valueChanged.connect(lambda v: value.setText(f"{v}{unit}"))
        slider.valueChanged.connect(lambda v: config.save_settings({key: v}))
        self._sliders[key] = (slider, value, unit)

    def sync(self, settings):
        for key, switch in self._switches.items():
            with QSignalBlocker(switch):
                switch.setChecked(bool(settings.get(key)))
        for key, (slider, text, unit) in self._sliders.items():
            with QSignalBlocker(slider):
                slider.setValue(int(settings.get(key, slider.minimum())))
                text.setText(f"{slider.value()}{unit}")
        mode = self._modes.get(settings.get("source_mode"), self._modes["auto"])
        mode.setChecked(True)
        if not self._client.hasFocus():
            self._client.setText(settings.get("spotify_client_id", ""))
        self._redirect.setText(f"Redirect URI: http://127.0.0.1:{settings.get('spotify_redirect_port', 8890)}/callback")

    def open(self):
        self.sync(config.get_settings())
        self._open = True
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def close(self):
        if self._open:
            self._open = False
            self.hide()
            self.closed.emit()
        return True

    def is_open(self):
        return self._open

    def set_spotify_auth(self, authenticated, detail=""):
        self._auth = bool(authenticated)
        self._status.setText(detail or ("Connected to Spotify" if self._auth else "Not connected · use your Spotify app’s Client ID."))
        self._connect.setText("Disconnect" if self._auth else "Save && Connect")
        self._client.setEnabled(not self._auth)

    def _auth_action(self):
        if self._auth:
            self.spotifyLogoutRequested.emit()
            return
        client = self._client.text().strip()
        if not client:
            self._status.setText("Enter your Spotify Client ID first.")
            self._client.setFocus()
            return
        config.save_settings({"spotify_client_id": client})
        self._status.setText("Waiting for Spotify authorization…")
        self.spotifyConnectRequested.emit(client)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        paint_glass_panel(p, QRectF(self.rect()), 25, AMBER)
        p.end()
