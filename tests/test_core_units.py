"""Unit tests for shared models, config and pure helpers."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumen.models import (Album, LyricDoc, LyricLine, Palette, PlaybackState,  # noqa: E402
                          Track, ms_to_clock, norm_key)
from lumen.theme import rgba  # noqa: E402


def test_ms_to_clock():
    assert ms_to_clock(0) == "0:00"
    assert ms_to_clock(59_000) == "0:59"
    assert ms_to_clock(200_000) == "3:20"
    assert ms_to_clock(3_723_000) == "1:02:03"
    assert ms_to_clock(-50) == "0:00"


def test_track_roundtrip_and_labels():
    t = Track(id="1", title="Blinding Lights", artist="The Weeknd", album="After Hours",
              duration_ms=200_000, year="2020")
    assert t.duration_label == "3:20"
    assert t.artist_album == "The Weeknd — After Hours"
    assert Track.from_dict(t.to_dict()) == t


def test_album_roundtrip():
    tracks = [Track(id=f"t{i}", title=f"Song {i}", artist="A", album="B") for i in range(3)]
    a = Album(id="al", title="B", artist="A", year="2020", artwork_url="http://x/y.jpg", tracks=tracks)
    assert a.caption == "2020 · Album"
    b = Album.from_dict(a.to_dict())
    assert b.id == "al" and len(b.tracks) == 3 and b.tracks[2].title == "Song 2"
    assert Album(id="x", title="T", artist="A").caption == "Album"


def test_playback_state_roundtrip():
    st = PlaybackState(track=Track(id="1", title="T", artist="A"), is_playing=True,
                       position_ms=1200, duration_ms=200_000, source="demo")
    back = PlaybackState.from_dict({**st.__dict__, "track": st.track.to_dict()})
    assert back.is_playing and back.track.title == "T" and back.position_ms == 1200


def test_norm_key():
    assert norm_key("The Weeknd", "After Hours") == "the-weeknd-after-hours"
    assert norm_key("SZA", "SOS") == "sza-sos"
    assert norm_key("", "  ") == ""


def test_palette_defaults():
    p = Palette()
    assert len(p.as_list()) == 5
    assert p.as_list()[0] == p.primary
    d = p.as_dict()
    assert d["mood"] == "warm"


def test_rgba():
    c = rgba((10, 20, 30), 0.5)
    assert (c.red(), c.green(), c.blue()) == (10, 20, 30)
    assert 120 <= c.alpha() <= 130


def test_config_roundtrip(tmp_path, monkeypatch):
    from lumen import config as cfg

    app = tmp_path / "Lumen"
    cache = app / "cache"
    for name, path in {
        "APP_DIR": app,
        "CACHE_DIR": cache,
        "ARTWORK_CACHE": cache / "artwork",
        "CATALOG_CACHE": cache / "catalog.json",
        "LYRICS_CACHE": cache / "lyrics",
        "TOKEN_FILE": app / "spotify_token.json",
        "SETTINGS_FILE": app / "settings.json",
    }.items():
        monkeypatch.setattr(cfg, name, path)
    monkeypatch.setattr(cfg, "_settings", None)
    assert cfg.get("edge_thickness") == 18
    cfg.save_settings({"edge_thickness": 30, "wallpaper": True})
    cfg._settings = None  # force re-read from disk
    assert cfg.get("edge_thickness") == 30
    assert cfg.get("wallpaper") is True


def test_lrc_parser():
    from lumen.services.lyrics import parse_lrc

    text = (
        "[ar:Artist]\n[offset:100]\n"
        "[00:01.00]First line\n"
        "[00:12.50][00:52.500]Chorus line\n"
        "[01:02.25]Last line\n"
    )
    lines = parse_lrc(text)
    assert [l.time_ms for l in lines] == [1100, 12600, 52600, 62350]
    assert [l.text for l in lines] == ["First line", "Chorus line", "Chorus line", "Last line"]
