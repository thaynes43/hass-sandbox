"""Privileged Photos configuration over the existing scoped HA connection.

HTTP admission belongs to the runtime. This service additionally ties every read
and dispatch to a live Home scope, and every pending command to its caller's
still-valid epoch. Relay receipt never proves a configuration was persisted.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from panel_gateway.photo_config import photo_config, validate_config
from panel_gateway.photo_reference import photo_reference
from panel_gateway.upstream import UpstreamError

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

FETCHER = "sensor.immich_fetcher_status"
VIEWER = "sensor.wall_display_photo_frame_status"
PUBLISHERS = frozenset({FETCHER, VIEWER})
_REVISION = re.compile(r"[0-9a-f]{64}")
_SHAPES = {
    "save": {"op", "revision", "config"},
    "fetch": {"op", "revision", "index"},
    "refresh": {"op"},
    "pause": {"op", "paused"},
    "interval": {"op", "seconds"},
    "resume": {"op", "seconds"},
    "next": {"op"},
    "previous": {"op"},
}


def _revision(config: object) -> str:
    try:
        wire = json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("unavailable") from None
    return hashlib.sha256(wire.encode()).hexdigest()


def _number(raw: object, minimum: int, maximum: int) -> int | float:
    if type(raw) not in (int, float) or not isinstance(raw, (int, float)):
        raise ValueError("unavailable")
    if not minimum <= raw <= maximum or not math.isfinite(raw):
        raise ValueError("unavailable")
    return raw


class PhotoSettings:
    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self._busy = False
        self._last_dispatch = -math.inf

    def _fresh(self, generation: int | None = None) -> None:
        upstream = self.gateway.upstream
        if (
            not self.gateway.view_active("home") or not upstream.scope_ready(PUBLISHERS)
            or (generation is not None and generation != upstream.generation)
            or upstream.states.get(FETCHER) not in {"idle", "fetching", "error"}
            or upstream.states.get(VIEWER) not in {"paused", "playing"}
        ):
            raise ValueError("unavailable")

    def _guard(self, valid: Callable[[], bool], generation: int) -> None:
        try:
            admitted = valid() is True
        except Exception:  # noqa: BLE001 - an invalidated caller must fail closed
            admitted = False
        if not admitted:
            raise ValueError("rejected")
        self._fresh(generation)

    def read(self) -> dict[str, Any]:
        """Return only parsed configuration and a bounded viewer summary."""
        self._fresh()
        upstream = self.gateway.upstream
        try:
            model = photo_config(upstream.attributes.get(FETCHER, {}))
        except ValueError:
            raise ValueError("unavailable") from None
        viewer = upstream.attributes.get(VIEWER, {})
        raw_paused = viewer.get("paused")
        if type(raw_paused) is bool:
            paused = raw_paused
        elif type(raw_paused) is str and raw_paused in {"true", "false"}:
            paused = raw_paused == "true"
        else:
            raise ValueError("unavailable")
        if paused != (upstream.states[VIEWER] == "paused"):
            raise ValueError("unavailable")
        return {
            **model,
            "revision": _revision(model["config"]),
            "viewer": {
                "paused": paused,
                "interval": _number(viewer.get("interval_seconds"), 1, 86400),
                "resume": _number(viewer.get("pause_auto_resume_s"), 0, 86400),
            },
            "status": upstream.states[FETCHER],
        }

    async def command(self, body: object, valid: Callable[[], bool]) -> dict[str, Any]:
        """Validate an exact operation and await its observable outcome when possible."""
        if type(body) is not dict:
            raise ValueError("invalid")
        op = body.get("op")
        if type(op) is not str or op not in _SHAPES or set(body) != _SHAPES[op]:
            raise ValueError("invalid")
        if self._busy:
            raise ValueError("busy")
        self._busy = True
        try:
            return await self._command(op, body, valid)
        finally:
            self._busy = False

    async def _command(self, op: str, body: dict[str, Any], valid: Callable[[], bool]) -> dict[str, Any]:
        upstream = self.gateway.upstream
        generation = upstream.generation
        self._guard(valid, generation)
        current = self.read()
        if op in {"save", "fetch"}:
            revision = body["revision"]
            if type(revision) is not str or _REVISION.fullmatch(revision) is None:
                raise ValueError("invalid")
            if revision != current["revision"]:
                raise ValueError("conflict")

        command = op
        payload: dict[str, Any] = {}
        confirmation: Callable[[], bool] | None = None
        timeout = 5.0
        if op == "save":
            try:
                clean = validate_config(body["config"], current)
            except ValueError:
                raise ValueError("invalid") from None
            request_id = secrets.token_hex(16)
            expected_revision = _revision(clean)
            payload = {**clean, "request_id": request_id}
            command, timeout = "update_config", 30.0

            def saved() -> bool:
                attrs = upstream.attributes.get(FETCHER, {})
                if attrs.get("config_save_request_id") != request_id:
                    return False
                status = attrs.get("config_save_status")
                if status == "error":
                    raise ValueError("rejected")
                if status != "saved":
                    return False
                try:
                    reported = photo_config(attrs)
                except ValueError:
                    raise ValueError("unavailable") from None
                if _revision(reported["config"]) != expected_revision:
                    raise ValueError("conflict")
                return True

            confirmation = saved
        elif op == "fetch":
            index = body["index"]
            filters = current["config"]["filters"]
            if type(index) is not int or not 0 <= index < len(filters):
                raise ValueError("invalid")
            command = "sync_filter"
            payload = {"filter_index": index, "filter_name": filters[index]["name"]}
        elif op == "refresh":
            command = "refresh_now"
        elif op == "pause":
            desired = body["paused"]
            if type(desired) is not bool:
                raise ValueError("invalid")
            if current["viewer"]["paused"] == desired:
                return current
            command = "toggle_pause"
            confirmation = lambda: upstream.states.get(VIEWER) == ("paused" if desired else "playing")
        elif op in {"interval", "resume"}:
            seconds = body["seconds"]
            minimum, maximum = (1, 120) if op == "interval" else (0, 86400)
            if type(seconds) is not int or not minimum <= seconds <= maximum:
                raise ValueError("invalid")
            if current["viewer"][op] == seconds:
                return current
            command = "set_interval" if op == "interval" else "set_pause_auto_resume"
            attribute = "interval_seconds" if op == "interval" else "pause_auto_resume_s"
            payload = {"seconds": seconds}
            confirmation = lambda: self._viewer_number(attribute, seconds)
        elif op in {"next", "previous"}:
            before = photo_reference(upstream.attributes.get(VIEWER, {}).get("image_url"))
            if before is None:
                raise ValueError("unavailable")

            def moved() -> bool:
                after = photo_reference(upstream.attributes.get(VIEWER, {}).get("image_url"))
                return after is not None and after != before

            confirmation = moved

        # No awaits separate validation, conflict checking and dispatch admission.
        self._guard(valid, generation)
        if self.gateway.clock.now() - self._last_dispatch < 0.5:
            raise ValueError("busy")
        self._last_dispatch = self.gateway.clock.now()
        try:
            await upstream.photo_relay(command, payload, generation)
        except (UpstreamError, TimeoutError):
            raise ValueError("unavailable") from None
        self._guard(valid, generation)
        if confirmation is not None:
            await self._confirm(confirmation, valid, generation, timeout)
        self._guard(valid, generation)
        return self.read()

    def _viewer_number(self, attribute: str, expected: int) -> bool:
        value = self.gateway.upstream.attributes.get(VIEWER, {}).get(attribute)
        return type(value) in (int, float) and value == expected

    async def _confirm(
        self, check: Callable[[], bool], valid: Callable[[], bool], generation: int, timeout: float,
    ) -> None:
        deadline = self.gateway.clock.now() + timeout
        while True:
            self._guard(valid, generation)
            if check():
                return
            remaining = deadline - self.gateway.clock.now()
            if remaining <= 0:
                raise ValueError("unconfirmed")
            await self.gateway.clock.sleep(min(0.1, remaining))
