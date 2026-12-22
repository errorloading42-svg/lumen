"""Follow and control Spotify while it plays on another device (phone, speaker, TV).

Windows only knows about the Spotify app on this PC, so for other devices Lumen asks
the Web API instead. Offers the same controls as ``SMTCService``.
"""
from __future__ import annotations

import socket
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from lumen.events import bus
from lumen.services.smtc import SMTCSnapshot

_POLL = 2.0
_REPEAT = {"off": "off", "context": "all", "track": "one"}
_NEXT_REPEAT = {"off": "context", "all": "track", "one": "off"}


def is_this_computer(device: dict) -> bool:
    return (str(device.get("type", "")).casefold() == "computer"
            and str(device.get("name", "")).casefold() == socket.gethostname().casefold())


class ConnectService(QObject):
    snapshotChanged = Signal(object)  # SMTCSnapshot
    ended = Signal()                  # playback is back on this computer (or Lumen gave up)

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self._api = api
        self.device_id = self.device_name = ""
        self.volume: int | None = None
        self._snapshot = SMTCSnapshot()
        self._position_at = 0.0
        self._poll_at = 0.0
        self._busy = False
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self.tick)

    @property
    def active(self) -> bool:
        return bool(self.device_id)

    def start(self, device: dict) -> None:
        """Move playback to ``device`` and follow it from there."""
        self.device_id, self.device_name = str(device["id"]), str(device.get("name") or "that device")
        self.volume = None
        self._busy = False
        self._snapshot = SMTCSnapshot(status="paused", app_id="spotify-connect")
        self.transfer(self.device_id)
        self._poll_at = monotonic() + 1.0  # Spotify takes a moment to hand over
        self._timer.start()

    def stop(self) -> None:
        self.device_id = self.device_name = ""
        self._timer.stop()

    def transfer(self, device_id: str) -> None:
        def work(generation):
            status = self._api.call(generation, "PUT", "me/player", json={"device_ids": [device_id]})
            if not 200 <= status < 300:
                return lambda: (bus.toast.emit("Spotify could not move playback to that device."),
                                self.ended.emit() if self.device_id == device_id else None)
            return None

        self._api.run(work)

    def tick(self) -> None:
        now = monotonic()
        if self._snapshot.is_playing and self._snapshot.title:
            self._publish()
        if now >= self._poll_at and not self._busy:
            self._busy = True
            self._poll_at = now + _POLL

            def work(generation):
                data = self._api.read(generation, "me/player")
                return lambda: self.apply(data)

            self._api.run(work)

    def apply(self, data: dict | None) -> None:
        """Take in the answer to ``GET me/player``."""
        self._busy = False
        if not self.active or data is None:
            return
        device = data.get("device") or {}
        if device.get("id") and device["id"] != self.device_id:
            if is_this_computer(device):  # moved back from inside Spotify
                self.ended.emit()
                return
            self.device_id, self.device_name = str(device["id"]), str(device.get("name") or "")
        if device:
            level = device.get("volume_percent")
            self.volume = int(level) if level is not None and device.get("supports_volume", True) else None
        item = data.get("item") or {}
        if not item:
            self._snapshot = replace(self._snapshot, is_playing=False, status="paused")
            self._publish()
            return
        album = item.get("album") or {}
        art = next((i["url"] for i in album.get("images") or [] if str(i.get("url")).startswith("https://")), "")
        disallowed = (data.get("actions") or {}).get("disallows") or {}
        self._snapshot = SMTCSnapshot(
            title=str(item.get("name") or ""), album=str(album.get("name") or ""),
            artist=", ".join(str(a["name"]) for a in item.get("artists") or [] if a.get("name")),
            duration_ms=int(item.get("duration_ms") or 0), position_ms=int(data.get("progress_ms") or 0),
            is_playing=bool(data.get("is_playing")), status="playing" if data.get("is_playing") else "paused",
            artwork_path=art, shuffle=bool(data.get("shuffle_state")),
            repeat=_REPEAT.get(data.get("repeat_state"), "off"),
            can_next=not disallowed.get("skipping_next"), can_prev=not disallowed.get("skipping_prev"),
            app_id="spotify-connect",
        )
        self._position_at = monotonic()
        self._publish()

    def _publish(self) -> None:
        snap = self._snapshot
        position = snap.position_ms
        if snap.is_playing:
            position += int((monotonic() - self._position_at) * 1000)
        if snap.duration_ms:
            position = min(position, snap.duration_ms)
        self.snapshotChanged.emit(replace(snap, position_ms=position))

    def _send(self, method: str, path: str, **params) -> None:
        params["device_id"] = self.device_id

        def work(generation):
            status = self._api.call(generation, method, path, params=params)
            if 200 <= status < 300:
                return None
            message = ("Controlling that device needs Spotify Premium." if status == 403
                       else "That device did not respond.")
            return lambda: bus.toast.emit(message)

        self._api.run(work)
        self._poll_at = monotonic() + .7  # look again once it has had time to act

    def _assume(self, **changes) -> None:
        """Show the expected result at once; the next poll corrects it if wrong."""
        position = self._snapshot.position_ms
        if self._snapshot.is_playing:
            position += int((monotonic() - self._position_at) * 1000)
        self._position_at = monotonic()
        self._snapshot = replace(self._snapshot, **{"position_ms": position, **changes})
        self._publish()

    def play(self) -> None:
        self._send("PUT", "me/player/play")
        self._assume(is_playing=True, status="playing")

    def pause(self) -> None:
        self._send("PUT", "me/player/pause")
        self._assume(is_playing=False, status="paused")

    def play_pause(self) -> None:
        self.pause() if self._snapshot.is_playing else self.play()

    def next(self) -> None:
        self._send("POST", "me/player/next")

    def previous(self) -> None:
        self._send("POST", "me/player/previous")

    def seek(self, position_ms: int) -> None:
        self._send("PUT", "me/player/seek", position_ms=max(0, int(position_ms)))
        self._assume(position_ms=max(0, int(position_ms)))

    def set_shuffle(self, enabled: bool) -> None:
        self._send("PUT", "me/player/shuffle", state="true" if enabled else "false")
        self._assume(shuffle=bool(enabled))

    def cycle_repeat(self) -> None:
        state = _NEXT_REPEAT.get(self._snapshot.repeat, "context")
        self._send("PUT", "me/player/repeat", state=state)
        self._assume(repeat=_REPEAT[state])

    def set_volume(self, value: int) -> None:
        self.volume = max(0, min(100, int(value)))
        self._send("PUT", "me/player/volume", volume_percent=self.volume)
