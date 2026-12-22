"""Lumen application wiring: builds every subsystem and connects it to the window."""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QLinearGradient, QBrush
from PySide6.QtWidgets import QApplication

from lumen import APP_NAME
from lumen import config
from lumen.events import bus


def _log(msg: str) -> None:
    try:
        path = config.APP_DIR / "lumen.log"
        config.ensure_dirs()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(msg.rstrip() + "\n")
    except Exception:
        pass


def _make_app_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, 256, 256)
    grad.setColorAt(0.0, QColor(46, 44, 58))
    grad.setColorAt(0.55, QColor(20, 19, 26))
    grad.setColorAt(1.0, QColor(8, 8, 10))
    p.setBrush(QBrush(grad))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(10, 10, 236, 236, 56, 56)
    p.setPen(QColor(255, 154, 60))
    from lumen.ui.glass import draw_icon
    draw_icon(p, "spotify", pm.rect().adjusted(58, 58, -58, -58), QColor(255, 196, 128), weight=2.4)
    p.end()
    return QIcon(pm)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv if argv is None else argv)
    start_hidden = any(a in ("--hidden", "--tray", "--minimized") for a in raw_argv)
    config.ensure_dirs()
    if sys.platform == "win32":
        # Own taskbar button and icon, not Python's.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lumen.Player")
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Lumen")
    app.setQuitOnLastWindowClosed(False)

    from lumen.single_instance import SingleInstance

    instance = SingleInstance(app)
    if not instance.acquire():
        if not start_hidden:
            instance.notify()
        return 0
    try:
        app.setWindowIcon(_make_app_icon())
    except Exception:
        pass

    from lumen.theme import ensure_fonts
    ensure_fonts()

    # Core services
    from lumen.services.artwork import get_artwork_service
    from lumen.services.playback import PlaybackController
    from lumen.services.spotify_api import SpotifyAPI

    artwork = get_artwork_service()
    spotify_api = SpotifyAPI()
    controller = PlaybackController(spotify_api=spotify_api)

    # Visual / FX
    from lumen.services.palette import PaletteTracker
    from lumen.services.audio import ReactiveEnergy
    from lumen.overlays.edge_light import EdgeLightManager
    from lumen.overlays.tray import TrayManager
    from lumen.services.updater import Updater

    palette = PaletteTracker()
    reactive = ReactiveEnergy()
    edge_light = EdgeLightManager()

    # UI
    from lumen.ui.main_window import MainWindow
    window = MainWindow(controller)
    try:
        window.set_spotify_api(spotify_api)
    except Exception:
        _log("set_spotify_api missing:\n" + traceback.format_exc())

    window.quitRequested.connect(app.quit)
    instance.activated.connect(window.show_window)

    tray = TrayManager()
    tray.toggleRequested.connect(window.toggle_visible)
    tray.settingsRequested.connect(window.open_settings)
    tray.miniRequested.connect(window.show_mini)
    tray.lyricsRequested.connect(lambda: window.show_lyrics(True))
    tray.quitRequested.connect(app.quit)

    updater = Updater()
    updater.restartRequested.connect(app.quit)

    # Now-playing -> tray tooltip
    def _on_track_for_tray(track):
        if track is not None:
            tray.set_now_playing(track.title, track.artist)

    bus.trackChanged.connect(_on_track_for_tray)
    bus.playbackStateChanged.connect(lambda s: tray.set_now_playing(s.track.title, s.track.artist) if s.track else tray.set_now_playing("", ""))

    # Spotify API init from saved settings
    saved = config.get_settings()
    if saved.get("spotify_client_id"):
        spotify_api.set_client_id(saved["spotify_client_id"])
    try:
        window.set_spotify_api(spotify_api)
    except Exception:
        _log("spotify api attach failed:\n" + traceback.format_exc())

    def _on_settings_for_api(s):
        cid = (s.get("spotify_client_id") or "").strip()
        if cid:
            spotify_api.set_client_id(cid)

    bus.settingsChanged.connect(_on_settings_for_api)

    # Keep the Windows login entry in sync with the setting.
    from lumen.autostart import apply_run_at_login

    _autostart_state = {"value": bool(saved.get("run_at_login")), "synced": False}

    def _on_settings_autostart(s):
        want = bool(s.get("run_at_login"))
        if not _autostart_state["synced"] or want != _autostart_state["value"]:
            _autostart_state["synced"] = True
            _autostart_state["value"] = want
            apply_run_at_login(want)

    bus.settingsChanged.connect(_on_settings_autostart)
    if _autostart_state["value"]:
        apply_run_at_login(True)
        _autostart_state["synced"] = True

    # Log uncaught slot errors instead of dying silently
    def _excepthook(t, v, tb):
        _log("".join(traceback.format_exception(t, v, tb)))

    sys.excepthook = _excepthook

    # Boot sequence: show first so the first frame paints, then start engines.
    if start_hidden:
        # Login/background start: no window, no auto-playing demo music.
        controller._autoplay_pending = False
        window.hide()
    else:
        window.show()

    def _boot():
        if config.get("launch_spotify", True) and config.get("source_mode", "auto") in ("auto", "spotify"):
            try:
                from lumen.services.launcher import ensure_spotify_running

                ensure_spotify_running(hidden=True)  # opens straight to the tray
            except Exception:
                _log("spotify launch failed:\n" + traceback.format_exc())
        reactive.start()
        window.catalog.load()
        controller.start()
        updater.start()

    QTimer.singleShot(60, _boot)

    def _cleanup():
        try:
            window.hide()  # closing Spotify can take a moment
            window.bounce.shutdown()
            window.remember_geometry()
        except Exception:
            pass
        try:
            controller.shutdown()
        except Exception:
            pass
        for obj in (reactive, edge_light, tray):
            try:
                obj.shutdown() if hasattr(obj, "shutdown") else obj.stop()
            except Exception:
                pass
        # Restarting to update keeps Spotify, and the music, going.
        if config.get("source_mode", "auto") != "demo" and not updater.restarting:
            try:
                from lumen.services.launcher import close_spotify

                close_spotify()
            except Exception:
                _log("closing spotify failed:\n" + traceback.format_exc())
        instance.release()
        updater.apply_on_exit()

    app.aboutToQuit.connect(_cleanup)
    return app.exec()
