"""Live loudness and spectrum of what the PC is playing (WASAPI loopback, via ctypes).

The sound is analysed in memory for the visuals and never stored or sent anywhere.
Read ``level`` and ``bands`` from any thread; both fall to zero in silence.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

import numpy as np

from lumen.services.app_volume import (_ENUMERATOR_CLASS, _GUID, _IID_ENUMERATOR, _call, _get, _release,
                                       _value)

BANDS = 28
_IID_AUDIO_CLIENT = _GUID("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
_IID_CAPTURE_CLIENT = _GUID("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
_LOOPBACK = 0x00020000
_SILENT = 0x2
_WINDOW = 2048


class Analyser:
    """Turn blocks of mono samples into a bouncing level and a set of bars, self-adjusting to volume."""

    def __init__(self, rate: int):
        self._window = np.hanning(_WINDOW).astype(np.float32)
        frequencies = np.fft.rfftfreq(_WINDOW, 1 / rate)
        edges = np.geomspace(45, 12000, BANDS + 1)
        self._bins = []
        for low, high in zip(edges[:-1], edges[1:]):
            start = int(np.searchsorted(frequencies, low))
            self._bins.append((start, max(start + 1, int(np.searchsorted(frequencies, high)))))
        self._bass = (int(np.searchsorted(frequencies, 40)), int(np.searchsorted(frequencies, 160)))
        self._samples = np.zeros(_WINDOW, dtype=np.float32)
        self._bass_peak, self._bass_floor = 1e-3, 0.0
        self._band_peak = 1e-3

    def feed(self, block: np.ndarray) -> tuple[float, list[float]]:
        if len(block) >= _WINDOW:
            self._samples = block[-_WINDOW:].astype(np.float32)
        elif len(block):
            self._samples = np.concatenate((self._samples[len(block):], block.astype(np.float32)))
        spectrum = np.abs(np.fft.rfft(self._samples * self._window)) / (_WINDOW / 4)
        bass = float(spectrum[self._bass[0]:self._bass[1]].max())
        if bass < 1e-4 and float(spectrum.max()) < 1e-4:
            return 0.0, [0.0] * BANDS
        # The ceiling follows the loudest recent hit, the floor the bed under it: what is left is the beat.
        self._bass_peak = max(bass, self._bass_peak * .995, 2e-3)
        self._bass_floor = min(bass, self._bass_floor * .97 + bass * .03)
        level = (bass - self._bass_floor) / max(1e-4, self._bass_peak - self._bass_floor)
        # Higher notes carry less energy; tilt them up so every bar gets to move.
        raw = [float(spectrum[a:b].max()) * (1 + 2.4 * i / BANDS) for i, (a, b) in enumerate(self._bins)]
        self._band_peak = max(max(raw), self._band_peak * .995, 2e-3)
        bands = [min(1.0, value / self._band_peak) ** .75 for value in raw]
        return float(min(1.0, max(0.0, level)) ** 1.3), bands


class LoopbackMeter:
    def __init__(self):
        self.level = 0.0
        self.bands = [0.0] * BANDS
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def running(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        if self._thread or sys.platform != "win32":
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="lumen-loopback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        self._silence()

    def _silence(self) -> None:
        self.level, self.bands = 0.0, [0.0] * BANDS

    def _run(self, stop: threading.Event) -> None:
        ole = ctypes.windll.ole32
        initialised = ole.CoInitialize(None) in (0, 1)
        try:
            while not stop.is_set():
                try:
                    self._capture(stop)
                except (OSError, ValueError):
                    self._silence()  # no output device, or it changed; try again shortly
                stop.wait(1.0)
        finally:
            if initialised:
                ole.CoUninitialize()

    def _capture(self, stop: threading.Event) -> None:
        """Follow the current default output until it changes or we are told to stop."""
        ole = ctypes.windll.ole32
        owned: list = []
        mix = ctypes.c_void_p()
        client = None
        try:
            enumerator = ctypes.c_void_p()
            ole.CoCreateInstance(ctypes.byref(_ENUMERATOR_CLASS), None, 23,
                                 ctypes.byref(_IID_ENUMERATOR), ctypes.byref(enumerator))
            if not enumerator:
                raise OSError("no audio service")
            owned.append(enumerator)
            device = _get(enumerator, 4, 0, 0, types=(ctypes.c_int, ctypes.c_int))  # render, console
            owned.append(device)
            device_id = self._device_id(device)
            client = _get(device, 3, ctypes.byref(_IID_AUDIO_CLIENT), 23, None,
                          types=(ctypes.POINTER(_GUID), ctypes.c_ulong, ctypes.c_void_p))
            owned.append(client)
            _call(client, 8, ctypes.byref(mix), types=(ctypes.POINTER(ctypes.c_void_p),))
            header = ctypes.string_at(mix, 18)
            channels = int.from_bytes(header[2:4], "little")
            rate = int.from_bytes(header[4:8], "little")
            if int.from_bytes(header[14:16], "little") != 32 or not channels:
                raise ValueError("unexpected mix format")  # shared mode mixes in 32-bit float
            _call(client, 3, 0, _LOOPBACK, 2_000_000, 0, mix, None, types=(
                ctypes.c_int, ctypes.c_ulong, ctypes.c_longlong, ctypes.c_longlong,
                ctypes.c_void_p, ctypes.c_void_p))
            capture = _get(client, 14, ctypes.byref(_IID_CAPTURE_CLIENT), types=(ctypes.POINTER(_GUID),))
            owned.append(capture)
            _call(client, 10)  # Start
            analyser = Analyser(rate)
            checked = heard = time.monotonic()
            while not stop.wait(.016):
                chunks = []
                while _value(capture, 5, ctypes.c_uint):
                    data, frames, flags = ctypes.c_void_p(), ctypes.c_uint(), ctypes.c_ulong()
                    _call(capture, 3, ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None,
                          types=(ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint),
                                 ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p, ctypes.c_void_p))
                    if flags.value & _SILENT:
                        chunks.append(np.zeros(frames.value, dtype=np.float32))
                    else:
                        raw = ctypes.string_at(data, frames.value * channels * 4)
                        chunks.append(np.frombuffer(raw, dtype=np.float32).reshape(-1, channels).mean(axis=1))
                    _call(capture, 4, frames.value, types=(ctypes.c_uint,))
                now = time.monotonic()
                if chunks:
                    heard = now
                    self.level, self.bands = analyser.feed(np.concatenate(chunks))
                elif now - heard > .2:
                    self._silence()
                if now - checked > 3:  # headphones plugged in, output switched in Windows, ...
                    checked = now
                    current = _get(enumerator, 4, 0, 0, types=(ctypes.c_int, ctypes.c_int))
                    try:
                        if self._device_id(current) != device_id:
                            return
                    finally:
                        _release(current)
        finally:
            if client:
                try:
                    _call(client, 11)  # Stop
                except OSError:
                    pass
            if mix:
                ole.CoTaskMemFree(mix)
            for pointer in reversed(owned):
                _release(pointer)

    @staticmethod
    def _device_id(device) -> str:
        text = ctypes.c_void_p()
        _call(device, 5, ctypes.byref(text), types=(ctypes.POINTER(ctypes.c_void_p),))
        try:
            return ctypes.wstring_at(text)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(text)
