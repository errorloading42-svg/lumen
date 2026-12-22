"""Audio bounce, the windowed option and the taskbar minimise."""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from lumen import config
from lumen.services.loopback import BANDS, Analyser


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    base = tmp_path / "Lumen"
    for name, value in {
        "APP_DIR": base, "CACHE_DIR": base / "cache", "ARTWORK_CACHE": base / "cache" / "artwork",
        "CATALOG_CACHE": base / "cache" / "catalog.json", "LYRICS_CACHE": base / "cache" / "lyrics",
        "TOKEN_FILE": base / "spotify_token.json", "SETTINGS_FILE": base / "settings.json",
    }.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(config, "_settings", None)

    from lumen.services.artwork import ArtworkService
    from lumen.services.lyrics import LyricsService

    monkeypatch.setattr(ArtworkService, "fetch", lambda self, url: None)
    monkeypatch.setattr(LyricsService, "fetch", lambda self, track: None)
    config.ensure_dirs()
    config.save_settings({"source_mode": "demo", "lyrics": False})
    from lumen.services.playback import PlaybackController
    from lumen.ui.main_window import MainWindow

    controller = PlaybackController(spotify_api=None)
    window = MainWindow(controller)
    window.resize(1400, 900)
    window.show()
    app.processEvents()
    yield window
    window.bounce.shutdown()
    window.hide()
    window.deleteLater()
    controller.shutdown()
    app.processEvents()


class Meter:
    def __init__(self):
        self.level, self.bands, self.on = .8, [.5] * BANDS, False

    def start(self):
        self.on = True

    def stop(self):
        self.on = False


def _settle(bounce, ticks=60):
    for _ in range(ticks):
        bounce.tick()


def test_bounce_follows_the_music_and_settles_when_paused(window):
    bounce = window.bounce
    bounce.meter = meter = Meter()
    bounce.set_playing(True)
    bounce.tick()
    assert meter.on and bounce.level == .8 and window.coverflow._pulse == .8
    assert not window.grab().isNull()
    bounce.set_playing(False)
    _settle(bounce)
    assert not meter.on
    assert bounce.level == 0 and not any(bounce.bands) and window.coverflow._pulse == 0
    assert not bounce.timer.isActive()


def test_bounce_does_not_listen_when_off_or_out_of_sight(window):
    bounce = window.bounce
    bounce.meter = meter = Meter()
    bounce.set_playing(True)
    bounce.set_enabled(False)
    bounce.tick()
    assert not meter.on and bounce.level == 0
    bounce.set_enabled(True)
    bounce.tick()
    assert meter.on
    window.hide()
    bounce.tick()
    assert not meter.on


def test_analyser_hears_a_bass_hit_and_silence():
    rate = 48000
    analyser = Analyser(rate)
    level, bands = analyser.feed(np.zeros(2048, dtype=np.float32))
    assert level == 0 and bands == [0.0] * BANDS
    hit = (.5 * np.sin(2 * np.pi * 70 * np.arange(2048) / rate)).astype(np.float32)
    level, bands = analyser.feed(hit)
    assert level > .5 and max(bands) > .8
    assert bands.index(max(bands)) < BANDS // 3


def test_windowed_mode_has_a_title_bar_and_remembers_its_place(window):
    frameless = Qt.WindowType.FramelessWindowHint
    assert window.windowFlags() & frameless
    window._fullscreen()
    # no title bar in a window either: Lumen draws its own buttons, edges and corners
    assert window.windowFlags() & frameless
    assert window.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert window.corner_radius() > 0 and window.isVisible()
    assert window._chrome.close_button.isVisible() and window._chrome.maximise.isVisible()
    assert all(grip.isVisible() for grip in window._grips)
    window.resize(1000, 700)
    window._fullscreen()
    assert window.corner_radius() == 0
    assert not window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert not any(grip.isVisible() for grip in window._grips)
    assert config.get_settings()["window_rect"][2:] == [1000, 700]


def test_leaving_the_window_from_settings_also_remembers_its_place(window):
    window._fullscreen()
    window.resize(1100, 760)
    config.save_settings({"fullscreen": True})  # the switch in the settings panel
    assert config.get_settings()["window_rect"][2:] == [1100, 760]


def test_corners_are_cut_out_of_a_window(window):
    window._fullscreen()
    window.resize(1000, 700)
    QApplication.processEvents()
    for opened in (lambda: None, window.open_settings, lambda: window.show_lyrics(True)):
        opened()
        image = window.grab().toImage()
        assert image.pixelColor(0, 0).alpha() == 0
        assert image.pixelColor(image.width() - 1, image.height() - 1).alpha() == 0
        assert image.pixelColor(30, 30).alpha() == 255


def test_minimise_keeps_lumen_on_the_taskbar_and_close_quits(window):
    quits = []
    window.quitRequested.connect(lambda: quits.append(True))
    window._chrome.minimise.click()
    assert window.isMinimized() and window.isVisible()
    window.show_window()
    assert not window.isMinimized()
    window._chrome.close_button.click()
    QApplication.processEvents()
    assert not window.isVisible() and quits == [True]


def test_closing_spotify_asks_first_and_ends_it_only_if_it_stays(monkeypatch):
    from lumen.services import launcher

    alive, asked, ended = [True], [], []
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: alive[0])
    monkeypatch.setattr(launcher, "spotify_windows", lambda **_: [7])
    monkeypatch.setattr(launcher, "_spotify_processes", lambda: [11, 12])
    monkeypatch.setattr(launcher, "_ask_to_close", lambda window: (asked.append(window), alive.clear(), alive.append(False)))
    monkeypatch.setattr(launcher, "_end_process", ended.append)
    assert launcher.close_spotify(patience=.2)
    assert asked == [7] and not ended

    alive[0] = True
    monkeypatch.setattr(launcher, "_ask_to_close", asked.append)  # ignores the request
    monkeypatch.setattr(launcher, "_end_process", lambda pid: (ended.append(pid), alive.clear(), alive.append(False)))
    assert launcher.close_spotify(patience=.2)
    assert ended == [11, 12]


def test_opening_animation_plays_on_open_and_from_the_tray(window):
    window.hide_to_tray()
    window.show_window()
    assert window.intro.isVisible() and window.intro.geometry() == window.rect()
    window.intro.skip()
    window.showMinimized()
    window.show_window()
    assert not window.intro.isVisible()  # coming back from the taskbar is not opening
    window.show_mini()
    window.leave_mini()
    assert not window.intro.isVisible()
