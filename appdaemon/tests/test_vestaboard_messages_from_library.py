"""Tests for MessagesFromLibraryApp: which saved message it shows, and with which values."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps"))

from conftest import until
from providers.vestaboard.character_encoding import text_to_grid
from vestaboard_apps.automations.messages_from_library.messages_from_library_app import MessagesFromLibraryApp

LIVE = {"template": "RACK {sensor.ups_load|0%}", "refresh_interval_minutes": 5}


def _saved(name: str, **changes) -> dict:
    return {
        "frame_id": name, "characters": text_to_grid(name), "creator": "Sam", "created_at": 1.0, "rating": 4,
        "name": name, "category": "message", "template": None, "refresh_interval_minutes": None, **changes,
    }


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "frame-library.json"


@pytest.fixture
def app(path: Path) -> MessagesFromLibraryApp:
    app = MessagesFromLibraryApp(MagicMock(), MagicMock())
    app.args = {"frame_library_path": str(path), "min_stars": 3, "ttl_minutes": 30, "should_expire": True}
    app.name = "messages_from_library"
    app.log, app.fire_event, app.listen_event = MagicMock(), MagicMock(), MagicMock()
    app.initialize()
    app.fire_event.reset_mock()
    return app


def _shown(app: MessagesFromLibraryApp, *requests: dict) -> dict:
    """What the controller is asked to show: on the timer, or after a request."""
    app.fire_event.reset_mock()
    asyncio.run(app._handle_generate_request(*requests, preview_only=False) if requests else app._generate_and_push())
    (sent,) = [call.kwargs for call in app.fire_event.call_args_list if call.kwargs["command"] == "push_automation_frame"]
    return json.loads(sent["payload"])


@pytest.mark.parametrize("requests", [(), ({"override_ttl": True},), ({"_preview_short_ttl": True},)])
def test_a_saved_live_message_goes_out_with_its_template(app, path, requests):
    """Without it the board showed the name of the sensor instead of its value."""
    path.write_text(json.dumps([_saved("LIVE", **LIVE)]))
    shown = _shown(app, *requests)
    assert {key: shown[key] for key in LIVE} == LIVE
    assert json.loads(shown["characters"]) == text_to_grid("LIVE")


def test_a_message_without_live_values_has_no_template(app, path):
    path.write_text(json.dumps([_saved("LIVE", **LIVE)]))
    _shown(app)
    path.write_text(json.dumps([_saved("PLAIN")]))
    assert LIVE.keys().isdisjoint(_shown(app))
    path.write_text(json.dumps([_saved("LIVE", **LIVE)]))
    _shown(app)
    path.write_text(json.dumps([_saved("LOW", rating=1)]))  # so a curated message follows a live one
    assert LIVE.keys().isdisjoint(_shown(app))


def test_what_was_saved_changed_or_deleted_counts_at_once(app, path):
    for name in ("FIRST", "SECOND"):
        path.write_text(json.dumps([_saved(name)]))
        assert json.loads(_shown(app)["characters"]) == text_to_grid(name)


@pytest.mark.parametrize("damage", [
    lambda path: path.unlink(),
    lambda path: path.write_text(path.read_text()[:-40]),
    lambda path: path.write_bytes(b"[{\xff"),
    lambda path: path.write_text("{}"),
    lambda path: path.write_text(""),
    lambda path: path.write_text('[{"frame_id": "x"}]'),
], ids=["missing", "half", "not text", "no list", "empty", "no frame"])
def test_a_file_that_cannot_be_read_keeps_the_last_good_list(app, path, damage):
    path.write_text(json.dumps([_saved("GOOD")]))
    _shown(app)
    path.with_suffix(".json.bak").write_text(json.dumps([_saved("BACKUP")]))
    damage(path)
    before = {file.name: file.read_bytes() for file in path.parent.iterdir()}
    assert json.loads(_shown(app)["characters"]) == text_to_grid("GOOD")
    assert any("last good list of 1 frame(s)" in str(call) for call in app.log.call_args_list)
    # It only reads. The configuration app owns the file and its backup.
    assert {file.name: file.read_bytes() for file in path.parent.iterdir()} == before


def test_a_library_that_hangs_keeps_the_last_good_list_and_one_thread(app, path, share, monkeypatch):
    """Every read that hangs in the pool of all apps takes a thread from them. Name lookups need one too."""
    path.write_text(json.dumps([_saved("GOOD")]))
    _shown(app)
    path.write_text(json.dumps([_saved("NEW")]))
    monkeypatch.setattr(app._files, "_time_limit_s", 0.05)
    share.calls.clear()

    async def scenario() -> None:
        share.stops()
        for _ in range(3):
            assert await asyncio.wait_for(app.generate_frame(), 1) == text_to_grid("GOOD")
        assert share.waiting == len(share.calls) == 1
        assert share.on_the_loop == []
        assert any("last good list of 1 frame(s)" in str(call) for call in app.log.call_args_list)
        share.answers()
        await until(lambda: not app._files.stuck)
        assert await app.generate_frame() == text_to_grid("NEW")

    asyncio.run(scenario())


def test_without_a_library_a_curated_message_is_shown(app, path):
    assert any(any(row) for row in json.loads(_shown(app)["characters"]))
    assert not path.exists()
