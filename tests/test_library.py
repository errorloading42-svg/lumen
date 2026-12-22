"""Liked Songs, playlists, queueing, devices, the mini player and the newer settings."""
from __future__ import annotations

import json
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
import requests
import shiboken6
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from lumen import config
from lumen.events import bus
from lumen.models import Album, Track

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


# ---- the Web API calls ----------------------------------------------------------------------

class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body if body is not None else {}

    def json(self):
        return self._body


@pytest.fixture
def api(monkeypatch):
    """SpotifyAPI with a scripted network and no worker threads."""
    from lumen.services import spotify_api

    spotify = spotify_api.SpotifyAPI()
    spotify._tokens = {"access_token": "t", "refresh_token": "r", "client_id": "c", "expires_at": 9e12,
                       "scope": "user-library-read user-library-modify"}
    spotify.sent, spotify.routes = [], {}

    def request(generation, method, path, **kwargs):
        spotify.sent.append((method, path, kwargs.get("params"), kwargs.get("json")))
        answer = spotify.routes.get((method, path), Reply(204))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(spotify, "_request", request)
    monkeypatch.setattr(spotify_api, "_submit", lambda job: job())
    return spotify


def _heard(signal):
    seen = []
    signal.connect(lambda *args: seen.append(args))
    return seen


def _song(name="Snooze", source="spotify", track_id="abc123"):
    return Track(id=track_id, title=name, artist="SZA", source=source)


def test_saving_a_song_uses_the_library_endpoint(api):
    saved, toasts = _heard(bus.savedChanged), _heard(bus.toast)
    api.set_saved(_song(), True)
    api.set_saved(_song(), False)
    app.processEvents()
    assert [(m, p, q) for m, p, q, _ in api.sent] == [
        ("PUT", "me/library", {"uris": "spotify:track:abc123"}),
        ("DELETE", "me/library", {"uris": "spotify:track:abc123"})]
    assert saved == [("abc123", True), ("abc123", False)] and len(toasts) == 2
    assert api.has_scope("user-library-modify") and not api.has_scope("user-top-read")


def test_a_refused_or_offline_save_puts_the_heart_back(api):
    for failure in (Reply(403), requests.ConnectionError()):
        api.routes[("PUT", "me/library")] = failure
        saved = _heard(bus.savedChanged)
        api.set_saved(_song(), True)
        app.processEvents()
        assert saved[-1] == ("abc123", False)


def test_a_song_windows_reports_is_looked_up_by_name(api):
    local = _song(source="smtc", track_id="smtc-xyz")
    api.routes[("GET", "me/player/currently-playing")] = Reply(200, {"item": {
        "name": "Snooze", "uri": "spotify:track:real1", "artists": [{"name": "SZA"}]}})
    api.routes[("GET", "me/library/contains")] = Reply(200, [True])
    saved = _heard(bus.savedChanged)
    api.check_saved(local)
    app.processEvents()
    assert saved == [("smtc-xyz", True)]
    assert api.sent[-1][2] == {"uris": "spotify:track:real1"}


def test_adding_to_the_queue_wakes_an_idle_device(api, monkeypatch):
    replies = [Reply(404), Reply(204)]
    api.routes[("GET", "me/player/devices")] = Reply(200, {"devices": [{"id": "pc", "type": "Computer"}]})
    original = api._request

    def request(generation, method, path, **kwargs):
        answer = original(generation, method, path, **kwargs)
        return replies.pop(0) if path == "me/player/queue" else answer

    monkeypatch.setattr(api, "_request", request)
    toasts = _heard(bus.toast)
    api.add_to_queue(_song())
    app.processEvents()
    assert api.sent[-1][2] == {"uri": "spotify:track:abc123", "device_id": "pc"}
    assert toasts == [("Added to queue: Snooze",)]


