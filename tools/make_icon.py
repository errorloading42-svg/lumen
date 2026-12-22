"""Generate the Lumen app icon: assets/lumen.ico and assets/lumen.png.

Usage: python tools/make_icon.py
"""
from __future__ import annotations

from math import hypot
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parents[1] / "assets"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
CANVAS = 1024

TILE_TOP = (28, 26, 34)        # #1c1a22
TILE_BOTTOM = (11, 11, 15)     # #0b0b0f
AMBER = (255, 154, 60)         # #FF9A3C
AMBER_LIGHT = (255, 208, 138)  # #FFD08A


def _vertical_mask() -> Image.Image:
    return Image.linear_gradient("L").resize((CANVAS, CANVAS))


def _diagonal_mask() -> Image.Image:
    mask = Image.new("L", (256, 256))
    mask.putdata([(x + y) // 2 for y in range(256) for x in range(256)])
    return mask.resize((CANVAS, CANVAS), Image.Resampling.BILINEAR)


def _corner_weight() -> Image.Image:
    """Full strength in the corners, half strength along the middle of each edge."""
    mask = Image.new("L", (256, 256))
    mask.putdata([
        round(255 * (0.5 + 0.5 * min(1.0, max(0.0, (hypot(x - 127.5, y - 127.5) / 181 - 0.64) / 0.2))))
        for y in range(256) for x in range(256)
    ])
    return mask.resize((CANVAS, CANVAS), Image.Resampling.BILINEAR)


def _gradient(start: tuple, end: tuple, mask: Image.Image) -> Image.Image:
    size = (CANVAS, CANVAS)
    return Image.composite(Image.new("RGBA", size, end), Image.new("RGBA", size, start), mask)


def _paint(base: Image.Image, fill: Image.Image, alpha: Image.Image) -> None:
    layer = fill.copy()
    layer.putalpha(alpha)
    base.alpha_composite(layer)


def _glow(shape: Image.Image, radius: int, strength: float, clip: Image.Image) -> Image.Image:
    soft = shape.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: min(255, round(v * strength)))
    return ImageChops.multiply(soft, clip)


def render(size: int) -> Image.Image:
    # Small sizes drop the margin and thicken strokes so the mark stays readable.
    small = size <= 32
    margin = 0 if small else 32
    radius = 230
    inset = margin + (28 if small else 48)
    stroke = 60 if small else 24
    bar_width, gap = (148, 82) if small else (104, 72)
    heights = (360, 540, 270) if small else (300, 460, 220)

    tile = Image.new("L", (CANVAS, CANVAS), 0)
    ImageDraw.Draw(tile).rounded_rectangle(
        (margin, margin, CANVAS - margin - 1, CANVAS - margin - 1), radius, fill=255)

    icon = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    _paint(icon, _gradient(TILE_TOP, TILE_BOTTOM, _vertical_mask()), tile)

    ring = Image.new("L", (CANVAS, CANVAS), 0)
    ImageDraw.Draw(ring).rounded_rectangle(
        (inset, inset, CANVAS - inset - 1, CANVAS - inset - 1),
        radius - (inset - margin), outline=255, width=stroke)
    ring = ImageChops.multiply(ring, _corner_weight())
    warm = _gradient(AMBER, AMBER_LIGHT, _diagonal_mask())
    _paint(icon, warm, _glow(ring, 34, 1.7, tile))
    _paint(icon, warm, ring)

    bars = Image.new("L", (CANVAS, CANVAS), 0)
    draw = ImageDraw.Draw(bars)
    left = (CANVAS - (3 * bar_width + 2 * gap)) // 2
    for index, height in enumerate(heights):
        x = left + index * (bar_width + gap)
        top = (CANVAS - height) // 2
        draw.rounded_rectangle((x, top, x + bar_width, top + height), bar_width // 2, fill=255)
    light = _gradient(AMBER_LIGHT, AMBER, _vertical_mask())
    _paint(icon, light, _glow(bars, 40, 0.6, tile))
    _paint(icon, light, bars)

    return icon.resize((size, size), Image.Resampling.LANCZOS)


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    images = {size: render(size) for size in ICO_SIZES}
    largest = images[max(ICO_SIZES)]
    largest.save(ASSETS / "lumen.png")
    largest.save(
        ASSETS / "lumen.ico",
        format="ICO",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=[image for size, image in images.items() if size != max(ICO_SIZES)],
    )
    print(f"wrote {ASSETS / 'lumen.png'}")
    print(f"wrote {ASSETS / 'lumen.ico'} ({', '.join(map(str, ICO_SIZES))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
