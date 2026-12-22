"""LRCLIB lyrics with asynchronous lookup and a local document cache."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import re
from time import monotonic

import requests
from PySide6.QtCore import QObject, Qt, Signal, Slot

from lumen import config
from lumen.events import bus
from lumen.models import LyricDoc, LyricLine, Track, norm_key
from lumen.services import _emit, _submit, _write_json


_BASE = "https://lrclib.net/api"
_STAMP = re.compile(r"\[(\d{1,4}):([0-5]\d)(?:[.:](\d{1,3}))?\]")
_OFFSET = re.compile(r"^\s*\[offset:([+-]?\d{1,8})\]\s*$", re.MULTILINE | re.IGNORECASE)
_FEATURE = re.compile(r"\s*[\[(](?:feat\.?|ft\.?|featuring)\s.+$", re.IGNORECASE)


def parse_lrc(text: str) -> list[LyricLine]:
    text = text.lstrip("\ufeff")
    offset_match = _OFFSET.search(text)
    offset = int(offset_match[1]) if offset_match else 0
    parsed: list[LyricLine] = []
    for row in text.splitlines():
        row = row.strip()
        stamps = []
        while match := _STAMP.match(row):
            minutes, seconds, fraction = match.groups()
            stamps.append((int(minutes) * 60 + int(seconds)) * 1000 + int((fraction or "").ljust(3, "0")))
            row = row[match.end():].lstrip()
        if row:
            parsed.extend(LyricLine(max(0, stamp + offset), row) for stamp in stamps)
    parsed.sort(key=lambda line: line.time_ms)
    return parsed


def _track_key(track: Track | None) -> str:
    key = norm_key(track.title, track.artist, track.album) if track and track.title and track.artist else ""
    if len(key.encode("utf-8", errors="replace")) > 150:
        return sha256(key.encode("utf-8", errors="replace")).hexdigest()
    return key


def _load(key: str) -> LyricDoc | None:
    try:
        path = config.LYRICS_CACHE / f"{key}.json"
        if path.stat().st_size > 1024 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        if value["track_key"] != key:
            return None
        value["lines"] = [LyricLine(**line) for line in value["lines"]]
        return LyricDoc(**value)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _document(data, key: str) -> LyricDoc | None:
    if not isinstance(data, dict):
        return None
    if data.get("instrumental") is True:
        return LyricDoc(track_key=key, synced=False, instrumental=True)
    synced = data.get("syncedLyrics")
    if isinstance(synced, str) and (lines := parse_lrc(synced)):
        return LyricDoc(track_key=key, lines=lines)
    plain = data.get("plainLyrics")
    if isinstance(plain, str):
        lines = [LyricLine(-1, row.strip()) for row in plain.splitlines() if row.strip()]
        if lines:
            return LyricDoc(track_key=key, lines=lines, synced=False)
    return None


def _request(endpoint: str, params: dict):
    try:
        response = requests.get(
            f"{_BASE}/{endpoint}", params=params, timeout=6,
            headers={"User-Agent": "Lumen/1.0 Windows desktop lyrics client"},
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def _lookup(track: Track, key: str) -> LyricDoc | None:
    names = {"track_name": track.title, "artist_name": track.artist}
    exact = dict(names)
    if track.album:
        exact["album_name"] = track.album
    if track.duration_ms > 0:
        exact["duration"] = round(track.duration_ms / 1000)
    fallback = _document(_request("get", exact), key)
    if fallback and (fallback.synced or fallback.instrumental):
        return fallback

    title = _FEATURE.sub("", track.title)
    names["track_name"] = title
    matches = _request("search", names)
    if isinstance(matches, list):
        for item in matches[:100]:
            if not isinstance(item, dict):
                continue
            candidate_title = _FEATURE.sub("", str(item.get("trackName") or ""))
            candidate_artist = str(item.get("artistName") or "")
            if norm_key(candidate_title) != norm_key(title) or norm_key(candidate_artist) != norm_key(track.artist):
                continue
            doc = _document(item, key)
            if doc and doc.synced:
                return doc
            if fallback is None:
                fallback = doc
    return fallback


class LyricsService(QObject):
    _finished = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current = ""
        self._pending: set[str] = set()
        self._misses: dict[str, float] = {}
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    def fetch(self, track: Track | None) -> None:
        key = _track_key(track)
        changed = key != self._current
        self._current = key
        if changed or (not key):
            bus.lyricsChanged.emit(None)
        if not key or track is None or key in self._pending or monotonic() < self._misses.get(key, 0):
            return
        self._pending.add(key)
        finished = self._finished

        def work():
            result = _load(key)
            if result is None:
                result = _lookup(track, key)
                if result:
                    try:
                        _write_json(config.LYRICS_CACHE / f"{key}.json", asdict(result))
                    except OSError:
                        pass
            _emit(finished, key, result)

        _submit(work)

    def cached(self, track: Track) -> LyricDoc | None:
        key = _track_key(track)
        return _load(key) if key else None

    @Slot(str, object)
    def _on_finished(self, key: str, result: LyricDoc | None) -> None:
        self._pending.discard(key)
        if result is None:
            if len(self._misses) >= 256:
                self._misses.pop(next(iter(self._misses)))
            self._misses[key] = monotonic() + 60
        if key == self._current:
            bus.lyricsChanged.emit(result)
