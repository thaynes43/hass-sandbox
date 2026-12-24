"""AI Art Generator automation app: draws a picture for a wish, a saved one or a topic from a list."""

from __future__ import annotations

import tempfile
from dataclasses import replace
from typing import Any, Optional

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[4]))  # adds appdaemon/

import yaml

import hassapi as hass

from providers.ai_providers.multimodal_text_provider import ExternalDataGenError
from providers.ai_providers.prices import price
from providers.vestaboard.character_encoding import text_to_grid
from providers.vestaboard.render import render_png

from vestaboard_apps._shared import ai_pictures
from vestaboard_apps._shared.ai_maker import AiFailed, AiMaker
from vestaboard_apps._shared.ai_spending import Bill
from vestaboard_apps._shared.drawings import drawing_for, load_drawings

# What a caller sends that names no subject.
_NO_SUBJECT = "abstract art"

# What a preview says when there is no picture, by the reason of ``AiFailed``.
_NO_PICTURE = {
    "limit": "NO MORE AI TODAY\nIT IS BACK TOMORROW",
    "unsuitable": "AI DOES NOT DRAW THAT\nTRY ANOTHER IDEA",
    "unfit": "NO GOOD PICTURE CAME\nTRY AGAIN",
    "down": "AI DID NOT ANSWER\nTRY AGAIN",
    "off": "AI IS NOT SET UP",
    "busy": "TWO PICTURES ARE\nBEING DRAWN\nTRY AGAIN SOON",
}


