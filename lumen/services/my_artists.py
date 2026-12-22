"""The last artist shelf fetched from Spotify, so it is there the moment Lumen opens."""
from __future__ import annotations

import json

from lumen import config
from lumen.models import Album
from lumen.services import _write_json


def _path():
    return config.APP_DIR / "my_artists.json"


def load() -> list[Album]:
    try:
        rows = json.loads(_path().read_text(encoding="utf-8"))
        return [card for row in rows if (card := Album.from_dict(row)).id and card.title]
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return []


def save(cards: list[Album]) -> None:
    try:
        config.ensure_dirs()
        _write_json(_path(), [card.to_dict() for card in cards])
    except OSError:
        pass


def clear() -> None:
    try:
        _path().unlink(missing_ok=True)
    except OSError:
        pass
