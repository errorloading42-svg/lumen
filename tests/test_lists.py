"""The song list, recent searches and the album shelf. Offscreen, offline, isolated."""
from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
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


class FakeSpotify:
    def __init__(self):
        self.played, self.matched, self.asked = [], [], []

    def is_authenticated(self):
        return True

    def play_uri(self, uri, then=()):
        self.played.append((uri, list(then)))
        return True

    def play_match(self, title, artist, album=""):
        self.matched.append((title, artist, album))
        return True

    def artist_songs(self, artist):
        self.asked.append(artist)

    def my_artists(self):
        pass

    def shutdown(self):
        pass


def _spotify(number: int, artist: str = "SZA") -> Track:
    return Track(id=f"id{number}", title=f"Song {number}", artist=artist, source="spotify")


def _snapshot(playing: bool, title: str = "Snooze", artist: str = "SZA"):
    from lumen.services.smtc import SMTCSnapshot

    return SMTCSnapshot(title=title, artist=artist, album="SOS", duration_ms=200_000,
                        is_playing=playing, status="playing" if playing else "paused")


@pytest.fixture
def room():
    """A window following a stand-in Spotify."""
    from lumen.services.playback import PlaybackController
    from lumen.ui.main_window import MainWindow

    config.save_settings({"source_mode": "spotify", "lyrics": False})
    spotify = FakeSpotify()
    controller = PlaybackController(spotify_api=spotify)
    window = MainWindow(controller)
    window.set_spotify_api(spotify)
    window.resize(1600, 1000)
    window.show()
    app.processEvents()
    yield window, controller, spotify
    shiboken6.delete(window)
    controller.shutdown()
    shiboken6.delete(controller)


def _listed(window):
    return [track.title for track in window.queue_panel._tracks]


def test_scrolling_the_shelf_keeps_it_in_place(room):
    window = room[0]
    before, album = window.coverflow.geometry(), window.coverflow.current_album()
    window.coverflow.step(1)
    QTest.qWait(500)
    assert window.coverflow.current_album() != album
    assert window.coverflow.geometry() == before


def test_list_shows_more_songs_by_the_playing_artist(room):
    window, controller, spotify = room
    controller._on_smtc(_snapshot(True))
    assert spotify.asked == ["SZA"]
    bus.artistSongsReady.emit("SZA", [_spotify(1), Track(id="x", title="Snooze", artist="SZA", source="spotify"),
                                      _spotify(2)])
    assert _listed(window) == ["Snooze", "Song 1", "Song 2"]
    assert window.queue_panel._source == "More by SZA"
    window.queue_panel.trackActivated.emit(window.queue_panel._tracks[1])
    assert spotify.played == [("spotify:track:id1", ["spotify:track:id2"])]


def test_browsing_an_album_is_not_interrupted_by_late_results(room):
    window, controller, _ = room
    controller._on_smtc(_snapshot(True))
    other = window._albums[3]
    window._preview_album(other)
    bus.artistSongsReady.emit("SZA", [_spotify(1)])
    assert window.queue_panel._source == f"From {other.title}"


def test_list_shows_recent_searches_when_nothing_is_playing(room):
    window, controller, _ = room
    controller._on_smtc(_snapshot(True))
    window._search_chosen(_spotify(7, "Frank Ocean"))
    controller._on_smtc(_snapshot(False))
    assert window.queue_panel._source != "Recently searched"  # a short gap changes nothing
    QTest.qWait(1800)
    assert (window.queue_panel._source, _listed(window)) == ("Recently searched", ["Song 7"])
    controller._on_smtc(_snapshot(True))
    assert window.queue_panel._source != "Recently searched"


def test_search_box_lists_recent_searches(room):
    window, _, spotify = room
    window._search_chosen(_spotify(1))
    window._search_chosen(_spotify(2))
    window._search_chosen(_spotify(1))  # picked again: moves to the top, not listed twice
    window.open_search()
    box = window.search_overlay
    assert [track.title for track in box.results()] == ["Song 1", "Song 2"]
    assert box._showing_recent() and box.height() == box.preferred_height()
    spotify.played.clear()
    QTest.keyClick(box._edit, Qt.Key.Key_Down)
    QTest.keyClick(box._edit, Qt.Key.Key_Down)
    QTest.keyClick(box._edit, Qt.Key.Key_Return)
    assert spotify.played[0][0] == "spotify:track:id2"


def test_recent_searches_survive_a_restart():
    from lumen.services import recent

    recent.add(_spotify(3))
    assert [track.title for track in recent.load()] == ["Song 3"]


def test_an_album_row_plays_in_spotify(room):
    window, _, spotify = room
    row = window._albums[0].tracks[0]
    window.queue_panel.trackActivated.emit(row)
    assert spotify.matched == [(row.title, row.artist, row.album)]


