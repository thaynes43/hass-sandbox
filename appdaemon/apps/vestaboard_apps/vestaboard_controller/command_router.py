"""Command router — dispatches vestaboard_controller_command events to handlers."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Callable, Optional

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[3]))  # adds appdaemon/

from providers.vestaboard.character_encoding import text_to_grid
from vestaboard_apps._shared.ai_store import clean_idea
from vestaboard_apps._shared.frame_queue import KEPT_FOR_ALL, BoardFrame, FrameQueue
from vestaboard_apps._shared.live_frame import fill_template
from vestaboard_apps._shared.reel import Shot, clean_look, unpack
from vestaboard_apps._shared.template_resolver import has_template

from vestaboard_apps.vestaboard_controller.ai_desk import KINDS, WAIT_S
from vestaboard_apps.vestaboard_controller.automation_registry import AutomationRegistry

# The automation that makes each kind, by its ID or its type.
_AI_APPS = {
    "message": ("message_generated_by_ai", "ai_message_generator"),
    "picture": ("art_generated_by_ai", "ai_art_generator"),
}
_MAX_REQUEST_ID = 64


class CommandRouter:
    """Routes incoming commands to handler methods.

    Receives a reference to the controller app so that callbacks always
    resolve to the *current* method on the app instance.  This is critical
    for test compatibility — tests replace methods like ``fire_event``,
    ``create_task``, and ``_write_to_board`` after ``initialize()`` runs.
    """

    def __init__(
        self,
        app: Any,
        registry: AutomationRegistry,
    ) -> None:
        self._app = app
        self._registry = registry

    @property
    def _queue(self) -> FrameQueue:
        """Always resolve to the app's current queue (tests may replace it)."""
        return self._app._queue

    # Proxy accessors — always resolve to the current method on the app
    def _log(self, msg: str, level: str = "INFO") -> None:
        self._app.log(msg, level=level)

    def _fire_event(self, *args, **kwargs) -> None:
        self._app.fire_event(*args, **kwargs)

    def _get_state(self, *reading: str) -> Any:
        """The state of an entity, or the attribute named after it."""
        return self._app.get_state(*reading)

    def _create_task(self, coro) -> Any:
        return self._app.create_task(coro)

    def _schedule_write(self, characters, source="unknown") -> None:
        self._app._schedule_board_write(characters, source=source)

    def _write_to_board(self, characters, source="unknown"):
        return self._app._write_to_board(characters, source=source)

    def _publish_status(self) -> None:
        self._app._publish_status()

    def _set_ai_art_preview(self, value) -> None:
        self._app._ai_art_preview = value

    def _set_last_template_refresh(self, value) -> None:
        self._app._last_template_refresh = value

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def handle_command(self, command: str, payload: dict) -> None:
        """Route a parsed command+payload to the appropriate handler."""
        if command == "push_frame":
            self._handle_push_frame(payload)
        elif command == "register_automation":
            self._handle_register_automation_event(payload)
        elif command == "deregister_automation":
            self._handle_deregister_automation_event(payload)
        elif command == "push_automation_frame":
            self._handle_push_automation_frame_event(payload)
        elif command == "push_ai_art_preview_result":
            self._handle_push_ai_art_preview_result(payload)
        elif command == "update_next_fire_time":
            self._handle_update_next_fire_time(payload)
        elif command == "activate_automation":
            automation_id = str(payload.get("automation_id", ""))
            self._handle_activate_automation(automation_id)
        elif command == "deactivate_automation":
            automation_id = str(payload.get("automation_id", ""))
            self._handle_deactivate_automation(automation_id)
        elif command == "clear_board":
            self._handle_clear_board()
        elif command == "set_automation_config":
            automation_id = str(payload.get("automation_id", ""))
            new_config = payload.get("config")
            if not isinstance(new_config, dict):
                new_config = {
                    k: v for k, v in payload.items()
                    if k != "automation_id" and v is not None
                }
            self._handle_set_automation_config(automation_id, new_config)
        elif command == "generate_random_message":
            self._create_task(self._handle_generate_by_type(
                payload, "messages_from_library", "generate_random_message"
            ))
        elif command == "generate_random_art":
            self._create_task(self._handle_generate_by_type(
                payload, "art_from_library", "generate_random_art"
            ))
        elif command == "generate_ai_art":
            self._create_task(self._handle_generate_ai_art(payload))
        elif command == "generate_ai_art_preview":
            self._create_task(self._handle_generate_ai_art_preview(payload))
        elif command == "clear_ai_art_preview":
            self._set_ai_art_preview(None)
            self._publish_status()
            self._log("AI art preview cleared")
        elif command == "generate_ai_message":
            self._create_task(self._handle_generate_by_type(
                payload, "message_generated_by_ai", "generate_ai_message"
            ))
        elif command in ("ai_make", "ai_stop", "ai_keep_idea", "ai_forget_idea", "ai_result", "ai_desk"):
            self._handle_ai(command, payload)
        elif command == "preview_automation":
            self._create_task(self._handle_preview_automation(payload))
        else:
            self._log(f"Unknown command: {command!r}", level="WARNING")

    # ------------------------------------------------------------------
    # Automation registration
    # ------------------------------------------------------------------

    def _handle_register_automation_event(self, payload: dict) -> None:
        """Handle a ``register_automation`` command from an automation app."""
        auto_id = str(payload.get("automation_id", "")).strip()
        if not auto_id:
            self._log("register_automation: missing automation_id in payload", level="WARNING")
            return

        try:
            proxy, reregistered = self._registry.register(payload)
        except ValueError:
            return

        # Fire persisted config back to the automation
        stored = self._registry.get_stored_config(auto_id)
        if stored:
            self._fire_event(
                "vb_auto_config",
                automation_id=auto_id,
                config=stored,
            )
            self._log(f"Config pushed back to automation {auto_id!r}")

        self._publish_status()

    def _handle_deregister_automation_event(self, payload: dict) -> None:
        """Handle a ``deregister_automation`` command from an automation app."""
        auto_id = str(payload.get("automation_id", "")).strip()
        removed = self._registry.deregister(auto_id)
        if removed is not None:
            self._queue.remove_source(auto_id)
            self._log(f"Automation deregistered: {auto_id!r}")
        else:
            self._log(f"deregister_automation: {auto_id!r} was not registered")
        self._publish_status()

    # ------------------------------------------------------------------
    # Automation frame push
    # ------------------------------------------------------------------

    def _handle_push_automation_frame_event(self, payload: dict) -> None:
        """Handle a ``push_automation_frame`` command from an automation app."""
        auto_id = str(payload.get("automation_id", "")).strip()
        source_label = str(payload.get("source_label", auto_id))

        raw_chars = payload.get("characters")
        if raw_chars is None:
            self._log(
                f"push_automation_frame: missing 'characters' from {auto_id!r}",
                level="WARNING",
            )
            return

        # characters arrives as a JSON string to prevent HA zero-stripping
        if isinstance(raw_chars, str):
            try:
                grid = json.loads(raw_chars)
            except Exception as exc:
                self._log(
                    f"push_automation_frame: failed to parse characters JSON: {exc!r}",
                    level="WARNING",
                )
                return
        else:
            grid = raw_chars

        ttl_s = payload.get("ttl_s")
        max_age_s = payload.get("max_age_s")
        override_ttl = bool(payload.get("override_ttl", False))
        should_expire = bool(payload.get("should_expire", False))

        if ttl_s is not None:
            ttl_s = int(ttl_s)
        if max_age_s is not None:
            max_age_s = int(max_age_s)

        # Update next_fire_time on the proxy if provided
        next_fire_time = payload.get("next_fire_time")
        proxy = self._registry.get(auto_id)
        if proxy is not None and next_fire_time is not None:
            proxy._next_fire_time = float(next_fire_time)

        template = payload.get("template") or None
        refresh_interval_minutes = payload.get("refresh_interval_minutes")
        if refresh_interval_minutes is not None:
            refresh_interval_minutes = int(refresh_interval_minutes)

        reel: list[Shot] = []
        if payload.get("reel"):
            try:
                reel = unpack(grid, payload["reel"])
            except (ValueError, TypeError, IndexError) as exc:
                self._log(f"push_automation_frame: the reel from {auto_id!r} is left out: {exc!r}", level="WARNING")

        self.push_automation_frame(
            automation_id=auto_id,
            source_label=source_label,
            grid=grid,
            ttl_s=ttl_s,
            max_age_s=max_age_s,
            override_ttl=override_ttl,
            should_expire=should_expire,
            template=template,
            refresh_interval_minutes=refresh_interval_minutes,
            renews=payload.get("renews") is True,
            only_renews=payload.get("only_renews") is True,
            **{key: float(payload[key]) for key in ("holds_until", "holds_from_all", "retry_until")
               if payload.get(key) is not None},
            look=clean_look(payload.get("look")),
            reel=reel,
        )

    def push_automation_frame(
        self,
        automation_id: str,
        source_label: str,
        grid: list[list[int]],
        ttl_s: Optional[int],
        max_age_s: Optional[int],
        override_ttl: bool = False,
        should_expire: bool = False,
        template: Optional[str] = None,
        refresh_interval_minutes: Optional[int] = None,
        renews: bool = False,
        only_renews: bool = False,
        holds_until: Optional[float] = None,
        holds_from_all: Optional[float] = None,
        retry_until: Optional[float] = None,
        look: Optional[dict[str, Any]] = None,
        reel: Optional[list[Shot]] = None,
    ) -> None:
        """Push a frame generated by an automation to the queue."""
        if holds_until is not None and (self._registry.get_stored_config(automation_id) or {}).get("enabled") is False:
            # Switched off: a push that crossed the switch on the event bus must not put a frame back that holds
            # the board.
            self._log(f"Automation {automation_id!r} is switched off — its frame that holds the board is dropped")
            return
        if self._is_blank_frame(grid):
            self._log(
                f"Automation {automation_id!r} produced blank frame — skipping push"
            )
            return

        # Resolve template placeholders if present
        if template and has_template(template):
            grid, resolved = fill_template(template, self._get_state, grid)
            self._log(f"Automation {automation_id!r} template resolved: {resolved}")

        now = time.time()
        frame = BoardFrame(
            frame_id=uuid.uuid4().hex,
            characters=grid,
            source=automation_id,
            source_label=source_label,
            ttl_s=ttl_s,
            max_age_s=max_age_s,
            override_ttl=override_ttl,
            should_expire=should_expire,
            created_at=now,
            template=template,
            refresh_interval_minutes=refresh_interval_minutes,
            renews=renews,
            only_renews=only_renews,
            holds_until=holds_until,
            holds_from_all=holds_from_all,
            retry_until=retry_until,
            look=look,
            reel=list(reel or ()),
        )

        self._log(
            f"Automation {automation_id!r} pushing frame | "
            f"ttl_s={ttl_s} max_age_s={max_age_s} "
            f"override_ttl={override_ttl} should_expire={should_expire} "
            f"has_template={bool(template and has_template(template))}"
            + (f" holds_for_s={holds_until - now:.0f}" if holds_until is not None else "")
            + (f" reel={len(reel)} pictures" if reel else "")
        )

        action = self._queue.push(frame, now)
        if action.display_frame:
            self._schedule_write(action.display_frame.characters, source=automation_id)
            self._set_last_template_refresh(now if template else None)
        self._publish_status()

    # ------------------------------------------------------------------
    # AI art preview
    # ------------------------------------------------------------------

    def _handle_push_ai_art_preview_result(self, payload: dict) -> None:
        """Handle the result of an AI art preview generate request."""
        raw_chars = payload.get("characters")
        subject = str(payload.get("subject", "abstract art"))

        if raw_chars is None:
            self._log("push_ai_art_preview_result: missing 'characters'", level="WARNING")
            return

        if not isinstance(raw_chars, str):
            raw_chars = json.dumps(raw_chars)

        self._set_ai_art_preview({
            "characters": raw_chars,
            "subject": subject,
            "generated_at": time.time(),
        })
        self._publish_status()
        self._log(f"AI art preview ready for subject={subject!r}")

    # ------------------------------------------------------------------
    # Next fire time
    # ------------------------------------------------------------------

    def _handle_update_next_fire_time(self, payload: dict) -> None:
        """Update a proxy's next_fire_time so the card shows upcoming automations."""
        auto_id = str(payload.get("automation_id", ""))
        next_fire = payload.get("next_fire_time")
        if next_fire is not None:
            self._registry.update_next_fire_time(auto_id, float(next_fire))
            self._publish_status()

    # ------------------------------------------------------------------
    # Push frame (user/card)
    # ------------------------------------------------------------------

    def _handle_push_frame(self, payload: dict) -> None:
        """Push a pre-built frame to the queue."""
        characters = payload.get("characters") or payload.get("frame")
        template = payload.get("template") or None
        refresh_interval_minutes = payload.get("refresh_interval_minutes")
        if refresh_interval_minutes is not None:
            refresh_interval_minutes = int(refresh_interval_minutes)

        # A template-only push (no pre-encoded grid) is valid
        if not characters and template:
            characters = [[0] * 22 for _ in range(6)]

        if not characters:
            self._log("push_frame: missing 'characters'/'frame' in payload", level="WARNING")
            return

        source = str(payload.get("source", "user"))
        source_label = str(payload.get("source_label", "User"))

        ttl_s = payload.get("ttl_s")
        ttl_minutes = payload.get("ttl_minutes")
        if ttl_s is None and ttl_minutes is not None:
            ttl_s = int(ttl_minutes) * 60

        max_age_s = payload.get("max_age_s")

        respect_ttl = payload.get("respect_ttl", False)
        override_ttl = not respect_ttl if "respect_ttl" in payload else bool(payload.get("override_ttl", True))
        should_expire = bool(payload.get("should_expire", False))

        if ttl_s is not None:
            ttl_s = int(ttl_s)
        if max_age_s is not None:
            max_age_s = int(max_age_s)

        # Resolve template placeholders if present
        if template and has_template(template):
            characters, resolved = fill_template(template, self._get_state, characters)
            self._log(f"push_frame: template resolved for source={source!r}: {resolved}")

        now = time.time()
        frame = BoardFrame(
            frame_id=uuid.uuid4().hex,
            characters=characters,
            source=source,
            source_label=source_label,
            ttl_s=ttl_s,
            max_age_s=max_age_s,
            override_ttl=override_ttl,
            should_expire=should_expire,
            created_at=now,
            template=template,
            refresh_interval_minutes=refresh_interval_minutes,
            own_time=payload.get("own_time") is True,
            by_person=True,
        )

        self._log(
            f"push_frame: source={source!r} override_ttl={override_ttl} "
            f"ttl_s={ttl_s} max_age_s={max_age_s} should_expire={should_expire} "
            f"has_template={bool(template and has_template(template))}"
        )

        action = self._queue.push(frame, now)
        if action.display_frame:
            self._create_task(self._write_to_board(action.display_frame.characters, source=source))
            self._set_last_template_refresh(now if template else None)
        self._publish_status()

    # ------------------------------------------------------------------
    # Clear board
    # ------------------------------------------------------------------

    def _handle_clear_board(self) -> None:
        """Clear all frames from the queue and blank the board. Not while a frame holds the board for everybody."""
        self._log("clear_board command received")
        from providers.vestaboard.character_encoding import blank_grid

        now = time.time()
        if self._queue.clear(now=now).reason == KEPT_FOR_ALL:
            holder = self._queue.closed_to_all(now)
            self._log(f"clear_board ignored — {holder.source!r} holds the board for everybody until "
                      f"{time.strftime('%H:%M:%S', time.localtime(holder.holds_until))}")
            return
        blank = blank_grid()
        self._create_task(self._write_to_board(blank, source="clear_board"))
        self._publish_status()

    # ------------------------------------------------------------------
    # Automation config
    # ------------------------------------------------------------------

    def _handle_set_automation_config(self, automation_id: str, new_config: dict) -> None:
        """Update config for a registered automation and persist."""
        proxy = self._registry.set_config(automation_id, new_config)
        if proxy is None:
            self._log(f"set_automation_config: unknown automation {automation_id!r}", level="WARNING")
            return

        self._log(f"Updating config for automation {automation_id!r}: {new_config}")

        self._fire_event(
            "vb_auto_config",
            automation_id=automation_id,
            config=new_config,
        )
        self._log(f"Config event fired to automation {automation_id!r}")
        # Switching off an automation that holds the board gives the board back at once, the same as deactivating it.
        if "enabled" in new_config and not new_config["enabled"] and self._queue.holds(automation_id, time.time()):
            self._take_off_board(automation_id)
        self._publish_status()

    # ------------------------------------------------------------------
    # Activate / deactivate
    # ------------------------------------------------------------------

    def _handle_activate_automation(self, automation_id: str) -> None:
        """Activate a registered automation."""
        proxy = self._registry.activate(automation_id)
        if proxy is None:
            self._log(f"activate_automation: {automation_id!r} not registered", level="WARNING")
            return

        self._fire_event(
            "vb_auto_enabled",
            automation_id=automation_id,
            enabled=True,
        )
        self._log(f"Automation {automation_id!r} activated")
        self._publish_status()

    def _handle_deactivate_automation(self, automation_id: str) -> None:
        """Deactivate a registered automation."""
        proxy = self._registry.deactivate(automation_id)
        if proxy is None:
            self._log(f"deactivate_automation: {automation_id!r} not registered", level="WARNING")
            return

        self._fire_event(
            "vb_auto_enabled",
            automation_id=automation_id,
            enabled=False,
        )

        self._take_off_board(automation_id)

        self._log(f"Automation {automation_id!r} deactivated")
        self._publish_status()

    def _take_off_board(self, automation_id: str) -> None:
        """Purge the frames of an automation, and write what comes next."""
        action = self._queue.remove_source(automation_id)
        if action.dropped_frames:
            self._log(
                f"Deactivation purged {len(action.dropped_frames)} frame(s) "
                f"from {automation_id!r}"
            )
            tick_action = self._queue.tick(time.time())
            if tick_action.display_frame:
                self._create_task(
                    self._write_to_board(
                        tick_action.display_frame.characters,
                        source=tick_action.display_frame.source,
                    )
                )

    # ------------------------------------------------------------------
    # Generate commands
    # ------------------------------------------------------------------

    async def _handle_generate_by_type(
        self, payload: dict, automation_type: str, command_name: str
    ) -> None:
        """Fire a generate event to an automation found by type."""
        auto_id, automation = self._registry.find(automation_type)
        if automation is None:
            self._log(
                f"{command_name}: {automation_type!r} automation not registered",
                level="WARNING",
            )
            return
        override_ttl = bool(payload.get("override_ttl", True))
        self._fire_event(
            "vb_auto_generate",
            automation_id=auto_id,
            generate_kwargs={"override_ttl": override_ttl},
            preview_only=False,
        )
        self._log(f"{command_name}: generate event fired to {auto_id!r}")

    async def _handle_generate_ai_art(self, payload: dict) -> None:
        """Fire a generate event to the AI art automation."""
        auto_id, automation = self._registry.find("art_generated_by_ai", "ai_art_generator")
        if automation is None:
            self._log("generate_ai_art: ai art automation not registered", level="WARNING")
            return
        subject = str(payload.get("subject", "abstract art"))
        override_ttl = bool(payload.get("override_ttl", True))
        self._fire_event(
            "vb_auto_generate",
            automation_id=auto_id,
            generate_kwargs={"subject": subject, "override_ttl": override_ttl},
            preview_only=False,
        )
        self._log(f"generate_ai_art: generate event fired to {auto_id!r} subject={subject!r}")

    async def _handle_generate_ai_art_preview(self, payload: dict) -> None:
        """Fire a preview generate event to the AI art automation."""
        auto_id, automation = self._registry.find("art_generated_by_ai", "ai_art_generator")
        if automation is None:
            self._log("generate_ai_art_preview: ai art automation not registered", level="WARNING")
            self._handle_push_ai_art_preview_result({
                "characters": text_to_grid("AI IS NOT SET UP"), "subject": payload.get("subject", ""),
            })
            return
        subject = str(payload.get("subject", "abstract art"))
        # The card takes any preview it reads as the answer, so the last one has to go first.
        self._set_ai_art_preview(None)
        self._publish_status()
        self._fire_event(
            "vb_auto_generate",
            automation_id=auto_id,
            generate_kwargs={"subject": subject},
            preview_only=True,
        )
        self._log(
            f"generate_ai_art_preview: generate event fired to {auto_id!r} subject={subject!r}"
        )

    def _handle_ai(self, command: str, payload: dict) -> None:
        """The AI desk: requests and ideas on their way to an AI app, and what it answers."""
        desk = self._app._ai_desk
        kind = payload.get("kind")
        if kind not in KINDS:
            self._log(f"{command}: unknown kind {kind!r}", level="WARNING")
            return
        request_id = payload.get("request_id")
        if command == "ai_desk":
            desk.set_desk(kind, payload.get("ideas"), payload.get("left"))
            self._publish_status()
            return
        if command == "ai_result":
            known = desk.answer(kind, str(request_id), payload)
            self._log(f"AI {kind} {payload.get('status')} request={request_id!r}{'' if known else ' (nobody waits for it)'}")
            if known:
                self._publish_status()
            return

        idea = clean_idea(payload.get("idea"))
        if command in ("ai_make", "ai_stop"):
            if not isinstance(request_id, str) or not 0 < len(request_id) <= _MAX_REQUEST_ID:
                self._log(f"{command}: no usable request_id", level="WARNING")
                return
        if command != "ai_stop" and not idea:
            self._log(f"{command}: no usable idea", level="WARNING")
            return

        if command == "ai_make":
            if not desk.ask(kind, request_id, idea):
                self._log(f"ai_make: {idea!r} is under way or known already, so it is not asked twice")
                self._publish_status()
                return
            # An app that went away never answers, and then nothing else would publish the end.
            self._app.run_in(self._app._on_ai_wait_over, WAIT_S + 1)
        if command == "ai_stop":
            request_id = desk.stop(kind, request_id)
            if not request_id:
                self._publish_status()
                return

        auto_id, automation = self._registry.find(*_AI_APPS[kind])
        if automation is None:
            self._log(f"{command}: no app makes a {kind}", level="WARNING")
            if command == "ai_make":
                desk.answer(kind, request_id, {"status": "failed", "reason": "off"})
        else:
            event = {"action": command.split("_")[1], "idea": idea, "request_id": request_id}
            if command == "ai_keep_idea":
                event["by_itself"] = payload.get("by_itself")
            self._fire_event("vb_auto_ai", automation_id=auto_id, **event)
            self._log(f"{command}: sent to {auto_id!r} idea={idea!r} request={request_id!r}")
        self._publish_status()

    async def _handle_preview_automation(self, payload: dict) -> None:
        """Fire a generate event to a specific automation by ID for preview."""
        automation_id = str(payload.get("automation_id", ""))
        auto = self._registry.get(automation_id)
        if auto is None:
            self._log(f"preview_automation: automation {automation_id!r} not registered", level="WARNING")
            return
        self._fire_event(
            "vb_auto_generate",
            automation_id=automation_id,
            generate_kwargs={
                "override_ttl": True,
                "_preview_short_ttl": True,
            },
            preview_only=False,
        )
        self._log(f"preview_automation: generate event fired to {automation_id!r}")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_blank_frame(grid: list[list[int]]) -> bool:
        """Return True if grid is empty or contains only zeros."""
        if not grid:
            return True
        return all(
            all(cell == 0 for cell in row) if row else True
            for row in grid
        )
