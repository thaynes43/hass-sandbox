"""New Year countdown: counts down to midnight on the board and holds it until the countdown ends.

One evening, not every year: ``starts_at``, ``midnight`` and ``ends_at`` are dates. After ``ends_at`` it does nothing,
whatever restarts happen. What to show when is in ``evening.py``, the pictures in ``scenes.py``, and what moves in
``show.py``.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import datetime
from typing import Any, Optional

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[4]))  # adds appdaemon/

import hassapi as hass

from vestaboard_apps._shared.base import VestaboardAutomation
from vestaboard_apps.automations.new_year_countdown import scenes, show
from vestaboard_apps.automations.new_year_countdown.evening import MIN_GAP_S, ROLL_LEAD_S, Evening, Push, clock

_FORMAT = "%Y-%m-%d %H:%M:%S"
#: A rehearsal counts down so many seconds, and shows midnight for a minute.
REHEARSAL_S = (60, 300)
REHEARSAL_MIDNIGHT_S = 60
#: No rehearsal from so long before midnight: the real one is near.
REHEARSAL_UNTIL_S = 1800


def _at(text: Any) -> datetime:
    return datetime.strptime(str(text), _FORMAT)


class NewYearCountdownApp(hass.Hass, VestaboardAutomation):
    """Pushes the countdown at the steps of ``Evening``. Each frame holds the board until ``ends_at``."""

    automation_type = "new_year_countdown"
    display_name = "New Year Countdown"
    display_description = "Counts down to midnight on New Year's Eve, then wishes a happy new year until half past twelve."
    default_ttl_s = None
    default_max_age_s = None
    default_should_expire = False
    renews_itself = True

    # On by itself: nothing is stored for a new automation, so the controller stores and sends these.
    DEFAULT_UI_CONFIG = {"enabled": True}

    _timer: Any = None
    _last: Optional[Push] = None
    _rehearsal: Optional[Evening] = None
    _evening: Optional[Evening] = None

    @classmethod
    def get_config_schema(cls) -> dict:
        return {
            "enabled": {"type": "bool", "label": "Enabled", "default": True},
            "show": {"type": "bool", "label": "Changing fireworks and transitions", "default": True},
            "roll": {"type": "bool", "label": "Last minute second by second", "default": True},
        }

    def get_preview_frame(self) -> list[list[int]]:
        return show.countdown(4 * 3600) if self.args.get("show", False) else scenes.countdown(4 * 3600)

    def initialize(self) -> None:
        # A second initialize must not leave a second timer or a second set of listeners.
        self._stop()
        for handle in list(self._event_handles):
            try:
                self.cancel_listen_event(handle)
            except Exception:
                pass
        try:
            self._evening = self._plan_evening()
        except (KeyError, ValueError, TypeError) as exc:
            self._evening = None
            self.log(f"New Year countdown not set up: starts_at, midnight and ends_at as {_FORMAT!r} needed ({exc!r})",
                     level="ERROR")
            return
        evening = self._evening
        self.log(
            f"NewYearCountdownApp initialized — starts_at={self.args['starts_at']!r} midnight={self.args['midnight']!r} "
            f"ends_at={self.args['ends_at']!r} lead_s={evening.lead_s:g} steps={len(evening.steps)} "
            f"{'over' if time.time() >= evening.ends_at else 'ahead or running'}",
            level="INFO",
        )
        self.register_with_controller()

    def _moves(self) -> dict[str, Any]:
        """What of it moves: ``show``, ``roll`` and how it rolls, as they are set now."""
        moves: dict[str, Any] = {key: bool(self.args.get(key, False)) for key in ("show", "roll")}
        for key, number, default in (("roll_lead_s", float, ROLL_LEAD_S), ("roll_sweeps", int, 3)):
            try:
                moves[key] = number(self.args.get(key, default))
            except (TypeError, ValueError):
                moves[key] = default  # a bad value is stored: it must not stop the others
        return moves

    def _plan_evening(self) -> Evening:
        midnight = _at(self.args["midnight"])
        return Evening(
            _at(self.args["starts_at"]).timestamp(), midnight.timestamp(), _at(self.args["ends_at"]).timestamp(),
            midnight.year, float(self.args.get("lead_s", 5)), **self._moves(),
        )

    def terminate(self) -> None:
        self._stop()
        self._last = None  # the controller drops its frames now
        self.deregister_from_controller()

    # ------------------------------------------------------------------
    # On and off
    # ------------------------------------------------------------------

    def on_config_updated(self, config: dict[str, Any]) -> None:
        super().on_config_updated(config)
        if self._evening is not None and {"show", "roll", "roll_lead_s", "roll_sweeps"} & set(config):
            try:
                self._evening = self._plan_evening()
            except (ValueError, TypeError) as exc:
                self.log(f"Config not taken, the evening goes on as before: {exc!r}", level="WARNING")
        if "enabled" in config:
            self._switch(bool(config["enabled"]))

    def set_enabled(self, enabled: bool) -> None:
        if isinstance(self.args, dict):
            self.args["enabled"] = enabled
        self._switch(enabled)

    def _switch(self, enabled: bool) -> None:
        if enabled:
            self._look()
            return
        # Off is the way back: no timer is left, and the controller takes the frames off the board.
        if self._timer is not None or self._rehearsal is not None:
            self.log("New Year countdown switched off — timers stopped", level="INFO")
        self._stop()
        self._rehearsal = None
        self._last = None

    # initialize, the config and enabled events and controller ready run on AppDaemon worker threads, like the
    # timer callbacks. Only the generate request comes on the main thread; it hands over to a worker (_on_request).

    def _on_controller_ready(self, event_name: str, data: dict, kwargs: dict) -> None:
        # A controller that started anew has nothing of the countdown: the next look pushes the present.
        self._last = None
        super()._on_controller_ready(event_name, data, kwargs)

    # ------------------------------------------------------------------
    # The steps
    # ------------------------------------------------------------------

    def _stop(self) -> None:
        if self._timer is not None:
            try:
                self.cancel_timer(self._timer)
            except Exception:
                pass
            self._timer = None

    def _look(self, kwargs: Optional[dict] = None) -> None:
        """Push what should hang now, and set the one timer for the next look. Nothing that fails here ends the chain
        of timers."""
        self._stop()
        evening = self._rehearsal or self._evening
        if evening is None or not self.args.get("enabled", False):
            return
        try:
            plan = evening.plan(time.time(), self._last)
        except Exception as exc:
            self.log(f"Countdown plan failed: {exc!r} — looking again in {MIN_GAP_S} s", level="ERROR")
            self._timer = self.run_in(self._look, MIN_GAP_S)
            return
        if plan.wake is not None:
            # The timer first, from the time of now: a push that blocks (fire_event waits for Home Assistant) or
            # fails must not delay or lose the next step.
            self._timer = self.run_in(self._look, max(0.0, plan.wake - time.time()))
            self.log(f"Next look at {clock(plan.wake)}", level="DEBUG")
        if plan.push is not None:
            self._push(evening, plan.push)
        if plan.wake is None and self._rehearsal is not None:
            self.log("Rehearsal over", level="INFO")
            self._rehearsal = None
            self._look()  # back to the real countdown; before it starts the rehearsal's frame leaves by itself
        elif plan.wake is None and kwargs is not None:
            self.log("New Year countdown over — it does nothing more", level="INFO")

    def _push(self, evening: Evening, push: Push) -> None:
        # Counted as pushed even when the push fails: it may have reached the controller, and the next step keeps
        # its distance from it either way.
        self._last = push
        try:
            self.push_frame(
                push.grid, ttl_s=None, max_age_s=None, override_ttl=False, should_expire=False, renews=True,
                holds_until=evening.holds_until, holds_from_all=evening.holds_from_all, retry_until=push.retry_until,
                look=push.look, reel=list(push.reel),
            )
        except Exception as exc:
            self.log(f"Countdown step {push.label} not pushed: {exc!r} — the next step comes as planned",
                     level="WARNING")
            return
        self.log(f"Countdown step {push.label}{' (rehearsal)' if evening is self._rehearsal else ''}", level="INFO")

    # ------------------------------------------------------------------
    # Requests: a preview, or a rehearsal
    # ------------------------------------------------------------------

    async def _handle_generate_request(self, generate_kwargs: dict, preview_only: bool) -> None:
        """Runs on AppDaemon's main thread, where run_in, cancel_timer and fire_event return tasks. The request goes to
        a worker thread, so that ``_look`` only ever runs there."""
        handle = self.run_in(self._on_request, 0, generate_kwargs=dict(generate_kwargs), preview_only=preview_only)
        if hasattr(handle, "__await__"):
            await handle

    def _on_request(self, kwargs: dict) -> None:
        """``rehearsal_s`` runs the last stretch once with midnight that far ahead. Anything else shows what should
        hang now: the countdown while it runs."""
        generate_kwargs, preview_only = kwargs.get("generate_kwargs") or {}, kwargs.get("preview_only", False)
        if preview_only:
            self.fire_event("vestaboard_controller_command", command="push_ai_art_preview_result",
                            payload=json.dumps({"characters": json.dumps(self.get_preview_frame()), "subject": ""}))
            return
        if self._evening is None:
            return
        if "rehearsal_s" in generate_kwargs:
            self._rehearse(generate_kwargs["rehearsal_s"], generate_kwargs)
            return
        now, evening = time.time(), self._evening
        if now >= evening.ends_at:
            self.log("Preview ignored — the New Year countdown is over", level="INFO")
        elif self._rehearsal is not None:
            self.log("Preview ignored — a rehearsal runs", level="INFO")
        elif self.args.get("enabled", False) and now >= evening.starts_at:
            # The board is the countdown's already. Its frame is pushed again if the distance to the others allows.
            if self._last is not None:
                self._last = replace(self._last, grid=[])
            self._look()
        else:
            self.push_frame(self.get_preview_frame(), ttl_s=30, override_ttl=True, should_expire=True, renews=False)
            self.log("Preview of the countdown pushed for 30 s", level="INFO")

    async def generate_frame(self, **kwargs) -> list[list[int]]:
        return self.get_preview_frame()

    def _rehearse(self, seconds: Any, wishes: dict) -> None:
        """``show``, ``roll``, ``roll_lead_s`` and ``roll_sweeps`` in *wishes* are tried in this rehearsal only."""
        evening, now = self._evening, time.time()
        if not self.args.get("enabled", False):
            # Switched off, nothing of it may hold the board.
            self.log("Rehearsal refused — the New Year countdown is switched off", level="WARNING")
            return
        if now >= evening.midnight - REHEARSAL_UNTIL_S:
            self.log(f"Rehearsal refused — from {clock(evening.midnight - REHEARSAL_UNTIL_S)} on the real one is near",
                     level="WARNING")
            return
        if self._rehearsal is not None:
            self.log("Rehearsal ignored — one runs already", level="INFO")
            return
        try:
            count_s = min(REHEARSAL_S[1], max(REHEARSAL_S[0], int(float(seconds))))
        except (TypeError, ValueError):
            count_s = REHEARSAL_S[0]
        moves = self._moves() | {key: str(wishes[key]).lower() in ("true", "1", "on", "yes") for key in ("show", "roll")
                                 if key in wishes}
        for key, number in (("roll_lead_s", float), ("roll_sweeps", int)):
            try:
                moves[key] = number(wishes.get(key, moves[key]))
            except (TypeError, ValueError):
                pass
        midnight = now + count_s
        running = now >= evening.starts_at
        # Its frames hold the board as long as the real countdown would, or before that only until the rehearsal ends.
        self._rehearsal = Evening(now, midnight, midnight + REHEARSAL_MIDNIGHT_S, evening.year, evening.lead_s,
                                  holds_until=evening.holds_until if running else midnight + REHEARSAL_MIDNIGHT_S, **moves)
        self.log(f"Rehearsal: midnight at {clock(midnight)}, {count_s} s from now, then "
                 f"{'the real countdown' if running else 'the board is free'}", level="INFO")
        self._look()