def test_artist_lookup_keeps_only_that_artist_once_each(monkeypatch):
    from lumen.services import spotify_api

    def item(number, name, *artists):
        return {"id": f"t{number}", "name": name, "artists": [{"name": a} for a in artists], "album": {}}

    page = {"tracks": {"items": [item(1, "Kill Bill", "SZA"), item(2, "kill bill", "SZA"),
                                 item(3, "Cover", "Somebody Else"), item(4, "All The Stars", "Kendrick Lamar", "SZA")]}}
    monkeypatch.setattr(spotify_api, "_submit", lambda task: task())
    api = spotify_api.SpotifyAPI()
    monkeypatch.setattr(api, "is_authenticated", lambda: True)
    monkeypatch.setattr(api, "_request", lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda self: page})())
    found = []
    bus.artistSongsReady.connect(lambda artist, tracks: found.append((artist, [t.title for t in tracks])))
    api.artist_songs("SZA")
    app.processEvents()
    assert found == [("SZA", ["Kill Bill", "All The Stars"])]


def _card(name: str) -> Album:
    return Album(id=f"artist-{name.split()[0]}", title=name, artist=name, source="artist")


def _browse_frank(room):
    """Spotify is on SZA; the person picks Frank Ocean on the shelf."""
    window, controller, spotify = room
    controller._on_smtc(_snapshot(True))
    bus.myArtistsReady.emit([_card("SZA"), _card("Frank Ocean")], "top")
    window._preview_album(window.coverflow.albums()[1])
    QTest.qWait(500)
    assert "Frank Ocean" in spotify.asked
    songs = [_spotify(number, "Frank Ocean") for number in (1, 2, 3)]
    bus.artistSongsReady.emit("Frank Ocean", songs)
    return songs


def test_the_shelf_shows_your_artists(room):
    window = room[0]
    bus.myArtistsReady.emit([_card("SZA"), _card("Frank Ocean")], "top")
    assert [card.title for card in window.coverflow.albums()] == ["SZA", "Frank Ocean"]
    assert window.coverflow.current_album().caption == "Artist"


def test_clicking_a_song_keeps_the_list_it_came_from(room):
    window, controller, spotify = room
    songs = _browse_frank(room)
    listed = ["Song 1", "Song 2", "Song 3"]
    assert (window.queue_panel.source_label(), _listed(window)) == ("Songs by Frank Ocean", listed)
    window.queue_panel.trackActivated.emit(songs[1])
    assert spotify.played == [("spotify:track:id2", ["spotify:track:id3"])]
    for title, artist, row in (("Snooze", "SZA", 1),  # Spotify has not switched yet
                               ("Song 2", "Frank Ocean", 1), ("Song 3", "Frank Ocean", 2)):
        controller._on_smtc(_snapshot(True, title, artist))
        assert (window.queue_panel.source_label(), _listed(window)) == ("Songs by Frank Ocean", listed)
        assert window.queue_panel._index == row
    assert window.coverflow.current_album().title == "Frank Ocean"


def test_the_kept_list_is_dropped_when_something_else_plays(room):
    window, controller, _ = room
    songs = _browse_frank(room)
    window.queue_panel.trackActivated.emit(songs[0])
    controller._on_smtc(_snapshot(True, "Song 1", "Frank Ocean"))
    controller._on_smtc(_snapshot(True, "Kill Bill", "SZA"))
    assert window.queue_panel.source_label() != "Songs by Frank Ocean"


def test_double_clicking_an_artist_plays_them(room):
    window, _, spotify = room
    songs = _browse_frank(room)
    window.coverflow.albumActivated.emit(window.coverflow.albums()[1])
    assert spotify.played == [("spotify:track:id1", [f"spotify:track:{s.id}" for s in songs[1:]])]


def test_artists_come_from_liked_songs_until_top_artists_are_allowed(monkeypatch):
    from lumen.services import spotify_api

    liked = [{"track": {"artists": [{"id": artist, "name": artist}], "album": {"images": []}}}
             for artist in ("Aaa", "Bbb", "Bbb")]

    def answer(path, params):
        if path == "me/top/artists":
            return 403, {}
        if path == "me/tracks":
            return 200, {"items": liked if not params["offset"] else []}
        return 200, {"images": [{"url": f"https://img/{path[-3:]}"}]}

    def request(generation, method, path, params=None):
        status, body = answer(path, params)
        return type("R", (), {"status_code": status, "json": lambda self: body})()

    monkeypatch.setattr(spotify_api, "_submit", lambda task: task())
    api = spotify_api.SpotifyAPI()
    monkeypatch.setattr(api, "is_authenticated", lambda: True)
    monkeypatch.setattr(api, "_request", request)
    found = []
    bus.myArtistsReady.connect(lambda cards, source: found.append((source, [(c.title, c.artwork_url) for c in cards])))
    api.my_artists()
    app.processEvents()
    assert found == [("liked", [("Bbb", "https://img/Bbb"), ("Aaa", "https://img/Aaa")])]
