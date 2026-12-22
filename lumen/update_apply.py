"""Swap a downloaded version into place. Runs from the *new* copy, after the old one has exited.

Kept free of Qt and of the rest of Lumen, so that it works even if something else in
the new version is broken.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

FLAG = "--apply-update"


def program_file() -> Path:
    """The file the person runs: the single-file launcher if we came from one.

    The app is unpacked elsewhere (see packaging/Launcher.cs). The launcher says where it
    is in the environment, and leaves a note for when the unpacked app is started directly,
    from a taskbar pin for instance.
    """
    given = os.environ.get("LUMEN_LAUNCHER", "")
    if not given:
        try:
            given = (Path(sys.executable).parent / "launcher.txt").read_text(encoding="utf-8-sig").strip()
        except OSError:
            pass
    return Path(given) if given and Path(given).is_file() else Path(sys.executable)


def wait_for_exit(pid: int, seconds: float = 90) -> None:
    if os.name != "nt" or pid <= 0:
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes, kernel32.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        kernel32.WaitForSingleObject(handle, int(seconds * 1000))
        kernel32.CloseHandle(handle)


def spawn(args: list[str], folder: Path) -> None:
    """Start another copy of Lumen as a program of its own.

    Without the reset, a single-file build would think it was a helper of this one and
    reuse its temporary files, which vanish when we exit.
    """
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(args, cwd=str(folder), env=env, close_fds=True)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # still in use; cleared at the next start


def _retry(action, attempts: int = 20):
    """Windows can hold a file for a moment after its program has gone."""
    for attempt in range(attempts):
        try:
            return action()
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(.5)


def swap(source: Path, target: Path) -> None:
    """Put the program in ``source`` where ``target`` is; the old one survives any failure."""
    if target.suffix.lower() != ".exe" or not source.is_file() or not target.is_file():
        raise OSError("nothing to update")
    old = target.with_name(target.name + ".old")
    _remove(old)
    _retry(lambda: target.rename(old))  # Windows lets a program be renamed, even while open
    try:
        shutil.copy2(source, target)
    except BaseException:
        _remove(target)
        old.rename(target)
        raise
    _remove(old)


def main(argv: list[str]) -> int:
    """``Lumen.exe --apply-update <installed exe> <old pid> relaunch|quiet``"""
    at = argv.index(FLAG)
    target, pid, relaunch = Path(argv[at + 1]), int(argv[at + 2]), argv[at + 3] == "relaunch"
    wait_for_exit(pid)
    code = 0
    try:
        swap(program_file().resolve(), target)
    except OSError:
        code = 1  # the old version is still in place
    if relaunch and target.is_file():
        spawn([str(target)], target.parent)
    return code
