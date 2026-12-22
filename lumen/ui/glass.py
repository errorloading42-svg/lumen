"""Device-independent glass, typography and artwork primitives."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import blake2s
from math import cos, pi, sin

from PIL import Image, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QAbstractButton

from lumen.events import bus
from lumen.services.artwork import get_artwork_service
from lumen.theme import AMBER, INK, ui_font


def tint(color, alpha):
    result = QColor(color)
    result.setAlpha(max(0, min(255, int(alpha))))
    return result


def elide_text(font_metrics, text, width):
    return font_metrics.elidedText(str(text or ""), Qt.TextElideMode.ElideRight, max(0, int(width)))


def label(p, rect, text, font, color=INK, alignment=Qt.AlignmentFlag.AlignLeft):
    r = QRectF(rect)
    p.setFont(font)
    p.setPen(color)
    p.drawText(r, alignment | Qt.AlignmentFlag.AlignVCenter,
               elide_text(p.fontMetrics(), text, r.width()))


def eyebrow(size=10):
    font = ui_font(size, QFont.Weight.DemiBold)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.9)
    return font


def paint_shadow(painter, rect, radius=22, opacity=1.0):
    r = QRectF(rect)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    for spread, alpha in ((8, 5), (5, 9), (2, 20)):
        painter.setBrush(QColor(0, 0, 0, int(alpha * opacity)))
        painter.drawRoundedRect(r.adjusted(-spread, 3-spread, spread, 3+spread), radius+spread, radius+spread)
    painter.restore()


def paint_glass_panel(painter, rect, radius, accent=None, opacity=1.0):
    r = QRectF(rect).adjusted(.5, .5, -.5, -.5)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(painter.opacity() * opacity)
    fill = QLinearGradient(r.topLeft(), r.bottomRight())
    fill.setColorAt(0, QColor(52, 49, 51, 228))
    fill.setColorAt(.54, QColor(27, 26, 30, 238))
    fill.setColorAt(1, QColor(17, 18, 22, 241))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(r, radius, radius)
    if accent:
        wash = QLinearGradient(r.topLeft(), r.bottomRight())
        wash.setColorAt(0, tint(accent, 20))
        wash.setColorAt(.72, tint(accent, 0))
        painter.setBrush(wash)
        painter.drawRoundedRect(r, radius, radius)
    rim = QLinearGradient(r.topLeft(), r.bottomRight())
    rim.setColorAt(0, QColor(255, 247, 230, 81))
    rim.setColorAt(.45, QColor(255, 255, 255, 30))
    rim.setColorAt(1, tint(accent or INK, 49))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(rim, 1))
    painter.drawRoundedRect(r, radius, radius)
    painter.restore()


def round_window(p, rect, radius):
    """Cut the window's corners smoothly out of whatever has been painted, and rim the edge."""
    r = QRectF(rect)
    square, rounded = QPainterPath(), QPainterPath()
    square.addRect(r)
    rounded.addRoundedRect(r, radius, radius)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    p.fillPath(square.subtracted(rounded), QColor(0, 0, 0))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    p.setPen(QPen(tint(INK, 52), 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), radius - .5, radius - .5)
    p.restore()


def draw_art(p, pixmap, target, radius=0):
    if pixmap is None or pixmap.isNull():
        return
    r = QRectF(target)
    if r.isEmpty():
        return
    src = QRectF(pixmap.rect())
    scale = max(r.width()/src.width(), r.height()/src.height())
    crop = QRectF(0, 0, r.width()/scale, r.height()/scale)
    crop.moveCenter(src.center())
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if radius:
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
    p.drawPixmap(r, pixmap, crop)
    p.restore()


def rounded_art(pixmap, size, radius):
    dims = QSize(size, size) if isinstance(size, int) else QSize(size)
    result = QPixmap(dims)
    result.fill(Qt.GlobalColor.transparent)
    p = QPainter(result)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_art(p, pixmap, QRectF(result.rect()), radius)
    p.end()
    return result


_cache = OrderedDict()


def _invalidate(url):
    for key in tuple(_cache):
        if key[0] == url:
            del _cache[key]


bus.artworkReady.connect(_invalidate)


def _liked_cover(size):
    """Liked Songs has no picture of its own: a heart on a warm-to-violet field."""
    key = ("liked-cover", size)
    if key not in _cache:
        pix = QPixmap(size, size)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        field = QLinearGradient(0, 0, size, size)
        field.setColorAt(0, QColor("#5b3fd1"))
        field.setColorAt(.55, QColor("#a2489a"))
        field.setColorAt(1, QColor("#f08a54"))
        p.fillRect(pix.rect(), field)
        side = size * .46
        draw_icon(p, "heart_filled", QRectF((size-side)/2, (size-side)/2, side, side), QColor(255, 246, 238))
        p.end()
        _cache[key] = pix
    return _cache[key]


