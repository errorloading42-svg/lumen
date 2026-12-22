"""Core data models shared by every Lumen subsystem."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


def _clean(s) -> str:
    return "" if s is None else str(s)


@dataclass
class Track:
    id: str
    title: str
    artist: str
    album: str = ""
    album_id: str = ""
    duration_ms: int = 0
    artwork_url: str = ""
    preview_url: str = ""
    year: str = ""
    track_number: int = 0
    source: str = "demo"  # demo | spotify | smtc

    @property
    def duration_label(self) -> str:
        return ms_to_clock(self.duration_ms)

    @property
    def artist_album(self) -> str:
        if self.artist and self.album:
            return f"{self.artist} — {self.album}"
        return self.artist or self.album

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        return cls(
            id=_clean(d.get("id")),
            title=_clean(d.get("title")),
            artist=_clean(d.get("artist")),
            album=_clean(d.get("album")),
            album_id=_clean(d.get("album_id")),
            duration_ms=int(d.get("duration_ms") or 0),
            artwork_url=_clean(d.get("artwork_url")),
            preview_url=_clean(d.get("preview_url")),
            year=_clean(d.get("year")),
            track_number=int(d.get("track_number") or 0),
            source=_clean(d.get("source") or "demo"),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Album:
    id: str
    title: str
    artist: str
    year: str = ""
    artwork_url: str = ""
    tracks: list[Track] = field(default_factory=list)
    source: str = "demo"

    @property
    def caption(self) -> str:
        if self.source == "artist":
            return "Artist"
        if self.source == "liked":
            return "Your library"
        if self.source.startswith("playlist"):
            return "Playlist"
        return f"{self.year} · Album" if self.year else "Album"

    @classmethod
    def from_dict(cls, d: dict) -> "Album":
        tracks = [Track.from_dict(t) for t in (d.get("tracks") or [])]
        return cls(
            id=_clean(d.get("id")),
            title=_clean(d.get("title")),
            artist=_clean(d.get("artist")),
            year=_clean(d.get("year")),
            artwork_url=_clean(d.get("artwork_url")),
            tracks=tracks,
            source=_clean(d.get("source") or "demo"),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "artist": self.artist,
            "year": self.year,
            "artwork_url": self.artwork_url,
            "tracks": [t.to_dict() for t in self.tracks],
            "source": self.source,
        }


@dataclass
class PlaybackState:
    track: Optional[Track] = None
    is_playing: bool = False
    position_ms: int = 0
    duration_ms: int = 0
    shuffle: bool = False
    repeat: str = "off"      # off | all | one
    volume: int = 70         # 0..100
    source: str = "demo"     # demo | spotify | smtc
    can_next: bool = True
    can_prev: bool = True
    can_volume: bool = True  # False while there is nothing whose volume we can set

    @classmethod
    def from_dict(cls, d: dict) -> "PlaybackState":
        track = Track.from_dict(d["track"]) if d.get("track") else None
        return cls(
            track=track,
            is_playing=bool(d.get("is_playing")),
            position_ms=int(d.get("position_ms") or 0),
            duration_ms=int(d.get("duration_ms") or 0),
            shuffle=bool(d.get("shuffle")),
            repeat=_clean(d.get("repeat") or "off"),
            volume=int(d.get("volume") if d.get("volume") is not None else 70),
            source=_clean(d.get("source") or "demo"),
            can_next=bool(d.get("can_next", True)),
            can_prev=bool(d.get("can_prev", True)),
            can_volume=bool(d.get("can_volume", True)),
        )


@dataclass
class LyricLine:
    time_ms: int = -1
    text: str = ""


@dataclass
class LyricDoc:
    track_key: str = ""
    lines: list[LyricLine] = field(default_factory=list)
    synced: bool = True
    source: str = "lrclib"
    instrumental: bool = False


@dataclass
class Palette:
    primary: tuple[int, int, int] = (255, 154, 60)
    secondary: tuple[int, int, int] = (255, 98, 42)
    accent: tuple[int, int, int] = (255, 208, 138)
    glow: tuple[int, int, int] = (255, 140, 52)
    background: tuple[int, int, int] = (18, 14, 10)
    mood: str = "warm"

    def as_dict(self) -> dict:
        return asdict(self)

    def as_list(self) -> list[tuple[int, int, int]]:
        return [self.primary, self.secondary, self.accent, self.glow, self.background]


DEFAULT_PALETTE = Palette()


def ms_to_clock(ms: int) -> str:
    try:
        total = max(0, int(ms) // 1000)
    except Exception:
        total = 0
    m, s = divmod(total, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def norm_key(*parts: str) -> str:
    raw = "|".join((p or "").strip().lower() for p in parts)
    return "".join(ch if ch.isalnum() else "-" for ch in raw).strip("-")