def test_playlists_and_their_songs(api):
    api.routes[("GET", "me")] = Reply(200, {"id": "me"})
    api.routes[("GET", "me/playlists")] = Reply(200, {"items": [
        {"id": "mine1", "name": "Drive", "owner": {"id": "me", "display_name": "Me"}},
        {"id": "theirs2", "name": "Top Hits", "owner": {"id": "spotify"}}, None]})
    lists = _heard(bus.playlistsReady)
    api.my_playlists()
    app.processEvents()
    cards = lists[0][0]
    assert [(c.id, c.source) for c in cards] == [
        ("liked-songs", "liked"), ("playlist-mine1", "playlist"), ("playlist-theirs2", "playlist-locked")]
    assert [c.caption for c in cards] == ["Your library", "Playlist", "Playlist"]

    item = {"id": "t1", "name": "One", "type": "track", "artists": [{"name": "A"}]}
    api.routes[("GET", "playlists/mine1/items")] = Reply(200, {"items": [{"item": item}, {"item": None}]})
    api.routes[("GET", "me/tracks")] = requests.Timeout()
    songs = _heard(bus.cardSongsReady)
    for card in cards:
        api.card_songs(card)
    app.processEvents()
    by_card = {card_id: ([t.title for t in tracks], problem) for card_id, tracks, problem in songs}
    assert by_card == {"liked-songs": ([], "error"), "playlist-mine1": (["One"], ""),
                       "playlist-theirs2": ([], "locked")}


def test_playing_inside_a_playlist_keeps_the_context(api, monkeypatch):
    bodies = []
    monkeypatch.setattr(api, "_start", lambda build: bodies.append(build(api._generation)))
    assert api.play_context("spotify:playlist:abc", "spotify:track:def")
    assert not api.play_context("spotify:playlist:../me")
    assert bodies == [{"context_uri": "spotify:playlist:abc", "offset": {"uri": "spotify:track:def"}}]


def test_another_device_is_followed_through_the_web_api(api):
    from lumen.services.connect import ConnectService

    service, snapshots = ConnectService(api), []
    service.snapshotChanged.connect(snapshots.append)
    service.start({"id": "phone", "name": "Phone"})
    assert api.sent[0] == ("PUT", "me/player", None, {"device_ids": ["phone"]})
    service.apply({"device": {"id": "phone", "name": "Phone", "volume_percent": 40}, "is_playing": True,
                   "progress_ms": 5000, "shuffle_state": True, "repeat_state": "track",
                   "item": {"name": "Snooze", "duration_ms": 200000, "artists": [{"name": "SZA"}],
                            "album": {"name": "SOS", "images": [{"url": "https://i.example/a"}]}}})
    snap = snapshots[-1]
    assert (snap.title, snap.artist, snap.shuffle, snap.repeat, service.volume) == ("Snooze", "SZA", True, "one", 40)
    assert snap.position_ms >= 5000 and snap.is_playing
    service.pause()
    assert api.sent[-1][:2] == ("PUT", "me/player/pause") and api.sent[-1][2] == {"device_id": "phone"}
    assert not snapshots[-1].is_playing
    api.routes[("GET", "me/player")] = requests.ConnectionError()
    service._poll_at = 0
    service.tick()
    app.processEvents()
    assert not service._busy  # a dropped connection must not stop it asking again
    service.stop()
    assert not service.active


# ---- the window -----------------------------------------------------------------------------

class FakeSpotify:
    def __init__(self):
        self.calls, self.scope = [], True

    def is_authenticated(self):
        return True

    def has_scope(self, name):
        return self.scope

    def __getattr__(self, name):  # any other request is just written down
        if name.startswith("_"):
            raise AttributeError(name)

        def record(*args, **kwargs):
            self.calls.append((name, *args))
            return True

        return record


@pytest.fixture
def room():
    from lumen.services.playback import PlaybackController
    from lumen.services.smtc import SMTCSnapshot
    from lumen.ui.main_window import MainWindow

    config.save_settings({"source_mode": "spotify", "lyrics": False})
    spotify = FakeSpotify()
    controller = PlaybackController(spotify_api=spotify)
    window = MainWindow(controller)
    window.set_spotify_api(spotify)
    window.resize(1600, 1000)
    window.show()
    controller._on_smtc(SMTCSnapshot(title="Snooze", artist="SZA", album="SOS", duration_ms=200_000,
                                     is_playing=True, status="playing"))
    app.processEvents()
    spotify.calls.clear()
    yield window, controller, spotify
    shiboken6.delete(window)
    controller.shutdown()
    shiboken6.delete(controller)


def _named(spotify, name):
    return [call for call in spotify.calls if call[0] == name]


def test_the_heart_saves_to_liked_songs(room):
    window, controller, spotify = room
    window.player_bar.button("heart").click()
    assert _named(spotify, "set_saved")[0][2] is True
    assert window.player_bar.is_liked(controller.state().track)
    window.player_bar.button("heart").click()
    assert _named(spotify, "set_saved")[1][2] is False


def test_the_heart_asks_for_permission_first(room):
    window, _, spotify = room
    spotify.scope = False
    window.player_bar.button("heart").click()
    assert _named(spotify, "login") and not _named(spotify, "set_saved")