class AiArtGeneratorApp(hass.Hass, AiMaker):
    """Draws pictures for the board, on demand and at random times when it is enabled.

    ``AiMaker`` runs a request. This class says what a picture is, looks at the ones the
    AI proposes, and picks the topic when nobody named one.
    """

    kind = "picture"
    DAILY_LIMIT = 30
    DAILY_LIMIT_BY_ITSELF = 20
    schema = ai_pictures.SCHEMA
    any_topic = "your choice: one cheerful thing that fits the season"

    # Three designs with some thought.
    _LEAST_TOKENS = 2500
    # The most that one look at the pictures takes: the image with the question, and the answer.
    _JUDGE_QUESTION_TOKENS = 3000
    _JUDGE_TOKENS = 1000

    automation_type = "ai_art_generator"
    display_name = "AI Art Generator"
    display_description = "Uses AI to create unique pixel art for your board."
    default_ttl_s = None
    default_max_age_s = None
    default_should_expire = True

    DEFAULT_UI_CONFIG = {
        "enabled": False,
        "ttl_minutes": 10,
        "should_expire": True,
        "frequency_min_minutes": 120,
        "frequency_max_minutes": 480,
    }

    @classmethod
    def get_config_schema(cls) -> dict:
        return {
            "enabled": {"type": "bool", "label": "Enabled", "default": False},
            "ttl_minutes": {"type": "int", "label": "TTL (minutes)", "min": 1, "max": 1440, "default": 10},
            "should_expire": {"type": "bool", "label": "Should Expire", "default": True},
            "frequency_min_minutes": {"type": "int", "label": "Min Frequency (minutes)", "min": 1, "max": 1440, "default": 120},
            "frequency_max_minutes": {"type": "int", "label": "Max Frequency (minutes)", "min": 1, "max": 1440, "default": 480},
        }

    def get_preview_frame(self) -> list[list[int]]:
        from providers.vestaboard.character_encoding import COLOR_CODES
        B = 67; V = 68; W = 69

        grid: list[list[int]] = []
        for r in range(6):
            row: list[int] = []
            for c in range(22):
                if c == 11:
                    row.append(W)
                elif r == 0 or r == 5:
                    row.append(B if (c // 2) % 2 == 0 else V)
                else:
                    if (r + c) % 4 == 0:
                        row.append(W)
                    elif (r + c) % 2 == 0:
                        row.append(V)
                    else:
                        row.append(B)
            grid.append(row)
        return grid

    def initialize(self) -> None:
        self._art_bundles_path = (self.args or {}).get("art_prompt_bundles_path")
        self._art_bundles_missing_warned = False
        self._drawings = load_drawings()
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
        freq_min = cfg.get("frequency_min_minutes", 120)
        freq_max = cfg.get("frequency_max_minutes", 480)
        self._schedule_random_interval(
            self._on_random_fire,
            min_minutes=float(freq_min),
            max_minutes=float(freq_max),
        )

    def _load_art_bundles(self) -> list[dict]:
        """Load art prompt bundles from the external YAML file.

        Re-reads every call (no caching). Returns [] on missing file or parse error.
        """
        if not self._art_bundles_path:
            return []

        try:
            with open(self._art_bundles_path, "r") as fh:
                raw = yaml.safe_load(fh)
        except FileNotFoundError:
            if not self._art_bundles_missing_warned:
                self.log(
                    f"Art prompt bundles file not found: {self._art_bundles_path}",
                    level="WARNING",
                )
                self._art_bundles_missing_warned = True
            return []
        except Exception as exc:
            self.log(
                f"Failed to read art prompt bundles file {self._art_bundles_path}: {exc!r}",
                level="WARNING",
            )
            return []

        if not isinstance(raw, list):
            self.log(
                f"Art prompt bundles file is not a YAML list: {type(raw).__name__}",
                level="WARNING",
            )
            return []

        valid: list[dict] = []
        for i, entry in enumerate(raw):
            if not isinstance(entry, dict) or "subject" not in entry:
                self.log(
                    f"Skipping malformed art bundle entry at index {i}: "
                    f"must be a dict with a 'subject' key",
                    level="WARNING",
                )
                continue
            valid.append(entry)

        self.log(
            f"Loaded {len(valid)} art prompt bundle(s) from {self._art_bundles_path}",
            level="INFO",
        )
        return valid

    def _on_random_fire(self, kwargs: dict) -> None:
        self._clear_random_interval_handle()  # handle already fired
        self.make_by_itself()
        self._start_random_interval()

    def instructions(self) -> str:
        return ai_pictures.instructions(self._drawings)

    def read_answer(self, answer: dict[str, Any], recent: list[str]) -> tuple[list[dict], list[str]]:
        return ai_pictures.read_answer(answer)

    def words_of(self, result: dict) -> str:
        return result["title"]

    def ready_made(self, topic: str) -> Optional[dict]:
        drawing = drawing_for(topic, self._drawings)
        return drawing and {"characters": drawing["characters"], "title": f"{drawing['name']} from the library"}

    def dollars_after(self) -> float:
        try:
            into, out = price(str(self._judge_config(self._settings).model))
        except ValueError:  # nobody is set up to look, so the first picture is used
            return 0.0
        return self._JUDGE_QUESTION_TOKENS * into + self._JUDGE_TOKENS * out

    @staticmethod
    def _judge_config(settings: dict[str, Any]) -> Any:
        from providers.ai_providers.registry import multimodal_text_config_from_appdaemon_args

        return multimodal_text_config_from_appdaemon_args(settings)

    async def best_first(self, topic: str, results: list[dict], left_s: float, bill: Bill) -> list[dict]:
        """The pictures as an AI ranks them that sees them the way the family will."""
        if len(results) < 2 or left_s < 3:
            return results
        try:
            verdict = await self.run_in_executor(
                self._or_the_old_way,
                lambda settings, seconds, strict: self._judge(settings, topic, results, seconds, bill),
                left_s, bill,
            )
        except (ExternalDataGenError, ValueError) as exc:
            self.log(f"Nobody judged the pictures for {topic!r}, so the first one is used: {exc}", level="WARNING")
            return results
        ranked = ai_pictures.best_first(results, verdict)
        self.log(f"Pictures for {topic!r}, best first: {[picture['title'] for picture in ranked]}", level="INFO")
        return ranked

    def _judge(
        self, settings: dict[str, Any], topic: str, pictures: list[dict], left_s: float, bill: Bill
    ) -> dict[str, Any]:
        from providers.ai_providers.registry import build_multimodal_text_provider

        cfg = self._judge_config(settings)
        if bill.room(str(cfg.model), self._JUDGE_QUESTION_TOKENS) < self._JUDGE_TOKENS:
            raise ValueError(f"{cfg.model} can cost more than what is left of ${bill.most:.2f}")
        provider = build_multimodal_text_provider(
            replace(cfg, timeout_s=min(cfg.timeout_s or 60.0, left_s), max_output_tokens=self._JUDGE_TOKENS)
        )
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            image.write(render_png(*(picture["characters"] for picture in pictures)))
            image.flush()
            return self._billed(
                bill, str(cfg.model), self._JUDGE_QUESTION_TOKENS, self._JUDGE_TOKENS,
                lambda: provider.generate_from_image(
                    input_image_path=image.name,
                    instructions=ai_pictures.judge_question(topic, len(pictures)),
                    expected_keys=["order", "clear"],
                ),
            )

    def failure_frame(self, exc: Exception) -> list[list[int]]:
        """The Lovelace card can only show a frame, so the reason has to be one."""
        reason = exc.reason if isinstance(exc, AiFailed) else ""
        return text_to_grid(_NO_PICTURE.get(reason, "THAT DID NOT WORK\nTRY AGAIN"))

    def topics(self) -> list[tuple[str, list[dict]]]:
        return [(str(bundle["subject"]), bundle.get("entities") or []) for bundle in self._load_art_bundles()]

    async def generate_frame(self, subject: str = _NO_SUBJECT, by_itself: bool = False, **kwargs) -> list[list[int]]:
        """A picture of *subject*, or of one of the topics. ``AiFailed`` when there is none."""
        data = ""
        if not subject.strip() or subject == _NO_SUBJECT:
            subject, data = await self.pick_topic()
        made = await self.make(subject, data=data, by_itself=by_itself)
        self.log(f"AI picture of {subject!r}: {made['title']!r}", level="INFO")
        return made["characters"]