def artwork(item, size=128):
    """Cache the presentation layer too: scrolling never re-decodes an image."""
    if getattr(item, "source", "") == "liked" and not getattr(item, "artwork_url", ""):
        return _liked_cover(size)
    url = getattr(item, "artwork_url", "") or ""
    title = (getattr(item, "album", "") or getattr(item, "title", "") or "Lumen")
    artist = getattr(item, "artist", "") or "Lumen"
    key = (url, title, artist, size)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    service = get_artwork_service()
    pix = service.pixmap(url, size) if url else None
    if pix is None or pix.isNull():
        if url:
            service.fetch(url)
        seed = f"{title} / {artist}"
        pix = service.placeholder(seed, size).copy()
        hue = blake2s(seed.encode(), digest_size=2).digest()
        shade = QColor.fromHsv(hue[0] * 359 // 255, 125, 215)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 256, size / 256)
        glow = QRadialGradient(174, 89, 214)
        glow.setColorAt(0, tint(shade, 210))
        glow.setColorAt(1, tint(shade, 10))
        p.fillRect(QRectF(0, 0, 256, 256), glow)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 247, 229, 68), 1.1))
        p.save()
        p.translate(143, 125)
        p.rotate(-28 + hue[1] % 64)
        for n in range(24):
            r = QRectF(-34-n*2.1, -108, 68+n*3, 216)
            p.drawEllipse(r)
            p.rotate(2.4)
        p.restore()
        if size >= 100:
            label(p, QRectF(15, 11, 225, 20), artist.upper(), eyebrow(9))
            label(p, QRectF(13, 167, 225, 79), title[:1].upper(), ui_font(65, QFont.Weight.Light))
        p.end()
    _cache[key] = pix
    while len(_cache) > 72:
        _cache.popitem(last=False)
    return pix


def blurred_art(item):
    # Downsample before enlargement; the small surface doubles as a cheap low-pass filter.
    return artwork(item, 256).scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)


def backdrop_art(item, blur):
    """The cover as the app's own background: still recognisable, softened by ``blur`` (0-30)."""
    url = getattr(item, "artwork_url", "") or ""
    if not url or get_artwork_service().pixmap(url, 512) is None:
        return blurred_art(item)  # no cover (yet): a soft wash of colour instead
    source = artwork(item, 512)
    key = ("backdrop", url, int(blur), source.cacheKey())
    if key not in _cache:
        picture = source
        if blur > 0:
            image = source.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            soft = Image.frombuffer("RGBA", (image.width(), image.height()), bytes(image.constBits()),
                                    "raw", "RGBA", image.bytesPerLine(), 1).filter(ImageFilter.GaussianBlur(blur * .6))
            data = soft.tobytes()
            picture = QPixmap.fromImage(QImage(data, soft.width, soft.height, soft.width * 4,
                                               QImage.Format.Format_RGBA8888))
        _cache[key] = picture
    return _cache[key]


