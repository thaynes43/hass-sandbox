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
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from panel_gateway.connected import fetch_time, photo_filter
from panel_gateway.photo_config import photo_config, validate_config
from panel_gateway.photo_form import PHOTO_FORM
from panel_gateway.photo_reference import (
    PHOTO_OPTIONS_KEY,
    PHOTO_PICKER,
    PHOTO_REACH,
    nearby_photo,
    photo_album,
    photo_reference,
)
from panel_gateway.upstream import UpstreamError

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

FETCHER = "sensor.immich_fetcher_status"
VIEWER = "sensor.wall_display_photo_frame_status"
PUBLISHERS = frozenset({FETCHER, VIEWER})
_REVISION = re.compile(r"[0-9a-f]{64}")
_SHAPES = {
    "save": {"op", "revision", "config"},
    "check": {"op", "revision", "config"},
    "fetch": {"op", "revision", "index"},
    "refresh": {"op"},
    "pause": {"op", "paused"},
    "interval": {"op", "seconds"},
    "resume": {"op", "seconds"},
    "next": {"op"},
    "previous": {"op"},
    "show": {"op", "photo"},
    "jump": {"op", "photo", "place"},
}
# Playback only. These need the photo frame, not a readable fetcher configuration, and
# answer with an empty object: the published state already carries the outcome.
_PLAYBACK = frozenset({"pause", "next", "previous", "show", "jump"})


def _revision(config: object) -> str:
    try:
        wire = json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("unavailable") from None
    return hashlib.sha256(wire.encode()).hexdigest()


def _fetched(attrs: Mapping[str, object]) -> dict[str, str | None]:
    """When the last fetch was, as Home names it, and what it used, in the original card's order."""
    name, count = photo_filter(attrs.get("last_fetch_filter")), attrs.get("last_fetch_count")
    photos = f"{count} photo{'' if count == 1 else 's'}" if type(count) is int and count >= 0 else ""
    return {"at": fetch_time(attrs.get("last_fetch")), "text": " · ".join(filter(None, (name and f"“{name}”", photos)))}


def _folder(path: str) -> str:
    return path.rsplit("/", 1)[0]


def _number(raw: object, minimum: int, maximum: int) -> int | float:
    if type(raw) not in (int, float) or not isinstance(raw, (int, float)):
        raise ValueError("unavailable")
    if not minimum <= raw <= maximum or not math.isfinite(raw):
        raise ValueError("unavailable")
    return raw


# What belongs to one source of photos. A form keeps it while somebody tries another source.
_FOREIGN = {
    "all_photos": {"search_query", "search_pool_size", "album_name", "randomize"},
    "search": {"album_name"},
    "album": {"search_query", "search_pool_size"},
}


def _of_source(config: object) -> object:
    """A form's settings without what was typed for a source that a filter does not have.

    Only these known fields go. Everything else stays as it came, for ``validate_config`` to accept or refuse.
    """
    if type(config) is not dict or type(config.get("filters")) is not list:
        return config

    def own(item: object) -> object:
        if type(item) is not dict or type(item.get("selection")) is not str:
            return item
        foreign = _FOREIGN.get(item["selection"], set())
        return {key: value for key, value in item.items() if key not in foreign}

    return {**config, "filters": [own(item) for item in config["filters"]]}


