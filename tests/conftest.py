"""Keep every test away from the real Windows volume mixer."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def mixer(monkeypatch):
    """A stand-in for Spotify's mixer level."""
    from lumen.services import app_volume

    state = {"level": 55}
    monkeypatch.setattr(app_volume, "get_volume", lambda: state["level"])
    monkeypatch.setattr(app_volume, "set_volume", lambda value: state.update(level=value) or True)
    return state


@pytest.fixture(autouse=True)
def tray(monkeypatch):
    """Never hide the real Spotify window; record that a hidden launch asked for it."""
    from lumen.services import launcher

    asked = []
    monkeypatch.setattr(launcher, "_to_tray", lambda: asked.append(True))
    monkeypatch.setattr(launcher, "_end_process", lambda pid: None)
    monkeypatch.setattr(launcher, "_ask_to_close", lambda window: None)
    return asked
