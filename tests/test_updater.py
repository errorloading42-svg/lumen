"""The self-updater: what it accepts, what it refuses, and how it swaps the files."""
from __future__ import annotations

import hashlib
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
import requests
from PySide6.QtWidgets import QApplication

from lumen import config, update_apply
from lumen.events import bus
from lumen.services import updater

app = QApplication.instance() or QApplication([])
BASE = f"https://github.com/{updater.REPO}/releases/download/v9.0.0/"


def _release(**changes):
    data = {"tag_name": "v9.0.0", "assets": [
        {"name": updater.ASSET, "browser_download_url": BASE + updater.ASSET, "digest": "sha256:" + "a" * 64}]}
    data.update(changes)
    return data


def test_only_a_higher_version_counts():
    assert updater.is_newer("v1.0.1", "1.0.0") and updater.is_newer("2.0.0", "1.9.9")
    assert not updater.is_newer("v1.0.0", "1.0.0")
    assert not updater.is_newer("0.9.0", "1.0.0")
    assert not updater.is_newer("nightly", "1.0.0")


def test_release_must_come_from_this_repository():
    assert updater.release_info(_release())["version"] == "9.0.0"
    assert updater.release_info(_release(prerelease=True)) is None
    assert updater.release_info(_release(tag_name="latest")) is None
    elsewhere = [{"name": updater.ASSET, "browser_download_url": "https://evil.example/" + updater.ASSET}]
    assert updater.release_info(_release(assets=elsewhere)) is None


class Reply:
    def __init__(self, body: bytes):
        self.body, self.text = body, body.decode("latin-1")

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


PROGRAM = b"MZ" + b"new program"


def test_a_download_is_checked_before_it_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply(PROGRAM))
    info = {"url": BASE + updater.ASSET, "sha256": hashlib.sha256(PROGRAM).hexdigest(), "sha256_url": ""}
    assert updater.download(info, tmp_path / "ok").read_bytes() == PROGRAM
    for name, checksum in (("wrong", "0" * 64), ("missing", "")):
        with pytest.raises(ValueError, match="checksum"):
            updater.download(dict(info, sha256=checksum), tmp_path / name)
        assert not (tmp_path / name / updater.ASSET).exists()


def test_something_that_is_not_a_program_is_refused(tmp_path, monkeypatch):
    page = b"<html>not found</html>"
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply(page))
    info = {"url": BASE + updater.ASSET, "sha256": hashlib.sha256(page).hexdigest(), "sha256_url": ""}
    with pytest.raises(ValueError):
        updater.download(info, tmp_path / "page")
    assert not list((tmp_path / "page").iterdir())


def _program(folder, text):
    folder.mkdir(parents=True)
    (folder / "Lumen.exe").write_text(text)
    return folder / "Lumen.exe"


def test_swapping_replaces_the_program_and_leaves_other_files(tmp_path):
    new, installed = _program(tmp_path / "new", "new"), _program(tmp_path / "installed", "old")
    (installed.parent / "notes.txt").write_text("mine")
    update_apply.swap(new, installed)
    assert installed.read_text() == "new"
    assert sorted(p.name for p in installed.parent.iterdir()) == ["Lumen.exe", "notes.txt"]


def test_a_failed_swap_puts_the_old_version_back(tmp_path, monkeypatch):
    new, installed = _program(tmp_path / "new", "new"), _program(tmp_path / "installed", "old")

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(update_apply.shutil, "copy2", broken)
    with pytest.raises(OSError):
        update_apply.swap(new, installed)
    assert installed.read_text() == "old"
    assert [p.name for p in installed.parent.iterdir()] == ["Lumen.exe"]


def test_swapping_only_ever_replaces_an_existing_program(tmp_path):
    new = _program(tmp_path / "new", "new")
    (tmp_path / "essay.txt").write_text("mine")
    for target in (tmp_path / "essay.txt", tmp_path / "gone.exe"):
        with pytest.raises(OSError):
            update_apply.swap(new, target)
    assert (tmp_path / "essay.txt").read_text() == "mine"


def test_running_from_source_only_announces_a_new_version(monkeypatch, tmp_path):


    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(updater, "_submit", lambda job: job())

    class Latest:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return _release()

    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Latest())
    seen = []
    bus.updateStatus.connect(lambda *args: seen.append(args))
    checker = updater.Updater()
    checker.check(asked=True)
    app.processEvents()
    assert seen[-1] == ("available", "9.0.0") and checker.staged is None
    bus.updateRequested.disconnect(checker._requested)



def test_the_file_people_run_is_the_launcher_when_there_is_one(tmp_path, monkeypatch):
    launcher = _program(tmp_path / "Downloads", "launcher")
    monkeypatch.setattr(update_apply.sys, "executable", str(tmp_path / "app" / "Lumen.exe"))
    (tmp_path / "app").mkdir()
    monkeypatch.delenv("LUMEN_LAUNCHER", raising=False)
    assert update_apply.program_file() == tmp_path / "app" / "Lumen.exe"
    (tmp_path / "app" / "launcher.txt").write_text(str(launcher), encoding="utf-8-sig")
    assert update_apply.program_file() == launcher  # started from a taskbar pin
    monkeypatch.setenv("LUMEN_LAUNCHER", str(launcher))
    (tmp_path / "app" / "launcher.txt").unlink()
    assert update_apply.program_file() == launcher
