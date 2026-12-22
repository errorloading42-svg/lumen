"""Songs picked from Lumen's search, newest first, kept between runs."""
from __future__ import annotations

import json

from lumen import config
from lumen.models import Track
from lumen.services import _write_json

_LIMIT = 20


def _path():
    return config.APP_DIR / "recent_searches.json"


def load() -> list[Track]:
    try:
        rows = json.loads(_path().read_text(encoding="utf-8"))
        return [track for row in rows[:_LIMIT] if (track := Track.from_dict(row)).id and track.title]
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return []


def add(track: Track) -> list[Track]:
    """Put ``track`` first, dropping an older copy, and return the new list."""
    key = (track.title.casefold(), track.artist.casefold())
    tracks = [track, *(row for row in load() if (row.title.casefold(), row.artist.casefold()) != key)][:_LIMIT]
    try:
        config.ensure_dirs()
        _write_json(_path(), [row.to_dict() for row in tracks])
    except OSError:
        pass  # history is a convenience; playing the song matters more
    return tracks
