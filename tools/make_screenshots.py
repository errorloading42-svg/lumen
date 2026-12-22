"""Draw the README screenshots.

Everything shown is made up: the artists, the songs and the cover art, which this
script paints itself. It runs offscreen against a throwaway settings folder, so it
never touches your own Lumen or Spotify.

    python tools/make_screenshots.py
"""
from __future__ import annotations

import math
import os
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
_scratch = tempfile.TemporaryDirectory(prefix="lumen-shots-")
os.environ["APPDATA"] = _scratch.name
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

from lumen import config  # noqa: E402
from lumen.events import bus  # noqa: E402
from lumen.models import Album, Track  # noqa: E402
from lumen.services import my_artists  # noqa: E402
from lumen.services.loopback import BANDS  # noqa: E402
from lumen.services.smtc import SMTCService, SMTCSnapshot  # noqa: E402

SMTCService.start = lambda self: None

from lumen.services.playback import PlaybackController  # noqa: E402
from lumen.ui.main_window import MainWindow  # noqa: E402

SIZE = 900


# ---- cover art ------------------------------------------------------------------------------

def _rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def _sky(top: str, bottom: str) -> Image.Image:
    a, b = _rgb(top), _rgb(bottom)
    column = Image.new("RGB", (1, SIZE))
    for y in range(SIZE):
        t = y / (SIZE - 1)
        column.putpixel((0, y), tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    return column.resize((SIZE, SIZE))


def _grain(image: Image.Image, seed: int, amount: int = 14) -> Image.Image:
    noise = random.Random(seed).randbytes(SIZE * SIZE)
    speckle = Image.frombytes("L", (SIZE, SIZE), noise).point(lambda v: 128 + (v - 128) * amount // 128)
    return ImageChops.overlay(image, Image.merge("RGB", (speckle,) * 3))


def _disc(image, centre, radius, colour, blur=0):
    layer = Image.new("L", image.size, 0)
    x, y = centre
    ImageDraw.Draw(layer).ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    if blur:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    image.paste(Image.new("RGB", image.size, _rgb(colour)), (0, 0), layer)


def hills(seed, top, bottom, sun, layers):
    image, rng = _sky(top, bottom), random.Random(seed)
    _disc(image, (SIZE * .62, SIZE * .40), SIZE * .17, sun, 3)
    draw = ImageDraw.Draw(image)
    for n, colour in enumerate(layers):
        base, phase = SIZE * (.56 + n * .13), rng.random() * 6
        points = [(x, base + math.sin(x / 150 + phase) * 46 + math.sin(x / 61 + phase * 2) * 17)
                  for x in range(0, SIZE + 12, 12)]
        draw.polygon(points + [(SIZE, SIZE), (0, SIZE)], fill=_rgb(colour))
    return _grain(image, seed)


def rings(seed, top, bottom, ink):
    image = _sky(top, bottom)
    draw = ImageDraw.Draw(image)
    for n in range(17):
        r = 40 + n * 31
        draw.arc((SIZE * .5 - r, SIZE * .72 - r, SIZE * .5 + r, SIZE * .72 + r), 180, 360, fill=_rgb(ink), width=9)
    return _grain(image, seed)


def stripes(seed, ground, colours):
    image = Image.new("RGB", (SIZE, SIZE), _rgb(ground))
    draw = ImageDraw.Draw(image)
    for n, colour in enumerate(colours):
        x = 140 + n * 120
        draw.rounded_rectangle((x, 170 + n * 42, x + 90, SIZE - 120 - n * 18), 45, fill=_rgb(colour))
    return _grain(image, seed)


def moons(seed, top, bottom, first, second):
    image = _sky(top, bottom)
    _disc(image, (SIZE * .40, SIZE * .47), SIZE * .25, first, 2)
    _disc(image, (SIZE * .62, SIZE * .55), SIZE * .21, second, 2)
    _disc(image, (SIZE * .66, SIZE * .30), SIZE * .045, first, 1)
    return _grain(image, seed)


def lettered(image: Image.Image, title: str, ink: str) -> Image.Image:
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("georgia.ttf", 52)
    except OSError:
        font = ImageFont.load_default(52)
    draw.text((56, 48), title, font=font, fill=_rgb(ink))
    return image


ARTISTS = [
    ("Marlow Fen", hills(1, "#f2a65a", "#7b2d55", "#ffe3b0", ("#8e3b5c", "#56254a", "#2b1634"))),
    ("Ada Kestrel", moons(2, "#10233f", "#1f5f6b", "#f3d9a4", "#e2725b")),
    ("The Night Ferries", rings(3, "#0e1a2b", "#3a1c4a", "#f08a5d")),
    ("Solvei", hills(4, "#bfe0d2", "#2f6f73", "#fff6da", ("#3d7a6d", "#24534f", "#123433"))),
    ("Paper Orchard", stripes(5, "#f1e6d2", ("#d1495b", "#edae49", "#00798c", "#30638e", "#003d5b"))),
    ("Halden", moons(6, "#2a1210", "#8a2d1c", "#f6b26b", "#40101f")),
]
SONGS = ["Harbour Lights", "Second Winter", "Paper Boats", "Kettle On", "Long Way Round", "Low Tide",
         "Salt Lamps", "Northbound", "Glasshouse", "Slow Weather", "Open Window", "Last Tram"]
PLAYLISTS = [("Late drives", rings(11, "#061a23", "#155263", "#ffc15e")),
             ("Rainy desk", hills(12, "#8fa6bf", "#2d3a58", "#e8eef5", ("#3f4f6f", "#2a3450", "#171e33"))),
             ("Sunday, slowly", moons(13, "#f7c59f", "#e56b6f", "#fff1d6", "#6d597a")),
             ("Gym", stripes(14, "#191923", ("#ff5d5d", "#ff9f45", "#ffd93d", "#6bcb77", "#4d96ff")))]


def save(image: Image.Image, name: str) -> str:
    path = Path(_scratch.name) / f"{name}.png"
    image.save(path)
    return str(path)


# ---- the app --------------------------------------------------------------------------------

class Meter:
    """A still frame of a song: strong bass tapering to quiet highs."""
    level = .72
    bands = [max(.07, (.55 + .45 * math.sin(i * .9) * math.cos(i * .37)) * (1 - i / (BANDS * 1.25))) for i in range(BANDS)]

    def start(self):
        pass

    def stop(self):
        pass


class Spotify:
    def is_authenticated(self):
        return True

    def has_scope(self, name):
        return True

    def __getattr__(self, name):
        return lambda *args, **kwargs: True


def pump(seconds: float):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(.01)


def shoot(widget, name: str):
    OUT.mkdir(parents=True, exist_ok=True)
    widget.grab().save(str(OUT / f"{name}.png"))
    Image.open(OUT / f"{name}.png").save(OUT / f"{name}.png", optimize=True)
    print("wrote", (OUT / f"{name}.png").relative_to(ROOT))


def main():
    covers = {name: save(art, f"artist{n}") for n, (name, art) in enumerate(ARTISTS)}
    now_playing = save(lettered(ARTISTS[0][1].copy(), "Low Tide", "#fff1d8"), "now")
    my_artists.save([Album(id=f"artist-{n}", title=name, artist=name, artwork_url=covers[name], source="artist")
                     for n, (name, _) in enumerate(ARTISTS)])
    songs = [Track(id=f"song{n}", title=title, artist="Marlow Fen", album="Low Tide", duration_ms=214_000,
                   artwork_url=now_playing if n < 6 else covers["Solvei"], source="spotify")
             for n, title in enumerate(SONGS)]
    config.ensure_dirs()
    config.save_settings({"source_mode": "spotify", "lyrics": False, "fullscreen": False, "wallpaper": True,
                          "wallpaper_blur": 22, "edge_light": False, "launch_spotify": False})

    controller = PlaybackController(spotify_api=Spotify())
    window = MainWindow(controller)
    window.set_spotify_api(controller.spotify)
    window.bounce.meter = Meter()
    window.resize(1440, 900)
    window.show()
    controller._on_smtc(SMTCSnapshot(title=SONGS[0], artist="Marlow Fen", album="Low Tide", duration_ms=214_000,
                                     position_ms=83_000, is_playing=True, status="playing", artwork_path=now_playing))
    bus.artistSongsReady.emit("Marlow Fen", songs)
    pump(1.5)
    shoot(window, "main")

    window._show_flyout()
    pump(.5)
    shoot(window, "hover-list")
    window._flyout.hide()

    window.choose_shelf("playlists")
    cards = [Album(id="liked-songs", title="Liked Songs", artist="Your library", source="liked")]
    cards += [Album(id=f"playlist-p{n}", title=title, artist="you", artwork_url=save(art, f"list{n}"),
                    source="playlist") for n, (title, art) in enumerate(PLAYLISTS)]
    bus.playlistsReady.emit(cards)
    pump(.6)
    window.coverflow.step(1)
    pump(.6)
    window._preview_album(window.coverflow.current_album())
    pump(.2)
    bus.cardSongsReady.emit(window.coverflow.current_album().id, songs[3:], "")
    pump(.6)
    shoot(window, "playlists")

    window.show_mini()
    pump(1.0)
    shoot(window.mini, "mini-player")
    controller.shutdown()


if __name__ == "__main__":
    main()
