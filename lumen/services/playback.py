"""Playback state, local preview queue, and Spotify desktop routing."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from random import shuffle
from time import monotonic

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from lumen import config
from lumen.events import bus
from lumen.models import Album, PlaybackState, Track, norm_key
from lumen.services import app_volume
from lumen.services.artwork import get_artwork_service
from lumen.services.connect import ConnectService, is_this_computer
from lumen.services.smtc import SMTCService, SMTCSnapshot
from lumen.services.spotify_api import SpotifyAPI


_MODES = ("auto", "demo", "spotify")
_REPEAT = {"off": "all", "all": "one", "one": "off"}
_RESTART_MS = 3000
_PREVIEW_IDLE_SECONDS = 5


def _uris_after(track: Track, queue) -> list[str]:
    """Spotify URIs of the rows listed below ``track``, so playback carries on down the list."""
    rows = list(queue or [])
    start = next((i for i, row in enumerate(rows) if row.id == track.id), len(rows))
    return [f"spotify:track:{row.id}" for row in rows[start+1:] if row.source == "spotify"]


def _mode(mode: str) -> str:
    return mode if mode in _MODES else "auto"


def _volume(value) -> int:
    try:
        return max(0, min(100, int(value)))
    except (ValueError, TypeError, OverflowError):
        return 70


def _identity(track: Track | None) -> tuple | None:
    if track is None:
        return None
    return track.source, track.id or norm_key(track.title, track.artist, track.album)


class PlaybackController(QObject):
    stateChanged = Signal(object)
    trackChanged = Signal(object)
    positionChanged = Signal(int)
    queueChanged = Signal(object, int)

    def __init__(self, parent=None, *, spotify_api: SpotifyAPI | None = None):
        super().__init__(parent)
        self.spotify = spotify_api if spotify_api is not None else SpotifyAPI(self)
        self.smtc = SMTCService(self)
        self.smtc.snapshotChanged.connect(self._on_smtc)
        self.connect = ConnectService(self.spotify, self)  # used while another device plays
        self.connect.snapshotChanged.connect(self._on_connect)
        self.connect.ended.connect(self.stop_casting)
        self._snapshot: SMTCSnapshot | None = None
        self._source_mode = _mode(config.get("source_mode"))
        self._mode = "smtc" if self._source_mode == "spotify" else "demo"
        self._volume = _volume(config.get("volume"))
        self._started = False
        self._autoplay_pending = bool(config.get("demo_autoplay"))
        self._awaiting_smtc = False
        # Spotify's own level. Windows calls take a few ms, so they run off the UI thread.
        self._remote_volume: int | None = None
        self._volume_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lumen-volume")
        self._volume_read: Future | None = None
        self._volume_read_at = 0.0

        self._tracks: list[Track] = []
        self._index = -1
        self._playing = False
        self._position = 0
        self._shuffle = False
        self._repeat = "off"
        self._shuffle_deck: list[int] = []
        self._shuffle_history: list[int] = []
        self._shuffle_cursor = -1
        self._last_tick = monotonic()

        self._audio = QAudioOutput(self)
        self._audio.setVolume(self._volume / 100)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._use_preview = False
        self._preview_failed = False
        self._last_progress = 0.0
        self._last_media_position = 0
        self._seek_when_ready: int | None = None
        self._player.mediaStatusChanged.connect(self._media_status)
        self._player.errorOccurred.connect(self._media_error)
        self._player.durationChanged.connect(self._media_duration)
        self._player.seekableChanged.connect(self._apply_media_seek)

        self._tick_timer = QTimer(self)
        self._tick_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick_timer.setInterval(250)
        self._tick_timer.timeout.connect(self._tick)
        self._volume_timer = QTimer(self)
        self._volume_timer.setSingleShot(True)
        self._volume_timer.setInterval(300)
        self._volume_timer.timeout.connect(self._save_volume)

        self._announced_state: PlaybackState | None = None
        self._announced_queue: tuple[list[Track], int] | None = None
        self._announced_mode = ""
        bus.catalogLoaded.connect(self._refresh_demo_tracks)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        # In auto mode, hear from Windows first so a demo preview never starts over Spotify.
        self._awaiting_smtc = self._source_mode == "auto"
        if self._awaiting_smtc:
            QTimer.singleShot(1500, self._stop_awaiting_smtc)
        self.smtc.start()
        self._last_tick = monotonic()
        self._tick_timer.start()
        self._apply_mode()
        self._maybe_autoplay()
        self._publish(position=True)

    def shutdown(self) -> None:
        self._started = False
        self._tick_timer.stop()
        if self._volume_timer.isActive():
            self._volume_timer.stop()
            self._save_volume()
        self._playing = False
        self._stop_media()
        self._volume_read = None
        self._volume_worker.shutdown(wait=False)
        self.connect.stop()
        self.smtc.stop()
        self._snapshot = None
        self.spotify.shutdown()

    def _demo_track(self) -> Track | None:
        return self._tracks[self._index] if 0 <= self._index < len(self._tracks) else None

    def _duration(self) -> int:
        if self._use_preview:
            length = self._player.duration()
            if length > 0:
                return length
        track = self._demo_track()
        return max(0, track.duration_ms) if track is not None else 0

    def _remote_track(self) -> Track | None:
        snap = self._snapshot
        if snap is None or not snap.title:
            return None
        return Track(
            id=f"smtc-{norm_key(snap.artist, snap.album, snap.title)}",
            title=snap.title, artist=snap.artist, album=snap.album,
            duration_ms=snap.duration_ms, artwork_url=snap.artwork_path, source="smtc",
        )

    def state(self) -> PlaybackState:
        if self._mode == "smtc":
            snap = self._snapshot or SMTCSnapshot()
            level = self.connect.volume if self.connect.active else self._remote_volume
            return PlaybackState(
                track=self._remote_track(), is_playing=snap.is_playing,
                position_ms=snap.position_ms, duration_ms=snap.duration_ms,
                shuffle=snap.shuffle, repeat=snap.repeat, volume=level or 0,
                source="smtc", can_next=snap.can_next, can_prev=snap.can_prev,
                can_volume=level is not None,
            )
        track = self._demo_track()
        return PlaybackState(
            track=track, is_playing=self._playing, position_ms=self._position,
            duration_ms=self._duration(), shuffle=self._shuffle, repeat=self._repeat,
            volume=self._volume, source="demo", can_next=self._has_next(), can_prev=track is not None,
        )

    def queue(self) -> tuple[list[Track], int]:
        if self._mode == "smtc":
            track = self._remote_track()
            return ([track], 0) if track is not None else ([], -1)
        return list(self._tracks), self._index

    def _publish(self, *, position: bool = False, force_track: bool = False) -> None:
        state = self.state()
        old = self._announced_state
        queue_state = self.queue()
        old_queue = self._announced_queue
        self._announced_state = state
        self._announced_queue = queue_state
        if self._mode != self._announced_mode:
            self._announced_mode = self._mode
            bus.modeChanged.emit(self._mode)
            bus.sourceLabelChanged.emit("Up next on Spotify" if self._mode == "smtc" else "Up next in Lumen")
        previous = old.track if old else None
        # A cover that arrives late counts as a change, so colours and wallpaper follow it.
        track_changed = (force_track or _identity(state.track) != _identity(previous)
                         or getattr(state.track, "artwork_url", "") != getattr(previous, "artwork_url", ""))
        if track_changed:
            self.trackChanged.emit(state.track)
            bus.trackChanged.emit(state.track)
        if state.track is not None and track_changed:
            get_artwork_service().fetch(state.track.artwork_url)
        if old_queue != queue_state:
            tracks, index = queue_state
            self.queueChanged.emit(tracks, index)
            bus.queueChanged.emit(tracks, index)
        if old is None or replace(old, position_ms=state.position_ms) != state:
            self.stateChanged.emit(state)
            bus.playbackStateChanged.emit(state)
        if position or track_changed:
            self.positionChanged.emit(state.position_ms)
            bus.positionChanged.emit(state.position_ms)

    def set_source_mode(self, mode: str) -> None:
        self._source_mode = _mode(mode)
        self._apply_mode()
        self._maybe_autoplay()

    def current_mode(self) -> str:
        return self._mode

    def _apply_mode(self) -> None:
        snap = self._snapshot
        if self.connect.active or self._source_mode == "spotify":
            wants_smtc = True
        elif self._source_mode == "auto":
            # Only let the Spotify desktop session take over while it is playing,
            # or once it already owns the screen (so pausing inside Lumen doesn't
            # flip back to the demo queue).
            wants_smtc = snap is not None and (
                snap.is_playing or (self._mode == "smtc" and bool(snap.title or snap.status != "closed"))
            )
        else:
            wants_smtc = False
        target = "smtc" if wants_smtc else "demo"
        if self._mode == target:
            return
        self._mode = target
        if target == "smtc":
            if self._use_preview:
                self._player.pause()
        elif self._playing:
            self._resume_demo()
        self._publish(position=True)

    @Slot(object)
    def _on_smtc(self, snapshot: SMTCSnapshot | None) -> None:
        if not self.connect.active:  # another device has the music; this PC's session is stale
            self._follow_snapshot(snapshot)

    def _on_connect(self, snapshot: SMTCSnapshot) -> None:
        if self.connect.active:
            self._follow_snapshot(snapshot)

    def play_on(self, device: dict) -> None:
        """Move playback to a Spotify device picked from the list."""
        if is_this_computer(device):
            self.connect.stop()
            self.connect.transfer(str(device["id"]))
            self._snapshot = None
            self._apply_mode()
            self._publish(position=True)
            return
        self._yield_to_spotify()
        self.connect.start(device)
        self._snapshot = None
        self._apply_mode()
        self._publish(position=True)

    def stop_casting(self) -> None:
        if self.connect.active:
            self.connect.stop()
            self._snapshot = None  # Windows reports the local session again on its next look
            self._apply_mode()
            self._publish(position=True)

    def _transport(self):
        return self.connect if self.connect.active else self.smtc

    def play_context(self, uri: str, offset: str = "") -> bool:
        """Play a playlist in Spotify."""
        if not self.spotify.play_context(uri, offset):
            return False
        self._yield_to_spotify()
        return True

    def _follow_snapshot(self, snapshot: SMTCSnapshot | None) -> None:
        old_mode = self._mode
        self._awaiting_smtc = False
        self._snapshot = snapshot
        self._apply_mode()
        self._maybe_autoplay()
        if old_mode == self._mode == "smtc":
            self._publish(position=True)

    @Slot()
    def _stop_awaiting_smtc(self) -> None:
        if self._awaiting_smtc:
            self._awaiting_smtc = False
            self._maybe_autoplay()

    def _maybe_autoplay(self) -> None:
        if (self._started and self._mode == "demo" and self._autoplay_pending and not self._awaiting_smtc
                and self._demo_track() is not None):
            self._autoplay_pending = False
            self.play()
        elif self._started and self._mode == "demo" and self._playing:
            if not self._use_preview and not self._preview_failed:
                self._resume_demo()

    def set_queue(self, tracks: list[Track], start_index: int = 0, autoplay: bool = False) -> None:
        old = self._demo_track()
        self._tracks = list(tracks)
        self._index = max(0, min(len(self._tracks) - 1, int(start_index))) if self._tracks else -1
        current = self._demo_track()
        preserve = not autoplay and current is not None and _identity(old) == _identity(current)
        if not preserve or (old and current and old.preview_url != current.preview_url):
            self._stop_media()
            self._preview_failed = False
        if not preserve:
            self._position = 0
            self._playing = False
        self._reset_shuffle()
        if autoplay and current is not None:
            self._autoplay_pending = False
            self._playing = True
            self._resume_demo()
        else:
            self._maybe_autoplay()
        self._publish(position=True)

    @Slot(object)
    def _refresh_demo_tracks(self, albums: list[Album]) -> None:
        if not self._tracks:
            return
        hydrated = {track.id: track for album in albums for track in album.tracks}
        old = self._demo_track()
        tracks = [hydrated.get(track.id, track) if track.source == "demo" else track for track in self._tracks]
        if tracks == self._tracks:
            return
        self._tracks = tracks
        current = self._demo_track()
        if (current and old and current.preview_url and not old.preview_url
                and not self._use_preview and self._position < 25000):
            self._preview_failed = False
            if self._playing:
                self._resume_demo()
        self._publish()

    def play_track(self, track: Track, queue: list[Track] | None = None) -> None:
        if track.source == "spotify":
            # Spotify search results always route through Spotify, whatever backend is active.
            uri = f"spotify:track:{track.id}"
            later = _uris_after(track, queue)
            if self.spotify.is_authenticated() and (
                    self.spotify.play_uri(uri, later) if later else self.spotify.play_uri(uri)):
                self._yield_to_spotify()
                return
            if track.id.isascii() and track.id.isalnum() and QDesktopServices.openUrl(QUrl(uri)):
                self._yield_to_spotify()
                return
            bus.toast.emit("Connect Spotify in Settings to play Spotify search results.")
            return
        if (self._mode == "smtc" and self._source_mode == "auto" and track.source == "demo"
                and not (self._snapshot and self._snapshot.is_playing)):
            # Spotify is open but paused; let a demo pick take the stage until it resumes.
            self._source_mode = "demo"
            self._apply_mode()
        if self._mode == "smtc":
            if track.source == "smtc":
                self.play()
                return
            # A catalogue or preview row: ask Spotify to play the real song.
            if self.spotify.is_authenticated() and self.spotify.play_match(track.title, track.artist, track.album):
                return
            bus.toast.emit("Connect Spotify in Settings to play this song in Spotify.")
            return

        tracks = list(queue) if queue is not None else list(self._tracks)
        index = next((i for i, row in enumerate(tracks) if _identity(row) == _identity(track)), -1)
        if index < 0:
            tracks, index = [track], 0
        else:
            tracks[index] = track
        self.set_queue(tracks, index, autoplay=True)

    def _yield_to_spotify(self) -> None:
        if self._mode == "demo":
            self.pause()

    def play_album(self, album: Album) -> None:
        if album.tracks:
            self.play_track(album.tracks[0], album.tracks)

    def _preview_url(self) -> QUrl:
        track = self._demo_track()
        url = QUrl(track.preview_url) if track else QUrl()
        return url if url.scheme() in ("http", "https") and url.host() and not url.userName() else QUrl()

    def _stop_media(self) -> None:
        self._use_preview = False
        self._seek_when_ready = None
        self._player.stop()
        if not self._player.source().isEmpty():
            self._player.setSource(QUrl())

    def _resume_demo(self) -> None:
        if self._mode != "demo" or not self._started or self._demo_track() is None:
            return
        self._last_tick = self._last_progress = monotonic()
        self._last_media_position = self._position
        if self._preview_failed:
            return
        url = self._preview_url()
        if url.isEmpty():
            self._preview_failed = True
            return
        if self._player.source() != url:
            self._use_preview = True
            self._seek_when_ready = self._position if self._position else None
            self._player.setSource(url)
        if self._use_preview and self._playing:
            self._apply_media_seek()
            self._player.play()

    @Slot()
    def _apply_media_seek(self, *_args) -> None:
        if self._use_preview and self._seek_when_ready is not None and self._player.isSeekable():
            duration = self._player.duration()
            if duration > 0:
                position = min(self._seek_when_ready, duration)
                self._seek_when_ready = None
                self._player.setPosition(position)
                self._position = position

    @Slot("qint64")
    def _media_duration(self, _duration: int) -> None:
        if self._use_preview and self._mode == "demo":
            self._apply_media_seek()
            self._publish()

    def _fall_back(self) -> None:
        if not self._use_preview:
            return
        self._preview_failed = True
        self._last_tick = monotonic()
        self._stop_media()
        self._publish(position=True)

    def _media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if self._mode != "demo" or not self._use_preview:
            return
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fall_back()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self._playing:
            self._finish_track()
        elif status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._apply_media_seek()

    def _media_error(self, *_args) -> None:
        if self._mode == "demo":
            self._fall_back()

    @Slot()
    def _tick(self) -> None:
        self._sync_remote_volume()
        if self._mode != "demo":
            return
        now = monotonic()
        if self._playing and self._demo_track() is not None:
            if self._use_preview:
                actual = self._player.position()
                if actual != self._last_media_position:
                    self._last_progress = now
                    self._last_media_position = actual
                if self._seek_when_ready is None:
                    self._position = actual
                if now - self._last_progress > _PREVIEW_IDLE_SECONDS:
                    self._fall_back()
            else:
                self._position += max(0, round((now - self._last_tick) * 1000))
                duration = self._duration()
                if duration and self._position >= duration:
                    self._finish_track()
        self._last_tick = now
        self._publish(position=True)

    def toggle_play(self) -> None:
        if self._mode == "smtc":
            self._transport().play_pause()
        elif self._playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        self._autoplay_pending = False
        if self._mode == "smtc":
            self._transport().play()
        elif self._demo_track() is not None:
            if self._duration() and self._position >= self._duration():
                self._restart()
            self._playing = True
            self._resume_demo()
            self._publish(position=True)

    def pause(self) -> None:
        self._autoplay_pending = False
        if self._mode == "smtc":
            self._transport().pause()
        elif self._playing:
            self._playing = False
            if self._use_preview:
                self._player.pause()
                if self._seek_when_ready is None:
                    self._position = self._player.position()
            self._publish(position=True)

    def seek(self, position_ms: int) -> None:
        position = max(0, int(position_ms))
        if self._mode == "smtc":
            if self._snapshot and self._snapshot.duration_ms:
                position = min(self._snapshot.duration_ms, position)
            self._transport().seek(position)
        elif self._demo_track() is not None:
            duration = self._duration()
            self._position = min(duration, position) if duration else position
            self._last_tick = self._last_progress = monotonic()
            if self._use_preview:
                self._seek_when_ready = self._position
                self._apply_media_seek()
            self._publish(position=True)

    def _restart(self) -> None:
        self._position = 0
        self._last_tick = monotonic()
        if self._use_preview:
            self._seek_when_ready = 0
            self._apply_media_seek()

    def _reset_shuffle(self) -> None:
        self._shuffle_history = [self._index] if self._index >= 0 else []
        self._shuffle_cursor = len(self._shuffle_history) - 1
        self._shuffle_deck = [index for index in range(len(self._tracks)) if index != self._index]
        shuffle(self._shuffle_deck)

    def _has_next(self) -> bool:
        if not self._tracks or self._index < 0:
            return False
        if self._repeat == "all":
            return True
        if self._shuffle:
            return bool(self._shuffle_deck or self._shuffle_cursor + 1 < len(self._shuffle_history))
        return self._index + 1 < len(self._tracks)

    def _next_index(self) -> int | None:
        if not self._has_next():
            return None
        if not self._shuffle:
            return (self._index + 1) % len(self._tracks)
        if self._shuffle_cursor + 1 < len(self._shuffle_history):
            self._shuffle_cursor += 1
            return self._shuffle_history[self._shuffle_cursor]
        if not self._shuffle_deck:
            self._shuffle_deck = [idx for idx in range(len(self._tracks)) if idx != self._index]
            shuffle(self._shuffle_deck)
        index = self._shuffle_deck.pop() if self._shuffle_deck else self._index
        self._shuffle_history = self._shuffle_history[-1023:] + [index]
        self._shuffle_cursor = len(self._shuffle_history) - 1
        return index

    def _change_track(self, index: int) -> None:
        self._stop_media()
        self._preview_failed = False
        self._index = index
        self._position = 0
        self._last_tick = monotonic()
        if self._playing:
            self._resume_demo()
        self._publish(position=True)

    def _finish_track(self) -> None:
        if self._repeat == "one":
            self._change_track(self._index)
            return
        next_index = self._next_index()
        if next_index is not None:
            self._change_track(next_index)
            return
        self._position = self._duration() or self._position
        self._playing = False
        self._publish(position=True)

    def next(self) -> None:
        if self._mode == "smtc":
            self._transport().next()
        elif (index := self._next_index()) is not None:
            self._change_track(index)

    def previous(self) -> None:
        if self._mode == "smtc":
            self._transport().previous()
            return
        if self._demo_track() is None:
            return
        if self._position <= _RESTART_MS:
            if self._shuffle and self._shuffle_cursor > 0:
                self._shuffle_cursor -= 1
                self._change_track(self._shuffle_history[self._shuffle_cursor])
                return
            if not self._shuffle and (self._index > 0 or self._repeat == "all"):
                self._change_track((self._index - 1) % len(self._tracks))
                return
        self.seek(0)

    def set_shuffle(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._mode == "smtc":
            self._transport().set_shuffle(enabled)
        elif self._shuffle != enabled:
            self._shuffle = enabled
            self._reset_shuffle()
            self._publish()

    def toggle_shuffle(self) -> None:
        self.set_shuffle(not self.state().shuffle)

    def cycle_repeat(self) -> None:
        if self._mode == "smtc":
            self._transport().cycle_repeat()
        else:
            self._repeat = _REPEAT[self._repeat]
            self._publish()

    def _sync_remote_volume(self) -> None:
        """Follow Spotify's level, including changes made in Spotify or the Windows mixer."""
        read = self._volume_read
        if read is not None:
            if not read.done():
                return
            self._volume_read = None
            level = read.result()
            if level != self._remote_volume:
                self._remote_volume = level
                self._publish()
        elif self._mode == "smtc" and not self.connect.active and monotonic() >= self._volume_read_at:
            self._volume_read_at = monotonic() + 1.0
            self._volume_read = self._volume_worker.submit(app_volume.get_volume)

    def set_volume(self, value_0_100: int) -> None:
        value = _volume(value_0_100)
        if self.connect.active:
            if self.connect.volume is not None and value != self.connect.volume:
                self.connect.set_volume(value)
                self._publish()
            return
        if self._mode == "smtc":
            if self._remote_volume is not None and value != self._remote_volume:
                self._remote_volume = value
                self._volume_read = None  # a read already under way would be out of date
                self._volume_read_at = monotonic() + 1.0
                self._volume_worker.submit(app_volume.set_volume, value)
                self._publish()
            return
        if value != self._volume:
            self._volume = value
            self._audio.setVolume(value / 100)
            self._volume_timer.start()
            self._publish()

    @Slot()
    def _save_volume(self) -> None:
        config.save_settings({"volume": self._volume})
