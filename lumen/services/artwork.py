"""Worker-thread artwork retrieval and GUI-thread pixmap caching."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha1
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import requests
from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QImageReader, QLinearGradient, QPainter, QPixmap, QRadialGradient

from lumen import config
from lumen.events import bus
from lumen.services import _atomic_write, _emit, _submit


_MAX_BYTES = 12 * 1024 * 1024
_MAX_PIXELS = 24_000_000
_MAX_CACHE_BYTES = 64 * 1024 * 1024
_REMOTE_FORMATS = {b"jpeg", b"png", b"webp", b"gif"}


def _size(value: int) -> int:
    try:
        return max(1, min(2048, int(value)))
    except (ValueError, TypeError, OverflowError):
        return 512


def _remote(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None
    except (TypeError, ValueError):
        return False


def _download(url: str, path: Path) -> bool:
    try:
        with requests.get(url, timeout=10, stream=True) as response:
            response.raise_for_status()
            payload = bytearray()
            deadline = monotonic() + 15
            for chunk in response.iter_content(chunk_size=65536):
                payload.extend(chunk)
                if len(payload) > _MAX_BYTES or monotonic() > deadline:
                    return False
        buffer = QBuffer()
        buffer.setData(QByteArray(bytes(payload)))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer)
        dims = reader.size()
        if (bytes(reader.format()) not in _REMOTE_FORMATS or not dims.isValid()
                or dims.width() * dims.height() > _MAX_PIXELS or reader.read().isNull()):
            return False
        _atomic_write(path, bytes(payload))
        return True
    except (OSError, ValueError, requests.RequestException):
        return False


class ArtworkService(QObject):
    artworkReady = Signal(str)
    _finished = Signal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending: set[str] = set()
        self._retry_at: OrderedDict[str, float] = OrderedDict()
        self._pixmaps: OrderedDict[tuple, tuple[QPixmap, int]] = OrderedDict()
        self._pixmap_bytes = 0
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    def path_for(self, url: str) -> str:
        if not isinstance(url, str) or not url or "\0" in url:
            return ""
        if _remote(url):
            return str(config.ARTWORK_CACHE / (sha1(url.encode("utf-8", errors="surrogatepass")).hexdigest() + ".img"))
        try:
            local = QUrl(url).toLocalFile() if url.lower().startswith("file:") else url
            return local if local and Path(local).is_absolute() else ""
        except (OSError, ValueError):
            return ""

    def fetch(self, url: str) -> None:
        name = self.path_for(url)
        if not name or not _remote(url) or url in self._pending or monotonic() < self._retry_at.get(url, 0):
            return
        path = Path(name)
        try:
            if path.is_file():
                return
        except OSError:
            return
        self._pending.add(url)
        finished = self._finished
        _submit(lambda: _emit(finished, url, _download(url, path)))

    @Slot(str, bool)
    def _on_finished(self, url: str, success: bool) -> None:
        self._pending.discard(url)
        if success:
            self._retry_at.pop(url, None)
            self.artworkReady.emit(url)
            bus.artworkReady.emit(url)
        else:
            self._retry_at[url] = monotonic() + 30
            self._retry_at.move_to_end(url)
            if len(self._retry_at) > 256:
                self._retry_at.popitem(last=False)

    def _cached(self, key: tuple) -> QPixmap | None:
        item = self._pixmaps.get(key)
        if item is None:
            return None
        self._pixmaps.move_to_end(key)
        return QPixmap(item[0])

    def _store(self, key: tuple, pixmap: QPixmap) -> QPixmap:
        cost = pixmap.width() * pixmap.height() * 4
        while self._pixmaps and self._pixmap_bytes + cost > _MAX_CACHE_BYTES:
            self._pixmap_bytes -= self._pixmaps.popitem(last=False)[1][1]
        self._pixmaps[key] = (pixmap, cost)
        self._pixmap_bytes += cost
        return QPixmap(pixmap)

    def pixmap(self, url: str, size: int = 512) -> QPixmap | None:
        path = self.path_for(url)
        if not path:
            return None
        try:
            size = _size(size)
            stamp = Path(path).stat().st_mtime_ns
        except (OSError, ValueError, TypeError, OverflowError):
            return None
        key = ("file", path, size, stamp)
        cached = self._cached(key)
        if cached is not None:
            return cached
        reader = QImageReader(path)
        reader.setDecideFormatFromContent(True)
        dimensions = reader.size()
        if not dimensions.isValid() or dimensions.width() * dimensions.height() > _MAX_PIXELS:
            return None
        reader.setAutoTransform(True)
        if max(dimensions.width(), dimensions.height()) > size:
            dimensions.scale(size, size, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(dimensions)
        image = reader.read()
        return None if image.isNull() else self._store(key, QPixmap.fromImage(image))

    def placeholder(self, seed: str, size: int = 512) -> QPixmap:
        seed, size = str(seed), _size(size)
        key = ("placeholder", seed, size)
        cached = self._cached(key)
        if cached is not None:
            return cached
        tone = sha1(seed.encode("utf-8", errors="surrogatepass")).digest()
        color = (QColor(83, 48, 32), QColor(65, 35, 67), QColor(49, 49, 68), QColor(76, 34, 44))[tone[0] % 4]
        art = QPixmap(size, size)
        painter = QPainter(art)
        base = QLinearGradient(0, 0, size, size)
        base.setColorAt(0, color.darker(170))
        base.setColorAt(1, QColor(11, 10, 15))
        painter.fillRect(art.rect(), base)
        glow = QRadialGradient(size * (0.25 + tone[1] / 600), size * 0.35, size * 0.78)
        color.setAlpha(185)
        glow.setColorAt(0, color)
        color.setAlpha(0)
        glow.setColorAt(1, color)
        painter.fillRect(art.rect(), glow)
        painter.end()
        return self._store(key, art)


_artwork_service: ArtworkService | None = None


def get_artwork_service() -> ArtworkService:
    global _artwork_service
    if _artwork_service is None:
        _artwork_service = ArtworkService(QCoreApplication.instance())
    return _artwork_service
