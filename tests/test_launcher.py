"""Offline tests for the Spotify launcher helper (no real process spawned)."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumen.services import launcher  # noqa: E402


def test_running_short_circuits(monkeypatch):
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: True)
    calls = []
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: calls.append(1))
    assert launcher.ensure_spotify_running() == "running"
    assert not calls


def test_non_windows_not_installed(monkeypatch):
    monkeypatch.setattr(launcher, "_on_windows", lambda: False)
    assert launcher.ensure_spotify_running() == "not-installed"


def test_found_exe_launches(monkeypatch, tmp_path, tray):
    exe = tmp_path / "Spotify.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: False)
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: exe)
    seen = []

    def fake_popen(args, **kwargs):
        seen.append((args, kwargs))
        return object()

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    assert launcher.ensure_spotify_running() == "launched"
    assert seen and seen[0][0] == [str(exe)]
    assert seen[0][1]["cwd"] == str(tmp_path)
    assert seen[0][1]["creationflags"] == launcher._DETACHED_PROCESS | launcher._CREATE_NO_WINDOW
    assert seen[0][1]["stdout"] == launcher.subprocess.DEVNULL

    assert not tray
    seen.clear()
    assert launcher.ensure_spotify_running(hidden=True) == "launched"
    assert seen[0][0] == [str(exe), "--minimized"]
    assert tray == [True]


def test_tuck_into_tray_hides_the_window_when_it_appears(monkeypatch):
    seen = iter([[], [], [41]])
    hidden = []
    monkeypatch.setattr(launcher, "spotify_windows", lambda: next(seen, []))
    monkeypatch.setattr(launcher, "hide_window", hidden.append)
    assert launcher.tuck_into_tray(timeout=5, settle=.3)
    assert hidden == [41]


def test_tuck_into_tray_gives_up(monkeypatch):
    monkeypatch.setattr(launcher, "spotify_windows", lambda: [])
    assert not launcher.tuck_into_tray(timeout=.3)


def test_popen_failure_reports_failed(monkeypatch, tmp_path):
    exe = tmp_path / "Spotify.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: False)
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: exe)

    def boom(*a, **k):
        raise OSError("no")

    monkeypatch.setattr(launcher.subprocess, "Popen", boom)
    assert launcher.ensure_spotify_running() == "failed"


def test_uri_fallback_when_no_exe(monkeypatch):
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: False)
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: None)
    opened = []
    monkeypatch.setattr(launcher.os, "startfile", lambda target: opened.append(target), raising=False)
    assert launcher.ensure_spotify_running() == "launched"
    assert opened == ["spotify:"]


def test_uri_fallback_not_installed(monkeypatch):
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: False)
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: None)

    def missing(*a, **k):
        raise FileNotFoundError("nope")

    monkeypatch.setattr(launcher.os, "startfile", missing, raising=False)
    assert launcher.ensure_spotify_running() == "not-installed"


def test_existing_executable_checks_name_and_existence(tmp_path, monkeypatch):
    exe = tmp_path / "Spotify.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("LUMEN_TEST_SPOTIFY", str(exe))
    assert launcher._existing_executable("%LUMEN_TEST_SPOTIFY%") == exe
    assert launcher._existing_executable(str(tmp_path / "missing.exe")) is None
    other = tmp_path / "Other.exe"
    other.write_bytes(b"")
    assert launcher._existing_executable(str(other)) is None
    assert launcher._existing_executable(None) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process snapshot")
def test_real_machine_query_does_not_raise():
    assert isinstance(launcher.is_spotify_running(), bool)
    found = launcher._find_spotify_executable()
    assert found is None or found.name.casefold() == "spotify.exe"


def test_uri_without_association(monkeypatch):
    error = OSError()
    error.winerror = 1155
    uri = Mock(side_effect=error)
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_spotify_running", lambda: False)
    monkeypatch.setattr(launcher, "_find_spotify_executable", lambda: None)
    monkeypatch.setattr(launcher.os, "startfile", uri, raising=False)
    assert launcher.ensure_spotify_running() == "not-installed"
    uri.assert_called_once_with("spotify:")


def test_candidates_in_order(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    desktop = tmp_path / "Roaming" / "Spotify" / "Spotify.exe"
    store = tmp_path / "Local" / "Microsoft" / "WindowsApps" / "Spotify.exe"
    registered = tmp_path / "registered" / "Spotify.exe"
    monkeypatch.setattr(launcher, "_registry_candidate", lambda: str(registered))
    for exe in (desktop, store, registered):
        exe.parent.mkdir(parents=True)
        exe.touch()

    assert launcher._find_spotify_executable() == desktop
    desktop.unlink()
    assert launcher._find_spotify_executable() == store
    store.unlink()
    assert launcher._find_spotify_executable() == registered


def test_hkcu_default_registry_value(monkeypatch):
    key = object()
    context = MagicMock()
    context.__enter__.return_value = key
    registry = SimpleNamespace(
        HKEY_CURRENT_USER=17, REG_SZ=1, REG_EXPAND_SZ=2, OpenKey=Mock(return_value=context),
        QueryValueEx=Mock(return_value=(r'"%APPDATA%\Spotify\Spotify.exe"', 2)),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    assert launcher._registry_candidate() == r"%APPDATA%\Spotify\Spotify.exe"
    registry.OpenKey.assert_called_once_with(
        registry.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\App Paths\Spotify.exe",
    )
    registry.QueryValueEx.assert_called_once_with(key, "")


@pytest.mark.parametrize("names,expected", [
    (["explorer.exe", "SPOTIFY.EXE", "later.exe"], True),
    (["explorer.exe", "not-spotify.exe"], False),
    ([], False),
])
def test_snapshot_process_lookup(monkeypatch, names, expected):
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    processes = iter(names)
    handle = 17

    def get_process(found_handle, pointer):
        assert found_handle == handle
        entry = ctypes.cast(pointer, ctypes.POINTER(launcher._ProcessEntry)).contents
        assert entry.dwSize == ctypes.sizeof(launcher._ProcessEntry)
        name = next(processes, None)
        if name is None:
            return False
        entry.szExeFile = name
        return True

    api = SimpleNamespace(
        CreateToolhelp32Snapshot=Mock(return_value=handle), CloseHandle=Mock(),
        Process32FirstW=Mock(side_effect=get_process), Process32NextW=Mock(side_effect=get_process),
    )
    monkeypatch.setattr(launcher, "_kernel32", lambda: api)
    assert launcher.is_spotify_running() is expected
    api.CreateToolhelp32Snapshot.assert_called_once_with(2, 0)
    api.CloseHandle.assert_called_once_with(handle)


def test_invalid_snapshot_is_not_closed(monkeypatch):
    monkeypatch.setattr(launcher, "_on_windows", lambda: True)
    api = SimpleNamespace(
        CreateToolhelp32Snapshot=Mock(return_value=launcher._INVALID_HANDLE), CloseHandle=Mock(),
        Process32FirstW=Mock(), Process32NextW=Mock(),
    )
    monkeypatch.setattr(launcher, "_kernel32", lambda: api)
    assert not launcher.is_spotify_running()
    api.Process32FirstW.assert_not_called()
    api.CloseHandle.assert_not_called()
