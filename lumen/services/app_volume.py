"""The Spotify desktop app's level in the Windows volume mixer (Core Audio, via ctypes).

SMTC has no volume, so this is how Lumen reads and sets how loud Spotify is.
Every call returns quietly when Windows or Spotify has nothing to offer.
"""
from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from uuid import UUID

_PROCESS = "spotify.exe"


class _GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__((ctypes.c_ubyte * 16)(*UUID(text).bytes_le))


_ENUMERATOR_CLASS = _GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_ENUMERATOR = _GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_SESSION_MANAGER = _GUID("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_SESSION_CONTROL = _GUID("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
_IID_SIMPLE_VOLUME = _GUID("87CE5498-68D6-44E5-9215-6DA47EF883D8")


def _call(pointer, slot: int, *args, types=()) -> int:
    """Invoke the COM method in vtable ``slot``; raises OSError on failure."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[slot])
    return method(pointer, *args)


def _release(pointer) -> None:
    if pointer:
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(pointer)


def _query(pointer, iid: _GUID) -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    _call(pointer, 0, ctypes.byref(iid), ctypes.byref(out),
          types=(ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)))
    return out


def _get(pointer, slot: int, *args, types=()) -> ctypes.c_void_p:
    """Call a method whose last argument returns an interface."""
    out = ctypes.c_void_p()
    _call(pointer, slot, *args, ctypes.byref(out), types=(*types, ctypes.POINTER(ctypes.c_void_p)))
    return out


def _value(pointer, slot: int, kind):
    out = kind()
    _call(pointer, slot, ctypes.byref(out), types=(ctypes.POINTER(kind),))
    return out.value


def _process_name(pid: int) -> str:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(1024)
        path = ctypes.create_unicode_buffer(size.value)
        ok = kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, path, ctypes.byref(size))
        return path.value.rsplit("\\", 1)[-1].lower() if ok else ""
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


@contextmanager
def _spotify_sessions():
    """Yield (state, ISimpleAudioVolume) for Spotify on every active output device."""
    ole = ctypes.windll.ole32
    initialised = ole.CoInitialize(None) in (0, 1)
    owned: list = []
    found: list[tuple[int, ctypes.c_void_p]] = []
    try:
        enumerator = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(_ENUMERATOR_CLASS), None, 23,
                             ctypes.byref(_IID_ENUMERATOR), ctypes.byref(enumerator))
        if enumerator:
            owned.append(enumerator)
            # EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
            devices = _get(enumerator, 3, 0, 1, types=(ctypes.c_int, ctypes.c_ulong))
            owned.append(devices)
            for number in range(_value(devices, 3, ctypes.c_uint)):
                device = _get(devices, 4, number, types=(ctypes.c_uint,))
                owned.append(device)
                manager = _get(device, 3, ctypes.byref(_IID_SESSION_MANAGER), 23, None,
                               types=(ctypes.POINTER(_GUID), ctypes.c_ulong, ctypes.c_void_p))
                owned.append(manager)
                sessions = _get(manager, 5)
                owned.append(sessions)
                for index in range(_value(sessions, 3, ctypes.c_int)):
                    control = _get(sessions, 4, index, types=(ctypes.c_int,))
                    owned.append(control)
                    try:
                        detail = _query(control, _IID_SESSION_CONTROL)
                        owned.append(detail)
                        if _process_name(_value(detail, 14, ctypes.c_ulong)) != _PROCESS:
                            continue
                        volume = _query(control, _IID_SIMPLE_VOLUME)
                        owned.append(volume)
                        found.append((_value(control, 3, ctypes.c_int), volume))
                    except OSError:  # a session that closed while we were looking at it
                        continue
        yield found
    finally:
        for pointer in reversed(owned):
            _release(pointer)
        if initialised:
            ole.CoUninitialize()


def get_volume() -> int | None:
    """Spotify's mixer level, 0..100 (0 when muted); None when it has no audio session."""
    if sys.platform != "win32":
        return None
    try:
        with _spotify_sessions() as sessions:
            if not sessions:
                return None
            # State 1 is "active": prefer the session that is making sound.
            _, volume = max(sessions, key=lambda item: item[0] == 1)
            if _value(volume, 6, ctypes.c_int):
                return 0
            return round(_value(volume, 4, ctypes.c_float) * 100)
    except OSError:
        return None


def set_volume(value_0_100: int) -> bool:
    """Set Spotify's mixer level, unmuting it for any level above zero."""
    if sys.platform != "win32":
        return False
    level = min(100, max(0, int(value_0_100)))
    try:
        with _spotify_sessions() as sessions:
            for _, volume in sessions:
                _call(volume, 3, level / 100, None, types=(ctypes.c_float, ctypes.c_void_p))
                if level:
                    _call(volume, 5, 0, None, types=(ctypes.c_int, ctypes.c_void_p))
            return bool(sessions)
    except OSError:
        return False