class PhotoSettings:
    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self._busy = False
        self._last_dispatch = -math.inf

    def _fresh(self, generation: int | None = None, playback: bool = False) -> None:
        upstream = self.gateway.upstream
        if (
            not self.gateway.view_active("home") or not upstream.scope_ready(PUBLISHERS)
            or (generation is not None and generation != upstream.generation)
            or not (playback or upstream.states.get(FETCHER) in {"idle", "fetching", "error"})
            or upstream.states.get(VIEWER) not in {"paused", "playing"}
        ):
            raise ValueError("unavailable")

    def _guard(self, valid: Callable[[], bool], generation: int, playback: bool = False) -> None:
        try:
            admitted = valid() is True
        except Exception:  # noqa: BLE001 - an invalidated caller must fail closed
            admitted = False
        if not admitted:
            raise ValueError("rejected")
        self._fresh(generation, playback)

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
            "form": PHOTO_FORM,
            "revision": _revision(model["config"]),
            "viewer": {
                "paused": paused,
                "interval": _number(viewer.get("interval_seconds"), 1, 86400),
                "resume": _number(viewer.get("pause_auto_resume_s"), 0, 86400),
            },
            "status": upstream.states[FETCHER],
            "fetched": _fetched(upstream.attributes[FETCHER]),
        }

    async def command(self, body: object, valid: Callable[[], bool]) -> dict[str, Any]:
        """Validate an exact operation and await its observable outcome when possible."""
        if type(body) is not dict:
            raise ValueError("invalid")
        op = body.get("op")
        if type(op) is not str or op not in _SHAPES or set(body) != _SHAPES[op]:
            raise ValueError("invalid")
        if op == "check":
            return self._kept(body)
        if self._busy:
            raise ValueError("busy")
        self._busy = True
        try:
            return await (self._play if op in _PLAYBACK else self._command)(op, body, valid)
        finally:
            self._busy = False

    def _kept(self, body: dict[str, Any]) -> dict[str, Any]:
        """What became of a draft that a form still holds when its session is over. Writes nothing.

        The answer is a reading. ``draft`` is "made" if these settings are the saved ones, and "taken" if
        somebody else saved others.
        """
        reading = self.read()
        if body["revision"] == reading["revision"]:
            return reading
        try:
            made = _revision(validate_config(_of_source(body["config"]), reading)) == reading["revision"]
        except ValueError:
            made = False
        return {**reading, "draft": "made" if made else "taken"}

    def _displayed(self) -> str | None:
        return photo_reference(self.gateway.upstream.attributes.get(VIEWER, {}).get("image_url"))

    async def _play(self, op: str, body: dict[str, Any], valid: Callable[[], bool]) -> dict[str, Any]:
        """Pause or resume the frame, or show another photo and leave the frame paused on it.

        ``show`` names one of the photos the display already has beside the current one, so a
        repeated or late request can never skip a photo. ``jump`` names a place in the whole album,
        and one of those near photos, so a place never means a photo of an album that came since.
        """
        upstream = self.gateway.upstream
        generation = upstream.generation
        self._guard(valid, generation, True)
        paused = upstream.states[VIEWER] == "paused"
        before = target = self._displayed()
        payload: dict[str, Any] = {}
        if op == "pause":
            if type(body["paused"]) is not bool:
                raise ValueError("invalid")
            hold = body["paused"]
        else:
            hold = True
            if before is None:
                raise ValueError("unavailable")
        if op in {"show", "jump"}:
            album, photo = photo_album(upstream.attributes), body["photo"]
            if type(photo) is not str:
                raise ValueError("invalid")
            target = nearby_photo(album, photo, PHOTO_REACH) if album else None
            if target is None:
                raise ValueError("conflict")  # moved out of reach, or from an album that has gone
            if op == "jump" and album:
                op, place = "show", body["place"]
                if type(place) is not int or not 1 <= place <= len(album[0]):
                    raise ValueError("invalid")
                target = album[0][place - 1]
            payload = {"image": target.rsplit("/", 1)[1]}
            if album and target != before and PHOTO_OPTIONS_KEY not in upstream.attributes.get(PHOTO_PICKER, {}):
                # Counted names can hold a photo that failed to download. The frame's own step skips it.
                paths, place = album
                if target == paths[(place + 1) % len(paths)]:
                    op = "next"
                elif target == paths[place - 1]:
                    op = "previous"

        def shown() -> bool:
            if (upstream.states.get(VIEWER) == "paused") != hold:
                return False
            after = self._displayed()
            if op == "pause" or after is None or before is None:
                return op == "pause"
            # A new album can arrive with the change. It replaces every photo that was in reach.
            return after == target if op == "show" and _folder(after) == _folder(before) else after != before

        commands: list[tuple[str, dict[str, Any]]] = [("toggle_pause", {})] if paused != hold else []
        if op in {"next", "previous"} or (op == "show" and target != before):
            commands.append(("select", payload) if op == "show" else (op, {}))
        if not commands:
            return {}
        self._admit()
        for command, data in commands:
            self._guard(valid, generation, True)
            try:
                await upstream.photo_relay(command, data, generation)
            except (UpstreamError, TimeoutError):
                raise ValueError("unavailable") from None
        await self._confirm(shown, valid, generation, 5.0, True)
        return {}

    def _admit(self) -> None:
        if self.gateway.clock.now() - self._last_dispatch < 0.25:
            raise ValueError("busy")
        self._last_dispatch = self.gateway.clock.now()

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
                clean = validate_config(_of_source(body["config"]), current)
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

        # No awaits separate validation, conflict checking and dispatch admission.
        self._guard(valid, generation)
        self._admit()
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
        playback: bool = False,
    ) -> None:
        deadline = self.gateway.clock.now() + timeout
        while True:
            self._guard(valid, generation, playback)
            if check():
                return
            remaining = deadline - self.gateway.clock.now()
            if remaining <= 0:
                raise ValueError("unconfirmed")
            await self.gateway.clock.sleep(min(0.1, remaining))
