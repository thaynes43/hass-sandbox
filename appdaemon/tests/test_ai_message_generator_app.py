"""AiMessageGeneratorApp: the file with topics. What it makes is in test_vestaboard_ai_studio.py."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

# Mock hassapi before any app imports
mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_app(args: dict | None = None):
    """Create an AiMessageGeneratorApp instance with AppDaemon methods mocked."""
    from vestaboard_apps.automations.ai_message_generator.ai_message_generator_app import (
        AiMessageGeneratorApp,
    )

    app = AiMessageGeneratorApp.__new__(AiMessageGeneratorApp)
    app.name = "test_ai_message_generator"
    app.args = args or {}
    app.log = MagicMock()
    app.fire_event = MagicMock()
    app.listen_event = MagicMock(return_value="handle")
    app.cancel_listen_event = MagicMock()
    app.run_in = MagicMock(return_value="timer-handle")
    app.get_state = MagicMock(return_value=None)
    app.create_task = MagicMock()
    # Initialize the same way initialize() does
    app._bundles_path = app.args.get("prompt_data_bundles_path")
    app._bundles_missing_warned = False
    # Stub the random-interval helpers used by the mixin
    app._schedule_random_interval = MagicMock()
    app._cancel_random_interval = MagicMock()
    app._clear_random_interval_handle = MagicMock()
    return app


_SAMPLE_BUNDLES_YAML = """\
- description: "Report on home UPS power status"
  entities:
    - entity_id: "sensor.ups_load"
      description: "UPS load percentage"
- description: "Report on water leak sensors"
  entities:
    - entity_id: "binary_sensor.water_leak"
      description: "Water leak detection status"
"""

_MALFORMED_BUNDLES_YAML = """\
- description: "Valid bundle"
  entities: []
- not_a_bundle: true
- 42
- description: "Another valid bundle"
  entities: []
"""


# ---------------------------------------------------------------------------
# _load_bundles
# ---------------------------------------------------------------------------


class TestLoadBundles:
    def test_returns_empty_when_no_path_configured(self):
        app = _make_app({})
        assert app._load_bundles() == []

    def test_loads_valid_yaml_file(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/bundles.yaml"})
        with patch("builtins.open", mock_open(read_data=_SAMPLE_BUNDLES_YAML)):
            bundles = app._load_bundles()
        assert len(bundles) == 2
        assert bundles[0]["description"] == "Report on home UPS power status"
        assert bundles[1]["description"] == "Report on water leak sensors"

    def test_returns_empty_on_missing_file(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/missing.yaml"})
        with patch("builtins.open", side_effect=FileNotFoundError):
            bundles = app._load_bundles()
        assert bundles == []
        # Warning logged once
        assert any("not found" in str(c) for c in app.log.call_args_list)

    def test_missing_file_warns_only_once(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/missing.yaml"})
        with patch("builtins.open", side_effect=FileNotFoundError):
            app._load_bundles()
            app._load_bundles()
        warning_calls = [c for c in app.log.call_args_list if "not found" in str(c)]
        assert len(warning_calls) == 1

    def test_returns_empty_on_invalid_yaml(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/bad.yaml"})
        with patch("builtins.open", mock_open(read_data=": invalid: yaml: [")):
            bundles = app._load_bundles()
        assert bundles == []

    def test_returns_empty_when_yaml_is_not_a_list(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/dict.yaml"})
        with patch("builtins.open", mock_open(read_data="key: value\n")):
            bundles = app._load_bundles()
        assert bundles == []
        assert any("not a YAML list" in str(c) for c in app.log.call_args_list)

    def test_skips_malformed_entries_keeps_valid(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/mixed.yaml"})
        with patch("builtins.open", mock_open(read_data=_MALFORMED_BUNDLES_YAML)):
            bundles = app._load_bundles()
        assert len(bundles) == 2
        assert bundles[0]["description"] == "Valid bundle"
        assert bundles[1]["description"] == "Another valid bundle"
        # Warnings logged for malformed entries
        warning_calls = [c for c in app.log.call_args_list if "malformed" in str(c).lower()]
        assert len(warning_calls) == 2

    def test_logs_bundle_count_at_info(self):
        app = _make_app({"prompt_data_bundles_path": "/fake/bundles.yaml"})
        with patch("builtins.open", mock_open(read_data=_SAMPLE_BUNDLES_YAML)):
            app._load_bundles()
        info_calls = [c for c in app.log.call_args_list if "INFO" in str(c)]
        assert any("2" in str(c) and "bundle" in str(c).lower() for c in info_calls)