def test_playlists_share_the_shelf_and_play_from_their_songs(room):
    window, _, spotify = room
    window.coverflow.shelfChosen.emit("playlists")
    assert _named(spotify, "my_playlists")
    card = Album(id="playlist-abc", title="Drive", artist="Me", source="playlist")
    bus.playlistsReady.emit([card])
    assert window.coverflow.current_album().title == "Drive"
    window._preview_album(card)
    window._fetch_card(card)
    songs = [_song("One", track_id="t1"), _song("Two", track_id="t2")]
    bus.cardSongsReady.emit("playlist-abc", songs, "")
    assert [t.title for t in window.queue_panel._tracks] == ["One", "Two"]
    window.queue_panel.trackActivated.emit(songs[1])
    assert _named(spotify, "play_context")[-1][1:] == ("spotify:playlist:abc", "spotify:track:t2")
    window.coverflow.shelfChosen.emit("artists")
    assert window._shelf == "artists"


def test_hovering_the_list_button_shows_the_artists_songs(room):
    window, _, spotify = room
    bus.artistSongsReady.emit("SZA", [_song("Snooze"), _song("Saturn", track_id="t9")])
    window._show_flyout()
    panel = window._flyout.songs
    assert window._flyout.isVisible() and [t.title for t in panel._tracks] == ["Snooze", "Saturn"]
    assert panel.source_label() == "SZA"
    assert window._flyout.geometry().bottom() <= window.player_bar.y()
    panel.trackActivated.emit(panel._tracks[1])
    assert _named(spotify, "play_uri")[-1][1] == "spotify:track:t9"
    before = window.queue_panel.isHidden(), window.queue_panel._collapsed
    window.player_bar.button("queue").click()  # clicking still toggles the side list
    assert not window._flyout.isVisible()
    assert (window.queue_panel.isHidden(), window.queue_panel._collapsed) != before


def test_right_click_offers_queueing(room):
    window, _, spotify = room
    window.queue_panel.menuRequested.emit(_song("Saturn", track_id="t9"), QPoint(10, 10))
    actions = {action.text(): action for action in window._menu.actions()}
    assert {"Play", "Add to queue", "Save to Liked Songs"} <= set(actions)
    actions["Add to queue"].trigger()
    assert _named(spotify, "add_to_queue")[0][1].title == "Saturn"
    window._menu.close()


def test_picking_a_device_moves_playback_and_back(room, monkeypatch):
    window, controller, spotify = room
    window.player_bar.devicesClicked.emit()
    assert _named(spotify, "devices")
    bus.devicesReady.emit([{"id": "phone", "name": "Phone", "type": "Smartphone", "active": False}])
    phone = window._menu.actions()[-1]
    assert "Phone" in phone.text()
    phone.trigger()
    assert controller.connect.active and controller.connect.device_name == "Phone"
    sent = []
    monkeypatch.setattr(controller.connect, "play_pause", lambda: sent.append("phone"))
    controller.toggle_play()
    assert sent == ["phone"]
    controller.stop_casting()
    assert not controller.connect.active
    window._menu.close()


def test_mini_player_swaps_with_the_window(room):
    window = room[0]
    window.show_mini()
    mini = window.mini
    assert mini.isVisible() and not window.isVisible()
    mini.move(120, 90)
    mini.expand.click()
    assert window.isVisible() and not mini.isVisible()
    assert config.get_settings()["mini_pos"] == [120, 90]


def test_sound_bars_and_glow_switch_separately(room):
    bounce = room[0].bounce
    for bars, glow in ((True, False), (False, True), (False, False)):
        config.save_settings({"bounce_bars": bars, "bounce_glow": glow})
        assert (bounce.bars, bounce.glow, bounce.enabled) == (bars, glow, bars or glow)


def test_album_cover_background_follows_the_switch(room):
    window = room[0]
    config.save_settings({"wallpaper": True, "wallpaper_blur": 6})
    assert window._back is not None
    window.repaint()
    config.save_settings({"wallpaper": False})
    window.repaint()


def test_the_old_single_bounce_switch_still_counts():
    config.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.SETTINGS_FILE.write_text(json.dumps({"audio_bounce": False}), encoding="utf-8")
    config._settings = None
    settings = config.get_settings()
    assert (settings["bounce_bars"], settings["bounce_glow"]) == (False, False)
    assert "audio_bounce" not in settings
