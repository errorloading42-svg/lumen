"""Shared settings store for Lumen. JSON at %APPDATA%/Lumen/settings.json."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "Lumen"
CACHE_DIR = APP_DIR / "cache"
ARTWORK_CACHE = CACHE_DIR / "artwork"
CATALOG_CACHE = CACHE_DIR / "catalog.json"
LYRICS_CACHE = CACHE_DIR / "lyrics"
TOKEN_FILE = APP_DIR / "spotify_token.json"
SETTINGS_FILE = APP_DIR / "settings.json"

DEFAULT_SETTINGS: dict = {
    "monitor_id": "",            # "" = primary/app window screen
    "source_mode": "auto",       # auto | demo | spotify  (smtc, follows local Spotify app)
    "edge_light": True,
    "edge_thickness": 18,        # css px
    "edge_glow": 75,             # 0..100
    "edge_always_on": False,     # show light while paused still
    "wallpaper": False,          # album cover as the app's own background
    "wallpaper_blur": 14,
    "clock": True,
    "lyrics": True,
    "volume": 70,
    "liked": [],                 # list of track ids
    "spotify_client_id": "",
    "spotify_redirect_port": 8890,
    "show_controls": True,
    "bounce_bars": True,         # sound bars along the bottom that move with the music
    "bounce_glow": True,         # glow around the cover that pulses with it
    "fullscreen": True,          # False: an ordinary window with a title bar
    "window_rect": [],           # last position and size of that window
    "mini_pos": [],              # where the mini player was left
    "auto_update": True,         # fetch new releases from GitHub and install them on close
    "run_at_login": False,       # start hidden to tray when Windows signs in
    "launch_spotify": True,      # open Spotify with Lumen so SMTC linking works
    "demo_autoplay": True,       # start demo playback on launch
    "window_opacity": 1.0,
    "recent_orientation": 0,
}

_lock = threading.RLock()


def _read() -> dict:
    data = copy.deepcopy(DEFAULT_SETTINGS)
    try:
        if SETTINGS_FILE.exists():
            loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if loaded.get("audio_bounce") is False:  # the single switch these two replaced
                    loaded = {"bounce_bars": False, "bounce_glow": False, **loaded}
                loaded.pop("audio_bounce", None)
                data.update(loaded)
    except Exception:
        pass
    return data


def _write(data: dict) -> None:
    """Replace the file in one step, so a crash mid-write cannot wipe the settings."""
    temp = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, SETTINGS_FILE)


def ensure_dirs() -> None:
    for d in (APP_DIR, CACHE_DIR, ARTWORK_CACHE, LYRICS_CACHE):
        d.mkdir(parents=True, exist_ok=True)


_settings: dict | None = None


def get_settings() -> dict:
    global _settings
    with _lock:
        if _settings is None:
            ensure_dirs()
            _settings = _read()
        return copy.deepcopy(_settings)


def get(key: str, default=None):
    return get_settings().get(key, DEFAULT_SETTINGS.get(key, default))


def save_settings(patch: dict) -> dict:
    """Merge patch into persisted settings and broadcast on the bus."""
    global _settings
    with _lock:
        current = get_settings()
        current.update(patch or {})
        _settings = current
        try:
            _write(current)
        except Exception:
            pass
    try:
        from lumen.events import bus
        bus.settingsChanged.emit(get_settings())
    except Exception:
        pass
    return copy.deepcopy(current)


def reset_settings() -> dict:
    global _settings
    with _lock:
        _settings = copy.deepcopy(DEFAULT_SETTINGS)
        try:
            _write(_settings)
        except Exception:
            pass
    try:
        from lumen.events import bus
        bus.settingsChanged.emit(get_settings())
    except Exception:
        pass
    return copy.deepcopy(_settings)
