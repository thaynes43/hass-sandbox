"""AI Message Generator automation app: writes a new message for an idea, a saved one or readings from the home."""

from __future__ import annotations

from typing import Any

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[4]))  # adds appdaemon/

import yaml

import hassapi as hass

from providers.vestaboard.character_encoding import CHAR_TO_CODE, COLOR_CODES, COLS, blank_grid

from vestaboard_apps._shared import ai_words
from vestaboard_apps._shared.ai_maker import AiFailed, AiMaker


class AiMessageGeneratorApp(hass.Hass, AiMaker):
    """Writes board messages, on demand and at random times when it is enabled.

    ``AiMaker`` runs a request. This class says what a message is and picks the topic
    when nobody typed one.
    """

    kind = "message"
    DAILY_LIMIT = 60
    DAILY_LIMIT_BY_ITSELF = 10
    schema = ai_words.SCHEMA
    any_topic = "your choice: a true and surprising fact, a joke, a real quote or something that fits the season"

    automation_type = "ai_message_generator"
    display_name = "AI Message Generator"
    display_description = "Writes a new message about a saved idea or a reading from the home."
    default_ttl_s = None
    default_max_age_s = None
    default_should_expire = True

    DEFAULT_UI_CONFIG = {
        "enabled": False,
        "ttl_minutes": 5,
        "should_expire": True,
        "frequency_min_minutes": 60,
        "frequency_max_minutes": 240,
    }

    @classmethod
    def get_config_schema(cls) -> dict:
        return {
            "enabled": {"type": "bool", "label": "Enabled", "default": False},
            "ttl_minutes": {"type": "int", "label": "TTL (minutes)", "min": 1, "max": 1440, "default": 5},
            "should_expire": {"type": "bool", "label": "Should Expire", "default": True},
            "frequency_min_minutes": {"type": "int", "label": "Min Frequency (minutes)", "min": 1, "max": 1440, "default": 60},
            "frequency_max_minutes": {"type": "int", "label": "Max Frequency (minutes)", "min": 1, "max": 1440, "default": 240},
        }

    def get_preview_frame(self) -> list[list[int]]:
        border = COLOR_CODES["violet"]
        text = "AI MESSAGE"
        padded = text.center(20)
        interior: list[int] = []
        for ch in padded:
            interior.append(CHAR_TO_CODE.get(ch.upper(), 0))

        blank_interior = [0] * 20
        border_row = [border] * COLS

        def _bordered(cells: list[int]) -> list[int]:
            return [border] + cells + [border]

        return [
            border_row,
            _bordered(blank_interior),
            _bordered(interior),
            _bordered(blank_interior),
            _bordered(blank_interior),
            border_row,
        ]

    def initialize(self) -> None:
        self._bundles_path = (self.args or {}).get("prompt_data_bundles_path")
        self._bundles_missing_warned = False
        self.register_with_controller()
        # Do NOT start interval here — wait for config event from controller

    def terminate(self) -> None:
        self._cancel_random_interval()
        self.deregister_from_controller()

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._start_random_interval()
        else:
            self._cancel_random_interval()

    def on_config_updated(self, config: dict[str, Any]) -> None:
        super().on_config_updated(config)
        if "enabled" in config:
            if config["enabled"]:
                self._start_random_interval()
            else:
                self._cancel_random_interval()
        elif "frequency_min_minutes" in config or "frequency_max_minutes" in config:
            if self.args.get("enabled", False):
                self._start_random_interval()

    def _start_random_interval(self) -> None:
        cfg = self.args or {}
        freq_min = cfg.get("frequency_min_minutes", 60)
        freq_max = cfg.get("frequency_max_minutes", 240)
        self._schedule_random_interval(
            self._on_random_fire,
            min_minutes=float(freq_min),
            max_minutes=float(freq_max),
        )

    def _on_random_fire(self, kwargs: dict) -> None:
        self._clear_random_interval_handle()  # handle already fired
        self.create_task(self._generate_and_push(by_itself=True))
        self._start_random_interval()

    def instructions(self) -> str:
        return ai_words.INSTRUCTIONS

    def read_answer(self, answer: dict[str, Any], recent: list[str]) -> tuple[list[dict], list[str]]:
        return ai_words.read_answer(answer, recent)

    def words_of(self, result: dict) -> str:
        return f"{result['text']}\n{result['from']}"

    def topics(self) -> list[tuple[str, list[dict]]]:
        return [(str(bundle["description"]), bundle.get("entities") or []) for bundle in self._load_bundles()]

    async def generate_frame(self, by_itself: bool = False, **kwargs) -> list[list[int]]:
        """A message about one of the topics. Blank, which nobody pushes, when there is none."""
        topic, data = await self.pick_topic()
        try:
            made = await self.make(topic, data=data, by_itself=by_itself)
        except AiFailed as exc:
            self.log(f"No AI message about {topic!r}, so the board stays as it is: {exc}", level="WARNING")
            return blank_grid()
        self.log(f"AI message about {topic!r}: {made['text']!r} border={made['border']}", level="INFO")
        return made["characters"]

    def _load_bundles(self) -> list[dict]:
        """Load prompt data bundles from the external YAML file.

        Re-reads every call (no caching). Returns [] on missing file or parse error.
        """
        if not self._bundles_path:
            return []

        try:
            with open(self._bundles_path, "r") as fh:
                raw = yaml.safe_load(fh)
        except FileNotFoundError:
            if not self._bundles_missing_warned:
                self.log(
                    f"Prompt data bundles file not found: {self._bundles_path}",
                    level="WARNING",
                )
                self._bundles_missing_warned = True
            return []
        except Exception as exc:
            self.log(
                f"Failed to read prompt data bundles file {self._bundles_path}: {exc!r}",
                level="WARNING",
            )
            return []

        if not isinstance(raw, list):
            self.log(
                f"Prompt data bundles file is not a YAML list: {type(raw).__name__}",
                level="WARNING",
            )
            return []

        valid: list[dict] = []
        for i, entry in enumerate(raw):
            if not isinstance(entry, dict) or "description" not in entry:
                self.log(
                    f"Skipping malformed bundle entry at index {i}: "
                    f"must be a dict with a 'description' key",
                    level="WARNING",
                )
                continue
            valid.append(entry)

        self.log(
            f"Loaded {len(valid)} prompt data bundle(s) from {self._bundles_path}",
            level="INFO",
        )
        return valid
