"""Regressions found in the integration review. Offscreen, offline, isolated settings.

Nothing here starts the Windows media watcher or talks to Spotify.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumen import config  # noqa: E402
from lumen.events import bus  # noqa: E402
from lumen.models import PlaybackState, Track  # noqa: E402

app = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    base = tmp_path / "Lumen"
    for name, path in {
        "APP_DIR": base, "CACHE_DIR": base / "cache", "ARTWORK_CACHE": base / "cache" / "artwork",
        "CATALOG_CACHE": base / "cache" / "catalog.json", "LYRICS_CACHE": base / "cache" / "lyrics",
        "TOKEN_FILE": base / "spotify_token.json", "SETTINGS_FILE": base / "settings.json",
    }.items():
        monkeypatch.setattr(config, name, path)
    monkeypatch.setattr(config, "_settings", None)

    from lumen.services.artwork import ArtworkService
    from lumen.services.lyrics import LyricsService
    from lumen.services.smtc import SMTCService

    monkeypatch.setattr(ArtworkService, "fetch", lambda self, url: None)
    monkeypatch.setattr(LyricsService, "fetch", lambda self, track: None)
    monkeypatch.setattr(SMTCService, "start", lambda self: None)
    return base


class FakeSpotify:
    def __init__(self):
        self.played = []

    def is_authenticated(self):
        return True

    def play_uri(self, uri):
        self.played.append(uri)
        return True

    def shutdown(self):
        pass


def _demo(number: int = 1) -> Track:
    return Track(id=f"d{number}", title=f"Song {number}", artist="A", album="B", duration_ms=200_000)


@pytest.fixture
def controller():
    from lumen.services.playback import PlaybackController

    config.save_settings({"demo_autoplay": True, "source_mode": "auto"})
    made = PlaybackController(spotify_api=FakeSpotify())
    yield made
    made.shutdown()
    shiboken6.delete(made)


@pytest.fixture
def window(controller):
    from lumen.ui.main_window import MainWindow

    made = MainWindow(controller)
    made.resize(1600, 1000)
    made.show()
    app.processEvents()
    yield made
    shiboken6.delete(made)


# --- playback -----------------------------------------------------------------

def test_auto_mode_waits_for_windows_before_autoplaying(controller):
    controller.start()
    controller.set_queue([_demo()], 0)
    assert not controller.state().is_playing
    controller._on_smtc(None)  # first report: no Spotify session
    assert controller.state().is_playing


def test_autoplay_still_happens_if_windows_never_reports(controller):
    controller.start()
    controller.set_queue([_demo()], 0)
    QTest.qWait(1700)
    assert controller.state().is_playing


def test_playing_a_spotify_result_pauses_the_demo(controller):
    controller.start()
    controller._on_smtc(None)
    controller.set_queue([_demo()], 0, autoplay=True)
    controller.play_track(Track(id="abc123", title="T", artist="A", source="spotify"))
    assert controller.spotify.played == ["spotify:track:abc123"]
    assert not controller.state().is_playing


def test_a_late_cover_announces_the_track_again(controller):
    seen = []
    controller.trackChanged.connect(seen.append)
    controller.set_queue([_demo()], 0)
    with_art = _demo()
    with_art.artwork_url = "C:/covers/late.img"
    controller.set_queue([with_art], 0)
    assert [track.artwork_url for track in seen] == ["", "C:/covers/late.img"]


def test_thumbnail_is_reread_while_spotify_catches_up(monkeypatch):
    from lumen.services import smtc

    covers = iter(["old-cover", "new-cover", "new-cover"])

    async def thumbnail(_reference):
        return next(covers)

    monkeypatch.setattr(smtc, "_thumbnail", thumbnail)
    zero = timedelta()

    async def properties():
        return SimpleNamespace(title="T", artist="A", album_title="B", thumbnail=object())

    session = SimpleNamespace(
        source_app_user_model_id="Spotify.exe",
        get_playback_info=lambda: SimpleNamespace(
            playback_status=SimpleNamespace(name="PAUSED"), auto_repeat_mode=0, is_shuffle_active=False,
            playback_rate=1.0, controls=SimpleNamespace(is_next_enabled=True, is_previous_enabled=True)),
        get_timeline_properties=lambda: SimpleNamespace(
            start_time=zero, end_time=timedelta(seconds=200), position=zero,
            last_updated_time=datetime.now(timezone.utc)),
        try_get_media_properties_async=properties,
    )

    async def run():
        first = await smtc._read_snapshot(session, None)
        return first, await smtc._read_snapshot(session, first)

    first, second = asyncio.run(run())
    assert (first.artwork_path, second.artwork_path) == ("old-cover", "new-cover")


# --- window -------------------------------------------------------------------

def test_s_toggles_settings(window):
    QTest.keyClick(window, Qt.Key.Key_S)
    assert window.settings_panel.is_open()
    QTest.keyClick(window, Qt.Key.Key_S)
    assert not window.settings_panel.is_open()


def test_enter_plays_the_centred_album(window, controller, monkeypatch):
    played = []
    monkeypatch.setattr(controller, "play_album", played.append)
    QTest.keyClick(window, Qt.Key.Key_Return)
    assert played == [window.coverflow.current_album()]


def test_compact_queue_is_backed_and_clear_of_the_player(window):
    window.resize(1024, 768)
    app.processEvents()
    window._toggle_queue()
    assert window._queue_back.isVisible()
    assert window.queue_panel.geometry().bottom() < window.player_bar.geometry().top()


def test_browsing_the_shelf_says_which_album_is_listed(window):
    other = window._albums[3]
    window._preview_album(other)
    assert window.queue_panel._source == f"From {other.title}"


def test_settings_changes_do_not_steal_focus_when_lyrics_are_off(window, monkeypatch):
    config.save_settings({"lyrics": False})
    taken = []
    monkeypatch.setattr(window, "setFocus", lambda *a: taken.append(1))
    config.save_settings({"edge_glow": 40})
    assert not taken


def test_volume_bar_locks_only_when_there_is_nothing_to_adjust():
    from lumen.ui.player_bar import PlayerBar

    bar = PlayerBar()
    bar.set_state(PlaybackState(source="smtc", can_volume=False))
    assert not bar._buttons["volume"].isEnabled()
    bar.set_state(PlaybackState(source="smtc", volume=40))
    assert bar._buttons["volume"].isEnabled()
    shiboken6.delete(bar)


def test_volume_bar_drives_spotify_while_following_it(mixer):
    from lumen.services.playback import PlaybackController

    config.save_settings({"source_mode": "spotify", "volume": 70})
    controller = PlaybackController(spotify_api=FakeSpotify())
    try:
        controller.start()
        assert not controller.state().can_volume
        QTest.qWait(700)
        assert (controller.state().volume, controller.state().can_volume) == (55, True)
        controller.set_volume(30)
        assert controller.state().volume == 30
        QTest.qWait(1500)
        assert mixer["level"] == 30 and controller.state().volume == 30
        mixer["level"] = 80  # changed in Spotify or the Windows mixer
        QTest.qWait(1800)
        assert controller.state().volume == 80
        assert config.get("volume") == 70  # the preview player's level is left alone
    finally:
        controller.shutdown()
        shiboken6.delete(controller)


# --- app ----------------------------------------------------------------------

def test_second_launch_is_refused_and_wakes_the_first(isolated):
    from lumen.single_instance import SingleInstance

    config.ensure_dirs()
    first, second = SingleInstance(), SingleInstance()
    woken = []
    first.activated.connect(lambda: woken.append(1))
    try:
        assert first.acquire()
        assert not second.acquire()
        assert second.notify()
        QTest.qWait(200)
        assert woken == [1]
    finally:
        first.release()
    assert second.acquire()
    second.release()


def test_saving_settings_leaves_no_partial_file(isolated):
    config.ensure_dirs()
    config.save_settings({"volume": 12})
    assert sorted(path.name for path in isolated.glob("settings*")) == ["settings.json"]