def draw_icon(painter, name, rect, color=INK, weight=1.6):
    r = QRectF(rect)
    side = min(r.width(), r.height())
    p = painter
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(r.center() - QPointF(side/2, side/2))
    p.scale(side/24, side/24)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(color, weight, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def line(*points, fill=False):
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(*point)
        if fill:
            path.closeSubpath()
            p.fillPath(path, color)
        p.drawPath(path)

    if name == "search":
        p.drawEllipse(QRectF(3.8, 3.8, 12.7, 12.7))
        line((15, 15), (20.5, 20.5))
    elif name in ("play", "next", "prev"):
        if name == "prev":
            p.translate(24, 0)
            p.scale(-1, 1)
        line((6, 4.5), (18, 12), (6, 19.5), fill=True)
        if name != "play":
            line((19, 5), (19, 19))
    elif name == "pause":
        p.setBrush(color)
        for x in (6, 14):
            p.drawRoundedRect(QRectF(x, 4.5, 3.5, 15), .7, .7)
    elif name == "shuffle":
        line((3, 7), (6, 7), (16, 17), (21, 17))
        line((3, 17), (6, 17), (9, 14))
        line((14, 9), (16, 7), (21, 7))
        for y in (7, 17):
            line((18.5, y-2.5), (21, y), (18.5, y+2.5))
    elif name in ("repeat", "repeat_one"):
        line((3.5, 12), (3.5, 9), (6, 6.5), (19.5, 6.5))
        line((17, 4), (20, 6.5), (17, 9))
        line((20.5, 12), (20.5, 15), (18, 17.5), (4.5, 17.5))
        line((7, 15), (4, 17.5), (7, 20))
        if name == "repeat_one":
            line((10, 11.5), (12, 10), (12, 14.5))
    elif name.startswith("heart"):
        path = QPainterPath(QPointF(12, 20))
        path.cubicTo(-6, 8, 5, -1, 12, 7)
        path.cubicTo(19, -1, 30, 8, 12, 20)
        if name == "heart_filled":
            p.fillPath(path, color)
        p.drawPath(path)
    elif name == "lyrics":
        line((5, 4.5), (19, 4.5), (21, 6.5), (21, 16), (19, 18), (10, 18), (6, 21), (6, 18), (3, 16), (3, 7), (5, 4.5))
        for x in (8, 14):
            line((x+1, 9), (x, 12), (x+1.8, 12))
    elif name == "queue":
        for y in (6, 12, 18):
            line((4, y), (5, y))
            line((9, y), (20, y))
    elif name == "volume":
        line((3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15), fill=True)
        p.drawArc(QRectF(8, 6.5, 10, 11), -54*16, 108*16)
        p.drawArc(QRectF(6, 3, 16, 18), -50*16, 100*16)
    elif name == "dots":
        p.setBrush(color)
        for x in (5, 12, 19):
            p.drawEllipse(QPointF(x, 12), 1, 1)
    elif name == "chevron":
        line((9, 6), (15, 12), (9, 18))
    elif name == "gear":
        points = []
        for i in range(32):
            angle = i*pi/16
            rad = (9.5, 9.5, 7.5, 7.5)[i % 4]
            points.append((12+rad*cos(angle), 12+rad*sin(angle)))
        line(*points, points[0])
        p.drawEllipse(QRectF(8.6, 8.6, 6.8, 6.8))
    elif name == "minimize":
        line((5, 15), (19, 15))
    elif name == "devices":
        p.drawRoundedRect(QRectF(2.5, 5, 13, 10), 1.8, 1.8)
        line((5.5, 19), (12.5, 19))
        line((9, 15), (9, 19))
        p.drawRoundedRect(QRectF(17.5, 9, 5, 10), 1.5, 1.5)
        p.drawPoint(QPointF(20, 16))
    elif name == "mini":
        p.drawRoundedRect(QRectF(3, 5, 18, 14), 2.5, 2.5)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(11.5, 11.5, 7, 5), 1, 1)
    elif name == "expand":
        line((14, 4.5), (19.5, 4.5), (19.5, 10))
        line((19.5, 4.5), (13.5, 10.5))
        line((10, 19.5), (4.5, 19.5), (4.5, 14))
        line((4.5, 19.5), (10.5, 13.5))
    elif name == "maximize":
        p.drawRoundedRect(QRectF(5.5, 5.5, 13, 13), 2.5, 2.5)
    elif name == "restore":
        p.drawRoundedRect(QRectF(4.5, 8.5, 11, 11), 2, 2)
        line((9, 5), (17.5, 5), (19, 6.5), (19, 15))
    elif name == "close":
        line((6, 6), (18, 18))
        line((18, 6), (6, 18))
    elif name == "check":
        line((4, 12), (9.5, 17), (20, 6))
    elif name == "spotify":
        p.drawEllipse(QRectF(2, 2, 20, 20))
        for i in range(3):
            y = 8+i*3.4
            path = QPainterPath(QPointF(6+i*.5, y))
            path.quadTo(12, y-2.5+i*.25, 18-i*.7, y+1)
            p.drawPath(path)
    p.restore()


class IconButton(QAbstractButton):
    def __init__(self, icon, title, parent=None):
        super().__init__(parent)
        self.icon_name = icon
        self.accent = QColor(AMBER)
        self.active = False
        self.emphasis = False
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        ink = self.accent if self.active else INK
        p.setPen(Qt.PenStyle.NoPen)
        if self.emphasis:
            p.setBrush(tint(INK, 246 if not self.isDown() else 202))
            p.drawEllipse(r)
            ink = QColor(33, 26, 24)
        elif self.underMouse() or self.hasFocus() or self.isDown():
            p.setBrush(tint(ink, 38 if self.isDown() else 22))
            p.drawRoundedRect(r, 10, 10)
        side = min(20, r.width()*.59, r.height()*.59)
        icon = QRectF(0, 0, side, side)
        icon.moveCenter(r.center())
        draw_icon(p, self.icon_name, icon, tint(ink, 245 if self.isEnabled() else 75))
        p.end()
