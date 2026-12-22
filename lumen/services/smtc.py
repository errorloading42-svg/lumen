"""Windows Spotify desktop playback via the system media session manager."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QImage

from lumen import config
from lumen.services import _atomic_write, _emit


try:
    from winsdk.windows.media import MediaPlaybackAutoRepeatMode
    from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as _Manager
    from winsdk.windows.storage.streams import DataReader
except Exception:
    _Manager = None


_POLL = 0.5
_TIMEOUT = 1.5
_MAX_THUMB = 8 * 1024 * 1024
_ART_READS = 6
_REPEAT = {0: "off", 1: "one", 2: "all"}


@dataclass(frozen=True)
class SMTCSnapshot:
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    position_ms: int = 0
    is_playing: bool = False
    status: str = "closed"
    artwork_path: str = ""
    shuffle: bool = False
    repeat: str = "off"
    can_next: bool = False
    can_prev: bool = False
    app_id: str = ""
    art_reads: int = 0


def _ms(delta) -> int:
    return int(delta.total_seconds() * 1000)


def _spotify_session(manager):
    candidates = []
    for session in manager.get_sessions():
        if "spotify" not in session.source_app_user_model_id.casefold():
            continue
        try:
            status = session.get_playback_info().playback_status.name.lower()
        except Exception:
            continue
        if status != "closed":
            candidates.append((status == "playing", session))
    return max(candidates, key=lambda entry: entry[0])[1] if candidates else None


async def _thumbnail(reference) -> str:
    if reference is None:
        return ""
    stream = await reference.open_read_async()
    try:
        size = int(stream.size)
        if not 0 < size <= _MAX_THUMB:
            return ""
        reader = DataReader(stream)
        try:
            loaded = await reader.load_async(size)
            if loaded != size:
                return ""
            data = bytes(memoryview(reader.read_buffer(size)))
        finally:
            reader.detach_stream()
            reader.close()
    finally:
        stream.close()
    if QImage.fromData(data).isNull():
        return ""
    # Named by content, so a stale cover can never stick to the wrong album.
    path = config.ARTWORK_CACHE / f"smtc-{sha256(data).hexdigest()}.img"
    if path.is_file():
        return str(path)
    _atomic_write(path, data)
    return str(path)


async def _read_snapshot(session, previous: SMTCSnapshot | None) -> SMTCSnapshot:
    info = session.get_playback_info()
    timeline = session.get_timeline_properties()
    status = info.playback_status.name.lower()
    playing = status == "playing"
    app_id = session.source_app_user_model_id
    previous = previous if previous and previous.app_id == app_id else SMTCSnapshot()
    duration = max(0, _ms(timeline.end_time - timeline.start_time))
    position = max(0, _ms(timeline.position - timeline.start_time))
    if playing:
        try:
            updated = timeline.last_updated_time
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - updated).total_seconds()
            if 0 < elapsed < 86400:
                position += int(elapsed * max(0, info.playback_rate or 1.0) * 1000)
        except (TypeError, AttributeError, ValueError, OverflowError):
            pass
    if duration:
        position = min(duration, position)

    title, artist, album, art = previous.title, previous.artist, previous.album, previous.artwork_path
    reads = previous.art_reads
    try:
        media = await asyncio.wait_for(session.try_get_media_properties_async(), _TIMEOUT)
        if media:
            title, artist, album = media.title or "", media.artist or "", media.album_title or ""
            if (title, artist, album) != (previous.title, previous.artist, previous.album):
                art, reads = "", 0
            # Spotify can publish the new title a moment before the new cover, so look a few times.
            if title and (not art or reads < _ART_READS):
                reads += 1
                try:
                    art = await asyncio.wait_for(_thumbnail(media.thumbnail), _TIMEOUT) or art
                except Exception:
                    pass
    except Exception:
        pass

    repeat = info.auto_repeat_mode
    return SMTCSnapshot(
        title=title, artist=artist, album=album, duration_ms=duration, position_ms=position,
        is_playing=playing, status=status, artwork_path=art, shuffle=bool(info.is_shuffle_active),
        repeat=_REPEAT.get(int(repeat), "off") if repeat is not None else previous.repeat,
        can_next=bool(info.controls.is_next_enabled), can_prev=bool(info.controls.is_previous_enabled),
        app_id=app_id, art_reads=min(reads, _ART_READS),
    )


async def _command(session, command: str, arg) -> None:
    simple = {
        "play": session.try_play_async,
        "pause": session.try_pause_async,
        "toggle": session.try_toggle_play_pause_async,
        "next": session.try_skip_next_async,
        "previous": session.try_skip_previous_async,
    }
    if command in simple:
        operation = simple[command]()
    elif command == "seek":
        timeline = session.get_timeline_properties()
        ticks = int(timeline.start_time.total_seconds() * 10_000_000) + arg * 10_000
        operation = session.try_change_playback_position_async(ticks)
    elif command == "shuffle":
        operation = session.try_change_shuffle_active_async(arg)
    elif command == "repeat":
        current = session.get_playback_info().auto_repeat_mode
        repeat = {
            MediaPlaybackAutoRepeatMode.NONE: MediaPlaybackAutoRepeatMode.LIST,
            MediaPlaybackAutoRepeatMode.LIST: MediaPlaybackAutoRepeatMode.TRACK,
            MediaPlaybackAutoRepeatMode.TRACK: MediaPlaybackAutoRepeatMode.NONE,
        }.get(current, MediaPlaybackAutoRepeatMode.LIST)
        operation = session.try_change_auto_repeat_mode_async(repeat)
    else:
        return
    await asyncio.wait_for(operation, _TIMEOUT)


async def _watch(signal, generation: int, stop: Event, commands: Queue) -> None:
    manager = session = snapshot = None
    next_poll = 0.0
    while not stop.is_set():
        now = monotonic()
        if now >= next_poll:
            try:
                if manager is None:
                    manager = await asyncio.wait_for(_Manager.request_async(), _TIMEOUT)
                session = _spotify_session(manager)
                snapshot = await _read_snapshot(session, snapshot) if session is not None else None
                next_poll = max(now + _POLL, monotonic())
            except Exception:
                manager = session = snapshot = None
                next_poll = monotonic() + 2
            if not stop.is_set():
                _emit(signal, generation, snapshot)
        try:
            name, value = commands.get_nowait()
        except Empty:
            await asyncio.sleep(0.05)
        else:
            if session is not None and not stop.is_set():
                try:
                    await _command(session, name, value)
                    next_poll = 0.0
                except Exception:
                    pass


def _run(signal, generation: int, stop: Event, commands: Queue) -> None:
    try:
        asyncio.run(_watch(signal, generation, stop, commands))
    except Exception:
        if not stop.is_set():
            _emit(signal, generation, None)


class SMTCService(QObject):
    snapshotChanged = Signal(object)
    _snapshot_ready = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._snapshot: SMTCSnapshot | None = None
        self._stop: Event | None = None
        self._commands: Queue | None = None
        self._generation = 0
        self._snapshot_ready.connect(self._on_snapshot, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        if self._stop is not None or _Manager is None:
            return
        self._generation += 1
        self._stop, self._commands = Event(), Queue(maxsize=24)
        Thread(target=_run, name="lumen-smtc", daemon=True,
               args=(self._snapshot_ready, self._generation, self._stop, self._commands)).start()

    def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
        self._generation += 1
        self._stop = self._commands = None
        self._snapshot = None

    @Slot(int, object)
    def _on_snapshot(self, generation: int, snapshot: SMTCSnapshot | None) -> None:
        if generation == self._generation:
            self._snapshot = snapshot
            self.snapshotChanged.emit(snapshot)

    def available(self) -> bool:
        return self._snapshot is not None

    def snapshot(self) -> SMTCSnapshot | None:
        return self._snapshot

    def _queue(self, command: str, value=None) -> None:
        if self._commands is not None and self.available():
            try:
                self._commands.put_nowait((command, value))
            except Full:
                pass

    def play_pause(self) -> None:
        self._queue("toggle")

    def play(self) -> None:
        self._queue("play")

    def pause(self) -> None:
        self._queue("pause")

    def next(self) -> None:
        self._queue("next")

    def previous(self) -> None:
        self._queue("previous")

    def seek(self, ms: int) -> None:
        self._queue("seek", max(0, int(ms)))

    def set_shuffle(self, enabled: bool) -> None:
        self._queue("shuffle", bool(enabled))

    def cycle_repeat(self) -> None:
        self._queue("repeat")

    def set_volume(self, value: int) -> None:
        # SMTC does not expose per-session volume.
        return
