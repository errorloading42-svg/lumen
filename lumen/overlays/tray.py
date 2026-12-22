"""System tray controls for Lumen."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QActionGroup, QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from lumen import config
from lumen.events import bus


def _icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, 64, 64)
    gradient.setColorAt(0, QColor("#ffbb64"))
    gradient.setColorAt(1, QColor("#b74019"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 15, 15)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 245, 222, 235), 4))
    painter.drawEllipse(QRectF(16, 16, 32, 32))
    painter.end()
    return QIcon(pixmap)


class TrayManager(QObject):
    toggleRequested = Signal()
    settingsRequested = Signal()
    lyricsRequested = Signal()
    miniRequested = Signal()
    quitRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.menu = QMenu()
        self.tray = QSystemTrayIcon(_icon(), self)
        self.tray.setToolTip("Lumen")
        self.tray.setContextMenu(self.menu)
        self.menu.addAction("Open / Hide Lumen", self.toggleRequested.emit)
        self.menu.addAction("Mini player", self.miniRequested.emit)
        self.menu.addAction("Search", bus.requestSearch.emit)
        self.menu.addAction("Lyrics", self.lyricsRequested.emit)
        self.menu.addAction("Settings…", self.settingsRequested.emit)
        self.menu.addSeparator()
        self._toggles = {}
        for title, key in (("Edge Light", "edge_light"),
                           ("Album background", "wallpaper"), ("Clock", "clock"),
                           ("Run in background at login", "run_at_login"),
                           ("Open Spotify with Lumen", "launch_spotify")):
            action = self.menu.addAction(title)
            action.setCheckable(True)
            action.toggled.connect(lambda checked, name=key: config.save_settings({name: checked}))
            self._toggles[key] = action
        sources = self.menu.addMenu("Source")
        self._source_group = QActionGroup(self)
        self._source_group.setExclusive(True)
        self._sources = {}
        for title, mode in (("Auto", "auto"), ("Demo", "demo"), ("Spotify app", "spotify")):
            action = sources.addAction(title)
            action.setCheckable(True)
            self._source_group.addAction(action)
            action.triggered.connect(lambda checked=False, value=mode: config.save_settings({"source_mode": value}))
            self._sources[mode] = action
        self.menu.addSeparator()
        self._update_ready = False
        self._update = self.menu.addAction("Check for updates", self._update_action)
        bus.updateStatus.connect(self._update_status)
        self.menu.addAction("Quit Lumen", self.quitRequested.emit)
        self.tray.activated.connect(self._activated)
        bus.settingsChanged.connect(self._settings)
        bus.trackChanged.connect(self._track)
        self._settings(config.get_settings())
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _update_action(self):
        bus.updateRequested.emit("restart" if self._update_ready else "check")

    def _update_status(self, state, version):
        self._update_ready = state == "ready"
        self._update.setText(f"Restart to update to {version}" if self._update_ready else "Check for updates")
        if state == "ready":
            self.notify("Lumen update", f"Version {version} is ready. It installs when you close Lumen.")

    def _settings(self, settings):
        for key, action in self._toggles.items():
            action.blockSignals(True)
            action.setChecked(bool(settings.get(key)))
            action.blockSignals(False)
        mode = settings.get("source_mode", "auto")
        self._sources.get(mode, self._sources["auto"]).setChecked(True)

    def _activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggleRequested.emit()

    def _track(self, track):
        self.set_now_playing(getattr(track, "title", ""), getattr(track, "artist", ""))

    def set_now_playing(self, title: str, artist: str):
        text = " — ".join(value for value in (title, artist) if value)
        self.tray.setToolTip(("Lumen\n" + text)[:127] if text else "Lumen")

    def notify(self, title: str, text: str):
        if self.tray.isVisible() and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 4000)

    def shutdown(self):
        self.tray.hide()
        self.menu.close()
