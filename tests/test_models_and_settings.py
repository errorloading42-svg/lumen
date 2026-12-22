"""Models, LRC parsing, settings persistence and the project layout.

No network, no GUI.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumen.models import Album, PlaybackState, Track, ms_to_clock, norm_key  # noqa: E402


# --- models -----------------------------------------------------------------

def _track(**overrides) -> Track:
    values = dict(
        id="t1", title="Nights", artist="Frank Ocean", album="Blonde", album_id="a1",
        duration_ms=307_000, artwork_url="https://example.invalid/a.jpg",
        preview_url="https://example.invalid/p.m4a", year="2016", track_number=9, source="spotify",
    )
    values.update(overrides)
    return Track(**values)


def test_track_survives_json_with_every_field_set():
    track = _track(title="Café — ナイツ")
    assert Track.from_dict(json.loads(json.dumps(track.to_dict()))) == track


def test_track_from_dict_fills_missing_and_null_values():
    track = Track.from_dict({"id": 7, "title": None, "duration_ms": None, "source": "", "extra": 1})
    assert (track.id, track.title, track.artist) == ("7", "", "")
    assert (track.duration_ms, track.track_number, track.source) == (0, 0, "demo")


@pytest.mark.parametrize("artist, album, expected", [
    ("SZA", "SOS", "SZA — SOS"),
    ("SZA", "", "SZA"),
    ("", "SOS", "SOS"),
    ("", "", ""),
])
def test_track_artist_album_label(artist, album, expected):
    assert _track(artist=artist, album=album).artist_album == expected


def test_album_survives_json_with_tracks():
    album = Album(id="a1", title="Blonde", artist="Frank Ocean", year="2016",
                  tracks=[_track(), _track(id="t2", track_number=10)], source="spotify")
    assert Album.from_dict(json.loads(json.dumps(album.to_dict()))) == album


@pytest.mark.parametrize("payload", [{}, {"tracks": None}])
def test_album_from_dict_without_tracks(payload):
    album = Album.from_dict(payload)
    assert album.tracks == [] and album.source == "demo"


def test_playback_state_from_nested_dict_keeps_falsy_values():
    state = PlaybackState.from_dict({
        "track": _track().to_dict(), "volume": 0, "repeat": "one",
        "can_next": False, "can_prev": False,
    })
    assert state.track == _track()
    assert (state.volume, state.repeat, state.can_next, state.can_prev) == (0, "one", False, False)


def test_playback_state_defaults():
    assert PlaybackState.from_dict({}) == PlaybackState()


@pytest.mark.parametrize("milliseconds, expected", [
    (0, "0:00"),
    (999, "0:00"),
    (1_000, "0:01"),
    (60_000, "1:00"),
    (3_599_999, "59:59"),
    (3_600_000, "1:00:00"),
    (36_061_000, "10:01:01"),
    (-5_000, "0:00"),
    (None, "0:00"),
    ("bad", "0:00"),
])
def test_ms_to_clock(milliseconds, expected):
    assert ms_to_clock(milliseconds) == expected


@pytest.mark.parametrize("parts, expected", [
    (("The Weeknd", "After Hours"), "the-weeknd-after-hours"),
    (("  SZA ", "SOS"), "sza-sos"),
    (("AC/DC", "T.N.T."), "ac-dc-t-n-t"),
    (("Beyoncé",), "beyoncé"),
    (("", None), ""),
    ((), ""),
])
def test_norm_key(parts, expected):
    assert norm_key(*parts) == expected


@pytest.mark.parametrize("hostile", ["..\\..\\evil", "../../evil", 'a:b*c?"<>|d'])
def test_norm_key_is_safe_as_a_file_name(hostile):
    assert not set(norm_key(hostile)) & set('\\/:*?"<>|.')


# --- lyrics -----------------------------------------------------------------

@pytest.fixture
def parse_lrc():
    return pytest.importorskip("lumen.services.lyrics").parse_lrc


def _pairs(lines):
    return [(line.time_ms, line.text) for line in lines]


def test_lrc_fraction_widths_and_separators(parse_lrc):
    text = "[00:01]a\n[00:02.5]b\n[00:03.25]c\n[00:04.125]d\n[00:05:50]e\n[100:00.00]f"
    assert [time for time, _ in _pairs(parse_lrc(text))] == [
        1_000, 2_500, 3_250, 4_125, 5_500, 6_000_000]


def test_lrc_multi_stamp_lines_expand_in_time_order(parse_lrc):
    text = "[00:30.00][00:10.00] [00:50.00]hook\n[00:20.00]verse"
    assert _pairs(parse_lrc(text)) == [
        (10_000, "hook"), (20_000, "verse"), (30_000, "hook"), (50_000, "hook")]


# The sign convention below pins current behaviour: a positive offset delays lines.
@pytest.mark.parametrize("tag, expected", [
    ("[offset:+500]", [1_500, 2_500]),
    ("[offset:500]", [1_500, 2_500]),
    ("[offset:-500]", [500, 1_500]),
    ("[OFFSET:-1500]", [0, 500]),
])
def test_lrc_offset_applies_to_every_stamp_and_never_goes_negative(parse_lrc, tag, expected):
    assert [time for time, _ in _pairs(parse_lrc(f"{tag}\n[00:01.00][00:02.00]x"))] == expected


def test_lrc_offset_after_the_lyrics_still_applies(parse_lrc):
    assert _pairs(parse_lrc("[00:01.00]x\n[offset:250]")) == [(1_250, "x")]


def test_lrc_skips_metadata_and_untimed_text(parse_lrc):
    text = "\ufeff[ti:Song]\r\n[ar:Artist]\r\n[length:03:20]\r\nloose text\r\n[00:01.00]kept [x]\r\n"
    assert _pairs(parse_lrc(text)) == [(1_000, "kept [x]")]


def test_lrc_empty_input(parse_lrc):
    assert parse_lrc("") == []


# --- config -----------------------------------------------------------------

@pytest.fixture
def config(tmp_path, monkeypatch):
    """lumen.config with every on-disk path redirected away from %APPDATA%."""
    from lumen import config as module

    app_dir = tmp_path / "Lumen"
    cache = app_dir / "cache"
    for name, path in {
        "APP_DIR": app_dir,
        "CACHE_DIR": cache,
        "ARTWORK_CACHE": cache / "artwork",
        "CATALOG_CACHE": cache / "catalog.json",
        "LYRICS_CACHE": cache / "lyrics",
        "TOKEN_FILE": app_dir / "spotify_token.json",
        "SETTINGS_FILE": app_dir / "settings.json",
    }.items():
        monkeypatch.setattr(module, name, path)
    monkeypatch.setattr(module, "_settings", None)
    return module


def _reload(config):
    config._settings = None
    return config.get_settings()


def test_config_first_read_returns_defaults_and_creates_folders(config):
    assert config.get_settings() == config.DEFAULT_SETTINGS
    assert config.LYRICS_CACHE.is_dir() and config.ARTWORK_CACHE.is_dir()


def test_config_saves_merge_and_survive_reload(config):
    config.save_settings({"volume": 0, "wallpaper": True})
    config.save_settings({"liked": ["t1", "t2"]})
    settings = _reload(config)
    assert (settings["volume"], settings["wallpaper"], settings["liked"]) == (0, True, ["t1", "t2"])
    assert settings["edge_thickness"] == config.DEFAULT_SETTINGS["edge_thickness"]


def test_config_returned_copies_cannot_mutate_the_store(config):
    config.get_settings()["liked"].append("leak")
    config.save_settings({"volume": 10})["liked"].append("leak")
    assert config.get_settings()["liked"] == []
    assert config.DEFAULT_SETTINGS["liked"] == []


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", ""])
def test_config_damaged_file_falls_back_to_defaults(config, content):
    config.ensure_dirs()
    config.SETTINGS_FILE.write_text(content, encoding="utf-8")
    assert config.get_settings() == config.DEFAULT_SETTINGS


def test_config_reset_restores_defaults_on_disk(config):
    config.save_settings({"clock": False})
    config.reset_settings()
    assert _reload(config) == config.DEFAULT_SETTINGS


def test_config_save_broadcasts_the_new_settings(config):
    from lumen.events import bus

    seen = []
    bus.settingsChanged.connect(seen.append)
    try:
        config.save_settings({"edge_glow": 5})
    finally:
        bus.settingsChanged.disconnect(seen.append)
    assert [settings["edge_glow"] for settings in seen] == [5]


# --- project layout ---------------------------------------------------------

SOURCE_FILES = [
    "models.py", "events.py", "config.py", "theme.py", "app.py",
    "services/__init__.py", "services/artwork.py", "services/catalog.py", "services/smtc.py",
    "services/lyrics.py", "services/playback.py", "services/spotify_api.py",
    "services/palette.py", "services/audio.py",
    "overlays/__init__.py", "overlays/edge_light.py", "overlays/tray.py",
    "ui/__init__.py", "ui/glass.py", "ui/coverflow.py", "ui/queue_panel.py", "ui/player_bar.py",
    "ui/clock.py", "ui/lyrics_view.py", "ui/search_overlay.py", "ui/settings_panel.py",
    "ui/main_window.py",
]


@pytest.mark.parametrize("relative", SOURCE_FILES)
def test_source_file_exists(relative):
    path = ROOT / "lumen" / relative
    assert path.is_file() and path.stat().st_size > 0
