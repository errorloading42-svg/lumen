"""Find, start and close the Windows Spotify desktop app."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import ntpath
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


SPOTIFY_CANDIDATES = (
    "%APPDATA%/Spotify/Spotify.exe",
    "%LOCALAPPDATA%/Microsoft/WindowsApps/Spotify.exe",
)
_APP_PATH = r"Software\Microsoft\Windows\CurrentVersion\App Paths\Spotify.exe"
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_ERROR_NO_ASSOCIATION = 1155
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _on_windows() -> bool:
    return sys.platform == "win32"


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _spotify_processes() -> list[int]:
    if not _on_windows():
        return []
    try:
        api = _kernel32()
        create = api.CreateToolhelp32Snapshot
        create.argtypes = (wintypes.DWORD, wintypes.DWORD)
        create.restype = wintypes.HANDLE
        first, next_process = api.Process32FirstW, api.Process32NextW
        for step in (first, next_process):
            step.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
            step.restype = wintypes.BOOL
        close = api.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL

        snapshot = create(_TH32CS_SNAPPROCESS, 0)
        if snapshot in (None, 0, _INVALID_HANDLE):
            return []
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            pointer = ctypes.byref(entry)
            processes = []
            found = first(snapshot, pointer)
            while found:
                if entry.szExeFile.casefold() == "spotify.exe":
                    processes.append(entry.th32ProcessID)
                found = next_process(snapshot, pointer)
            return processes
        finally:
            close(snapshot)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return []


def is_spotify_running() -> bool:
    if not _on_windows():
        return False
    return bool(_spotify_processes())


def _registry_candidate() -> str | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APP_PATH) as key:
            value, kind = winreg.QueryValueEx(key, "")
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str):
            return value.strip().strip('"')
    except (ImportError, OSError):
        return None
    return None


def _process_name(kernel, pid: int) -> str:
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(size.value)
        ok = kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
        return ntpath.basename(path.value).casefold() if ok else ""
    finally:
        kernel.CloseHandle(handle)


def spotify_windows(*, hidden: bool = False) -> list[int]:
    """Spotify's main windows: the ones on screen (minimised included), or with ``hidden`` all of them."""
    if not _on_windows():
        return []
    user = ctypes.WinDLL("user32")
    kernel = _kernel32()
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindow.restype = wintypes.HWND
    user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    for function in (user.IsWindowVisible, user.GetWindowTextLengthW):
        function.argtypes = (wintypes.HWND,)
    user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    found: list[int] = []

    @callback_type
    def visit(window, _):
        # The main window is a titled, unowned Chromium widget; the rest are helpers.
        shown = hidden or user.IsWindowVisible(window)
        if shown and user.GetWindowTextLengthW(window) and not user.GetWindow(window, 4):
            name = ctypes.create_unicode_buffer(64)
            user.GetClassNameW(window, name, 64)
            if name.value.startswith("Chrome_WidgetWin"):
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(window, ctypes.byref(pid))
                if _process_name(kernel, pid.value) == "spotify.exe":
                    found.append(window)
        return True

    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.EnumWindows(visit, 0)
    return found


def hide_window(window: int) -> None:
    """Take a window off the screen and taskbar; Spotify stays reachable from its tray icon."""
    user = ctypes.WinDLL("user32")
    user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user.ShowWindow(window, 0)  # SW_HIDE


def tuck_into_tray(timeout: float = 25.0, settle: float = 4.0) -> bool:
    """Hide Spotify's window as it appears after a launch.

    It can reappear once while loading, so keep watching for ``settle`` seconds.
    """
    deadline = time.monotonic() + timeout
    hidden_at = None
    while time.monotonic() < deadline:
        for window in spotify_windows():
            hide_window(window)
            hidden_at = hidden_at or time.monotonic()
        if hidden_at and time.monotonic() - hidden_at >= settle:
            break
        time.sleep(.15)
    return hidden_at is not None


def _to_tray() -> None:
    threading.Thread(target=tuck_into_tray, name="lumen-spotify-tray", daemon=True).start()


def _ask_to_close(window: int) -> None:
    user = ctypes.WinDLL("user32")
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE


def _end_process(pid: int) -> None:
    kernel = _kernel32()
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if handle:
        kernel.TerminateProcess(handle, 0)
        kernel.CloseHandle(handle)


def _gone_within(seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while is_spotify_running():
        if time.monotonic() >= deadline:
            return False
        time.sleep(.1)
    return True


def close_spotify(patience: float = 3.0) -> bool:
    """Close Spotify: ask its window first, and end the process if it stays open."""
    if not is_spotify_running():
        return True
    for window in spotify_windows(hidden=True):
        _ask_to_close(window)
    if _gone_within(patience):
        return True
    for pid in _spotify_processes():
        _end_process(pid)
    return _gone_within(2.0)


def _find_spotify_executable() -> Path | None:
    for candidate in SPOTIFY_CANDIDATES:
        if path := _existing_executable(candidate):
            return path
    return _existing_executable(_registry_candidate())


def _existing_executable(candidate: str | None) -> Path | None:
    if not candidate:
        return None
    try:
        path = Path(ntpath.expandvars(candidate))
        if path.is_absolute() and path.name.casefold() == "spotify.exe" and path.is_file():
            return path
    except (OSError, ValueError):
        return None
    return None


def ensure_spotify_running(hidden: bool = False) -> str:
    """Return ``running``, ``launched``, ``not-installed``, or ``failed``."""
    if not _on_windows():
        return "not-installed"
    try:
        if is_spotify_running():
            return "running"
        path = _find_spotify_executable()
        if path is not None:
            args = [str(path), "--minimized"] if hidden else [str(path)]
            subprocess.Popen(
                args, cwd=str(path.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True,
                creationflags=_DETACHED_PROCESS | _CREATE_NO_WINDOW,
            )
            if hidden:
                _to_tray()
            return "launched"
    except (OSError, ValueError, TypeError):
        return "failed"

    try:
        # Windows activates the registered Store or desktop app; this path cannot pass --minimized.
        os.startfile("spotify:")
        if hidden:
            _to_tray()
        return "launched"
    except FileNotFoundError:
        return "not-installed"
    except OSError as exc:
        return "not-installed" if getattr(exc, "winerror", None) == _ERROR_NO_ASSOCIATION else "failed"
    except (AttributeError, NotImplementedError, ValueError):
        return "failed"
