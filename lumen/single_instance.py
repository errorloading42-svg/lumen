"""One Lumen per user profile: a later launch surfaces the running window and exits."""
from __future__ import annotations

import sys
from hashlib import sha1

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from lumen import config


class SingleInstance(QObject):
    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # Keyed by the settings folder, so isolated test profiles never reach a real instance.
        key = sha1(str(config.APP_DIR).lower().encode("utf-8", "replace")).hexdigest()[:16]
        self._name = f"lumen-{key}"
        self._lock = QLockFile(str(config.APP_DIR / "lumen.lock"))
        self._lock.setStaleLockTime(0)  # a dead owner is still detected by process id
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """False only when another live Lumen holds the lock."""
        if not self._lock.tryLock(100):
            return self._lock.error() != QLockFile.LockError.LockFailedError
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept)
        self._server.listen(self._name)
        return True

    def notify(self) -> bool:
        """Ask the running instance to show itself."""
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        connected = socket.waitForConnected(1500)
        socket.disconnectFromServer()
        return connected

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()

    def _accept(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.disconnected.connect(socket.deleteLater)
            socket.disconnectFromServer()
            self.activated.emit()
