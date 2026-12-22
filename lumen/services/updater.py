"""Keep the packaged app up to date from its GitHub releases.

Looks at the latest release, downloads ``Lumen.exe``, checks it against the SHA-256
GitHub publishes for it, and keeps it next to the settings. The swap itself happens
when Lumen closes (see ``lumen.update_apply``). Run from source, it only says
that a newer version exists.

Nothing about you is sent: these are ordinary anonymous requests to GitHub.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

import requests
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from lumen import __version__, config, update_apply
from lumen.events import bus
from lumen.services import _emit, _submit

REPO = "errorloading42-svg/lumen"
ASSET = "Lumen.exe"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
_DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
_HEADERS = {"User-Agent": "Lumen-updater", "Accept": "application/vnd.github+json"}
_LIMIT = 600 * 1024 * 1024  # far above any real release
_EVERY = 6 * 60 * 60 * 1000


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text).strip())
    return tuple(map(int, match.groups())) if match else None


def is_newer(candidate: str, current: str = __version__) -> bool:
    found, mine = parse_version(candidate), parse_version(current)
    return bool(found and mine and found > mine)


def release_info(data: dict) -> dict | None:
    """What we need from GitHub's "latest release" answer, or None if it is unusable."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    version = parse_version(data.get("tag_name", ""))
    assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
    package = assets.get(ASSET)
    if not version or not package or not str(package.get("browser_download_url", "")).startswith(_DOWNLOADS):
        return None
    digest = str(package.get("digest") or "")
    checksum = assets.get(ASSET + ".sha256") or {}
    checksum_url = str(checksum.get("browser_download_url", ""))
    return {
        "version": ".".join(map(str, version)),
        "url": package["browser_download_url"],
        "sha256": digest[7:].lower() if digest.startswith("sha256:") else "",
        "sha256_url": checksum_url if checksum_url.startswith(_DOWNLOADS) else "",
    }


def download(info: dict, folder: Path) -> Path:
    """Fetch and verify a release into ``folder``; returns the new program."""
    expected = info["sha256"]
    if not expected and info["sha256_url"]:
        reply = requests.get(info["sha256_url"], headers=_HEADERS, timeout=30)
        reply.raise_for_status()
        expected = reply.text.split()[0].lower() if reply.text.split() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("the release has no checksum, so it will not be installed")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    partial, digest, size = folder / (ASSET + ".part"), hashlib.sha256(), 0
    with requests.get(info["url"], headers=_HEADERS, stream=True, timeout=30) as reply:
        reply.raise_for_status()
        with partial.open("wb") as handle:
            for chunk in reply.iter_content(1 << 16):
                size += len(chunk)
                if size > _LIMIT:
                    raise ValueError("download is far too large")
                digest.update(chunk)
                handle.write(chunk)
    with partial.open("rb") as handle:
        is_program = handle.read(2) == b"MZ"
    if digest.hexdigest() != expected or not is_program:
        partial.unlink()
        raise ValueError("download does not match its checksum")
    return partial.replace(folder / ASSET)


def installed_program() -> Path | None:
    """The ``Lumen.exe`` this person runs, if we are able to replace it."""
    if not getattr(sys, "frozen", False):
        return None
    program = update_apply.program_file().resolve()
    probe = program.parent / ".lumen-write-test"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        return None
    return program


class Updater(QObject):
    """Answers ``bus.updateRequested`` ("check" | "restart") and reports on ``bus.updateStatus``."""

    restartRequested = Signal()
    _done = Signal(str, str, object, bool)  # state, version, staged folder, asked by the user

    def __init__(self, parent=None):
        super().__init__(parent)
        self.staged: Path | None = None  # a verified new version waiting to be swapped in
        self.version = ""
        self.restarting = False
        self._busy = False
        self._done.connect(self._on_done)
        bus.updateRequested.connect(self._requested)
        self._timer = QTimer(self, interval=_EVERY)
        self._timer.timeout.connect(self._scheduled)

    def start(self) -> None:
        self._tidy()
        self._timer.start()
        QTimer.singleShot(12_000, self._scheduled)  # after the app has settled

    @Slot()
    def _scheduled(self) -> None:
        if config.get("auto_update", True):
            self.check()

    @Slot(str)
    def _requested(self, what: str) -> None:
        if what == "check":
            self.check(asked=True)
        elif what == "restart" and self.staged:
            self.restarting = True
            self.restartRequested.emit()

    def check(self, asked: bool = False) -> None:
        if self._busy:
            return
        if self.staged:
            bus.updateStatus.emit("ready", self.version)
            return
        self._busy = True
        if asked:
            bus.updateStatus.emit("checking", "")
        target, done = installed_program(), self._done

        def job():
            state, version, staged = "failed", "", None
            try:
                reply = requests.get(_LATEST, headers=_HEADERS, timeout=20)
                if reply.status_code == 404:  # nothing released yet
                    state = "current"
                else:
                    reply.raise_for_status()
                    info = release_info(reply.json())
                    if info is None or not is_newer(info["version"]):
                        state = "current" if info else "failed"
                    else:
                        version = info["version"]
                        if target is None:
                            state = "available"  # running from source, or a folder we cannot write to
                        else:
                            staged = download(info, config.APP_DIR / "update" / version)
                            state = "ready"
            except (requests.RequestException, OSError, ValueError):
                state = "failed"
            _emit(done, state, version, staged, asked)

        _submit(job)

    @Slot(str, str, object, bool)
    def _on_done(self, state: str, version: str, staged, asked: bool) -> None:
        self._busy = False
        if state in ("ready", "available"):
            self.version = version
        if state == "ready":
            self.staged = staged
            bus.toast.emit(f"Lumen {version} is ready. It installs when you close Lumen.")
        elif state == "available":
            bus.toast.emit(f"Lumen {version} is out: see {RELEASES_PAGE}")
        if asked or state in ("ready", "available"):
            bus.updateStatus.emit(state, version)

    def apply_on_exit(self) -> None:
        """Called as Lumen closes: hand over to the new copy, which waits for us to be gone."""
        target = installed_program()
        if not self.staged or target is None:
            return
        try:
            update_apply.spawn(
                [str(self.staged), update_apply.FLAG, str(target), str(os.getpid()),
                 "relaunch" if self.restarting else "quiet"],
                self.staged.parent,
            )
        except OSError:
            pass

    def _tidy(self) -> None:
        """Remove what earlier updates left behind."""
        program = installed_program()
        if program:
            try:
                program.with_name(program.name + ".old").unlink(missing_ok=True)
            except OSError:
                pass
        root = config.APP_DIR / "update"
        if not root.is_dir():
            return
        for folder in root.iterdir():
            if folder.is_dir() and not is_newer(folder.name):
                shutil.rmtree(folder, ignore_errors=True)
