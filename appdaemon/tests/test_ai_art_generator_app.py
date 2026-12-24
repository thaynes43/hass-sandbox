"""Tests for AiArtGeneratorApp art_prompt_bundles feature."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

from conftest import closing_create_task

# Mock hassapi before any app imports
mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_app(args: dict | None = None):
    """Create an AiArtGeneratorApp instance with AppDaemon methods mocked."""
    from vestaboard_apps.automations.ai_art_generator.ai_art_generator_app import (
        AiArtGeneratorApp,
    )

    app = AiArtGeneratorApp.__new__(AiArtGeneratorApp)
    app.name = "test_ai_art_generator"
    app.args = args or {}
    app.log = MagicMock()
    app.fire_event = MagicMock()
    app.listen_event = MagicMock(return_value="handle")
    app.cancel_listen_event = MagicMock()
    app.run_in = MagicMock(return_value="timer-handle")
    app.get_state = MagicMock(return_value=None)
    app.create_task = closing_create_task()
    # Initialize the same way initialize() does
    app._art_bundles_path = app.args.get("art_prompt_bundles_path")
    app._art_bundles_missing_warned = False
    # Stub the random-interval helpers used by the mixin
    app._schedule_random_interval = MagicMock()
    app._cancel_random_interval = MagicMock()
    app._clear_random_interval_handle = MagicMock()
    return app


_SAMPLE_ART_BUNDLES_YAML = """\
- subject: "a sunset over the ocean"
- subject: "a cat sleeping on a keyboard"
- subject: "weather-inspired pixel art"
  entities:
    - entity_id: "weather.forecast_home"
      description: "current weather condition and temperature"
"""

_MALFORMED_ART_BUNDLES_YAML = """\
- subject: "valid subject"
- missing_subject_key: true
- 42
- subject: "another valid subject"
"""


# ---------------------------------------------------------------------------
# _load_art_bundles
# ---------------------------------------------------------------------------


class TestLoadArtBundles:
    def test_returns_empty_when_no_path_configured(self):
        app = _make_app({})
        assert app._load_art_bundles() == []

    def test_loads_valid_yaml_file(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/art-bundles.yaml"})
        with patch("builtins.open", mock_open(read_data=_SAMPLE_ART_BUNDLES_YAML)):
            bundles = app._load_art_bundles()
        assert len(bundles) == 3
        assert bundles[0]["subject"] == "a sunset over the ocean"
        assert bundles[2]["subject"] == "weather-inspired pixel art"
        assert len(bundles[2]["entities"]) == 1

    def test_returns_empty_on_missing_file(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/missing.yaml"})
        with patch("builtins.open", side_effect=FileNotFoundError):
            bundles = app._load_art_bundles()
        assert bundles == []
        assert any("not found" in str(c) for c in app.log.call_args_list)

    def test_missing_file_warns_only_once(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/missing.yaml"})
        with patch("builtins.open", side_effect=FileNotFoundError):
            app._load_art_bundles()
            app._load_art_bundles()
        warning_calls = [c for c in app.log.call_args_list if "not found" in str(c)]
        assert len(warning_calls) == 1

    def test_returns_empty_when_yaml_is_not_a_list(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/dict.yaml"})
        with patch("builtins.open", mock_open(read_data="key: value\n")):
            bundles = app._load_art_bundles()
        assert bundles == []
        assert any("not a YAML list" in str(c) for c in app.log.call_args_list)

    def test_skips_malformed_entries_keeps_valid(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/mixed.yaml"})
        with patch("builtins.open", mock_open(read_data=_MALFORMED_ART_BUNDLES_YAML)):
            bundles = app._load_art_bundles()
        assert len(bundles) == 2
        assert bundles[0]["subject"] == "valid subject"
        assert bundles[1]["subject"] == "another valid subject"

    def test_logs_bundle_count_at_info(self):
        app = _make_app({"art_prompt_bundles_path": "/fake/art-bundles.yaml"})
        with patch("builtins.open", mock_open(read_data=_SAMPLE_ART_BUNDLES_YAML)):
            app._load_art_bundles()
        info_calls = [c for c in app.log.call_args_list if "INFO" in str(c)]
        assert any("3" in str(c) and "bundle" in str(c).lower() for c in info_calls)
