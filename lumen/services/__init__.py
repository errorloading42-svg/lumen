"""Lumen's playback and data services."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from PySide6.QtCore import QRunnable, QThreadPool


_log = logging.getLogger(__name__)


def _atomic_write(path: Path, payload: bytes, *, sync: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(payload)
            if sync:
                stream.flush()
                os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _write_json(path: Path, data: object, *, sync: bool = False) -> None:
    _atomic_write(path, json.dumps(data, ensure_ascii=False).encode("utf-8"), sync=sync)


class _Job(QRunnable):
    def __init__(self, task: Callable[[], None]):
        super().__init__()
        self._task = task

    def run(self):
        try:
            self._task()
        except Exception:
            _log.exception("Background service job failed")


def _submit(task: Callable[[], None]) -> None:
    QThreadPool.globalInstance().start(_Job(task))


def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except (RuntimeError, SystemError):
        # The Qt owner may have been destroyed while I/O was pending.
        pass
