"""Bundled art must be visible and bad data must preserve the board display.

Uses only the standard library so this focused suite can also run with
``python3 -m unittest discover -s appdaemon/tests -p test_art_from_library_app.py``.
"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, mock_open, patch

_APPDAEMON_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_APPDAEMON_ROOT))
sys.path.insert(0, str(_APPDAEMON_ROOT / "apps"))

with patch.dict(sys.modules, {"hassapi": SimpleNamespace(Hass=type("Hass", (), {}))}):
    from vestaboard_apps.automations.art_from_library.art_from_library_app import (
        ArtFromLibraryApp,
    )


def _grid(code: int) -> list[list[int]]:
    return [[code] * 22 for _ in range(6)]


def _make_app(library: list) -> ArtFromLibraryApp:
    app = ArtFromLibraryApp.__new__(ArtFromLibraryApp)
    app.name = "test_art_from_library"
    app.args = {}
    app._library = library
    app.log = MagicMock()
    app.fire_event = MagicMock()
    app.push_frame = MagicMock()
    app.create_task = lambda coro: asyncio.run(coro)
    app._clear_random_interval_handle = MagicMock()
    app._start_random_interval = MagicMock()
    return app


def _generate(app: ArtFromLibraryApp, route: str) -> None:
    if route == "scheduled":
        app._on_random_fire({})
    else:
        app._on_generate_event(
            "vb_auto_generate",
            {"automation_id": app.name, "generate_kwargs": {"override_ttl": True}},
            {},
        )


class TestArtFromLibrary(unittest.TestCase):
    def test_all_bundled_art_can_be_displayed_through_both_routes(self):
        app = _make_app([])
        app._load_library()
        self.assertTrue(app._library)
        for art in app._library:
            for route in ("scheduled", "manual"):
                with self.subTest(art=art["name"], route=route):
                    selected = _make_app([art])
                    _generate(selected, route)
                    selected.push_frame.assert_called_once()
                    self.assertEqual(selected.push_frame.call_args.args[0], art["characters"])

    def test_checkerboard_alternates_actual_black_and_white_tiles(self):
        app = _make_app([])
        app._load_library()
        checkerboard = next(art for art in app._library if art["name"] == "Checkerboard")
        self.assertEqual(
            checkerboard["characters"],
            [[70 if (row + col) % 2 == 0 else 69 for col in range(22)] for row in range(6)],
        )

    def test_invalid_and_visually_empty_entries_never_push_to_board(self):
        old_checkerboard = [[70 if (r + c) % 2 == 0 else 0 for c in range(22)] for r in range(6)]
        invalid_entries = [
            None, 42, "invalid", {},
            {"characters": None}, {"characters": []},
            {"characters": _grid(69)[:5]},
            {"characters": [[69] * 21 for _ in range(6)]},
            {"characters": [None] * 6},
            {"characters": ["W" * 22 for _ in range(6)]},
            {"characters": _grid("69")},
            {"characters": _grid(True)},
            {"characters": _grid(69.0)},
            {"characters": _grid(-1)},
            {"characters": _grid(71)},
            {"characters": _grid(43)},  # unsupported gap in the character table
            {"characters": [[{}] * 22 for _ in range(6)]},
            {"characters": _grid(0)},
            {"characters": _grid(70)},
            {"characters": old_checkerboard},
        ]
        for entry in invalid_entries:
            for route in ("scheduled", "manual"):
                with self.subTest(entry=entry, route=route):
                    app = _make_app([entry])
                    _generate(app, route)
                    app.push_frame.assert_not_called()
                    app.fire_event.assert_not_called()
                    self.assertTrue(any(c.kwargs.get("level") == "WARNING" for c in app.log.call_args_list))

    def test_missing_or_empty_library_never_pushes_to_board(self):
        for failure in (FileNotFoundError("missing art library"), json.JSONDecodeError("bad JSON", "", 0)):
            app = _make_app([{"characters": _grid(69)}])
            with patch("builtins.open", side_effect=failure):
                app._load_library()
            self.assertEqual(app._library, [])
            for route in ("scheduled", "manual"):
                _generate(app, route)
            app.push_frame.assert_not_called()
            app.fire_event.assert_not_called()
        app = _make_app([])
        for route in ("scheduled", "manual"):
            _generate(app, route)
        app.push_frame.assert_not_called()

    def test_wrong_library_root_is_rejected_before_selection(self):
        for raw in ("{}", "null", '"frames"', "42"):
            with self.subTest(raw=raw):
                app = _make_app([])
                with patch("builtins.open", mock_open(read_data=raw)):
                    app._load_library()
                self.assertEqual(app._library, [])
                _generate(app, "manual")
                app.push_frame.assert_not_called()

    def test_preview_of_invalid_art_cannot_push_to_board(self):
        app = _make_app([{"characters": _grid(70)}])
        app._on_generate_event(
            "vb_auto_generate",
            {"automation_id": app.name, "preview_only": True},
            {},
        )
        app.push_frame.assert_not_called()
        app.fire_event.assert_called_once()
        self.assertEqual(app.fire_event.call_args.kwargs["command"], "push_ai_art_preview_result")


if __name__ == "__main__":
    unittest.main()
