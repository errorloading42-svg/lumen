"""Playback-synchronised energy envelope for visual effects."""
from __future__ import annotations

import hashlib
import math
import time

from PySide6.QtCore import QObject, QTimer, Signal

from lumen.events import bus


class ReactiveEnergy(QObject):
    energyChanged = Signal(float)
    beat = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._running = False
        self._playing = False
        self._mode = "auto"
        self._position = 0
        self._position_at = time.monotonic()
        self._bpm = 118
        self._last_beat = -1
        bus.playbackStateChanged.connect(self._state_changed)
        bus.positionChanged.connect(self._position_changed)
        bus.trackChanged.connect(self._track_changed)

    def start(self) -> None:
        self._running = True
        if self._playing:
            self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self._emit_energy(0.0)

    def set_mode(self, mode: str) -> None:
        self._mode = mode if mode in ("auto", "loopback", "synthetic") else "auto"

    def _track_changed(self, track) -> None:
        seed = str(getattr(track, "id", "") or getattr(track, "title", ""))
        self._bpm = 110 + hashlib.sha256(seed.encode("utf-8")).digest()[0] % 19
        self._last_beat = -1

    def _position_changed(self, position: int) -> None:
        self._position = max(0, int(position))
        self._position_at = time.monotonic()

    def _state_changed(self, state) -> None:
        self._position_changed(getattr(state, "position_ms", 0))
        self._playing = bool(getattr(state, "is_playing", False))
        if self._playing and self._running:
            self._timer.start()
        else:
            self._timer.stop()
            self._emit_energy(0.0)

    def _emit_energy(self, value: float) -> None:
        value = max(0.0, min(1.0, float(value)))
        self.energyChanged.emit(value)
        bus.energyChanged.emit(value)

    def _tick(self) -> None:
        if not self._playing:
            return
        seconds = (self._position / 1000.0 +
                   max(0.0, time.monotonic() - self._position_at))
        beat_pos = seconds * self._bpm / 60
        index = int(beat_pos)
        phase = beat_pos - index
        pattern = (1.0, .53, .84, .62, .95, .58, .8, .68)
        pulse = math.exp(-phase * 8.5) * pattern[index % len(pattern)]
        offbeat_phase = (phase - .5) % 1.0
        offbeat = math.exp(-offbeat_phase * 13) * .15
        phrase = .8 + .2 * math.sin(2 * math.pi * beat_pos / 32)
        value = min(1.0, (.12 + .68 * pulse + offbeat) * phrase)
        self._emit_energy(value)
        if index != self._last_beat:
            self._last_beat = index
            strength = max(0.0, min(1.0, pattern[index % len(pattern)] * phrase))
            self.beat.emit(strength)
            bus.beat.emit(strength)
