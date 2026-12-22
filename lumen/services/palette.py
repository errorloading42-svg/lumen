"""Album-art colour extraction and palette tracking."""
from __future__ import annotations

import colorsys
import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, Signal
from PySide6.QtGui import QPixmap

from lumen.events import bus
from lumen.models import Palette


def _rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1, s, v))


def _make_palette(color: tuple[int, int, int], secondary=None) -> Palette:
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in color))
    primary = _rgb(h, max(.52, s), max(.68, v))
    other = secondary or _rgb(h + .045, max(.6, s), .78)
    accent = _rgb(h, max(.28, s * .55), 1.0)
    glow = _rgb(h, max(.72, s), 1.0)
    background = _rgb(h, min(.55, max(.2, s)), .065)
    mood = "warm" if h < .16 or h > .91 else "cool" if .43 < h < .78 else "vivid"
    return Palette(primary, other, accent, glow, background, mood)


def placeholder_palette(seed: str) -> Palette:
    digest = hashlib.sha256(str(seed).encode("utf-8", "replace")).digest()
    return _make_palette(_rgb((.015 + digest[0] / 255 * .13) % 1,
                              .58 + digest[1] / 255 * .3, .74))


def extract_palette(source) -> Palette:
    try:
        if isinstance(source, tuple) and len(source) >= 3:
            return _make_palette(tuple(max(0, min(255, int(x))) for x in source[:3]))
        if isinstance(source, QPixmap):
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not source.save(buffer, "PNG"):
                return placeholder_palette("")
            buffer.close()
            image = Image.open(io.BytesIO(bytes(data)))
        elif isinstance(source, Image.Image):
            image = source.copy()
        else:
            image = Image.open(str(source))
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((100, 100))
        quantized = image.quantize(colors=16, method=Image.Quantize.MEDIANCUT)
        colors = quantized.getcolors() or []
        palette = quantized.getpalette() or []
        candidates = []
        for count, index in colors:
            rgb = tuple(palette[index * 3:index * 3 + 3])
            if len(rgb) != 3:
                continue
            _, sat, value = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
            score = count * (.12 + sat ** 1.5) * (.12 + value) * min(1, value * 4)
            candidates.append((score, rgb))
        candidates.sort(reverse=True)
        if not candidates:
            return placeholder_palette("")
        primary = candidates[0][1]
        secondary = next((rgb for _, rgb in candidates[1:]
                          if sum(abs(a - b) for a, b in zip(rgb, primary)) > 65), None)
        return _make_palette(primary, secondary)
    except (OSError, ValueError, TypeError, AttributeError):
        return placeholder_palette(str(source))


class PaletteTracker(QObject):
    paletteChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette = placeholder_palette("")
        self._url = ""
        self._seed = ""
        bus.trackChanged.connect(self._track_changed)
        bus.artworkReady.connect(self._artwork_ready)

    def palette(self) -> Palette:
        return self._palette

    def _publish(self, palette: Palette) -> None:
        self._palette = palette
        self.paletteChanged.emit(palette)
        bus.colorsChanged.emit(palette)

    def _track_changed(self, track) -> None:
        self._seed = (getattr(track, "id", "") or getattr(track, "title", "") or "")
        self.set_artwork(getattr(track, "artwork_url", "") or "")

    def set_artwork(self, url: str) -> None:
        self._url = url or ""
        if not self._url:
            self._publish(placeholder_palette(self._seed))
            return
        try:
            from lumen.services.artwork import get_artwork_service
            service = get_artwork_service()
            path = service.path_for(self._url)
            if path and Path(path).is_file():
                self._publish(extract_palette(path))
            else:
                self._publish(placeholder_palette(self._seed or self._url))
                service.fetch(self._url)
        except Exception:
            self._publish(placeholder_palette(self._seed or self._url))

    def _artwork_ready(self, url: str) -> None:
        if url == self._url and url:
            self.set_artwork(url)
