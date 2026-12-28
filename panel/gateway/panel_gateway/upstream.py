"""The single upstream HA WebSocket: auth, explicit subscribe_entities, liveness, recovery."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import random
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import IPv4Address
from typing import Any, NamedTuple, Protocol

from panel_gateway.art_reference import COVER_KEYS, IDLE_URL_KEY, idle_art, player_cover
from panel_gateway.board_frame import board_frame
from panel_gateway.board_status import BOARD_FIELDS, board_field
from panel_gateway.checker_rows import ATTRIBUTE as _CHECKER_KEY
from panel_gateway.checker_rows import compact_checkers
from panel_gateway.climate_facts import LISTS as CLIMATE_LISTS
from panel_gateway.climate_facts import words as climate_words
from panel_gateway.clock import Clock, wait_for
from panel_gateway.config import Limits
from panel_gateway.countdown_rows import compact_countdown, compact_countdowns
from panel_gateway.forecast import Row, sanitize_daily, sanitize_hourly
from panel_gateway.movie_rows import listing
from panel_gateway.photo_reference import (
    PHOTO_OPTIONS_KEY,
    PHOTO_URL_KEY,
    photo_names,
    photo_reference,
)
from panel_gateway.policy import (
    LAST_CHANGED_MARKER,
    AttributeValue,
    PolicyError,
    ServiceCall,
    last_changed_seconds,
)
from panel_gateway.summaries import SCHOOL_FACTS, compact_notifications
from panel_gateway.transport import Connection, Transport
from panel_gateway.weather_home import SUN, sun_row

log = logging.getLogger("panel_gateway.upstream")

_MAX_STATE_LEN = 255
_MAX_CONTEXT_LEN = 64
_OBSERVATIONS_PER_ENTITY = 8
_NOT_CONTROLLABLE = frozenset({"unavailable", "unknown"})
# How a group of HA itself, one of Zigbee2MQTT and players that play together list their members.
_MEMBER_KEYS = frozenset({"entity_id", "group_entities", "group_members"})
# The states whose change time is kept, for the entities that opt in.
_TIMED_STATES: Mapping[str, frozenset[str]] = {
    "cover": frozenset({"open", "opening", "closed", "closing"}),
    "lock": frozenset({"locked", "locking", "unlocked", "unlocking", "jammed", "open", "opening"}),
}
_MAX_ATTRIBUTE_STR = 255
_MAX_ATTRIBUTE_NUMBER = 1e15
_MAX_JSON = 65536

# An absent schedule field can legitimately fall back to another publication.
# A rejected one may have carried privacy flags. Keep only that fact until the
# field is replaced or explicitly removed, including across partial HA updates.
REJECTED_SCHEDULE_FIELD = object()


def attribute_value(value: object) -> AttributeValue | None:
    """A bounded scalar HA attribute value, or ``None`` when it is not one we pass on."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= _MAX_ATTRIBUTE_NUMBER else None
    if isinstance(value, float):
        return value if math.isfinite(value) and abs(value) <= _MAX_ATTRIBUTE_NUMBER else None
    if isinstance(value, str) and len(value) <= _MAX_ATTRIBUTE_STR:
        return value
    return None


def color_text(value: object) -> str | None:
    """HA's ``[hue, saturation]`` as whole-number text, or ``None`` when it is not one."""
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(type(n) not in (int, float) for n in value):
        return None
    hue, saturation = value
    return f"{round(hue)},{round(saturation)}" if 0 <= hue <= 360 and 0 <= saturation <= 100 else None


NAME_LISTS = frozenset({"effect_list", "preset_modes", "source_list"})


def name_list(raw: object) -> str | None:
    """A device's own names, in its order and each once, one on a line: at most 64 of at most 60 characters."""
    names = [name for name in raw if isinstance(name, str) and 0 < len(name) <= 60 and name.isprintable()] if isinstance(raw, list) else []
    return "\n".join(list(dict.fromkeys(names))[:64]) or None


def _json_size(value: object) -> int | None:
    try:
        return len(json.dumps(value, allow_nan=False, separators=(",", ":")))
    except (ValueError, TypeError, RecursionError):
        return None


def upstream_value(key: str, raw: object, updated: object = None) -> object:
    """Retain one bounded JSON value only for a declared Home summary field."""
    if key == "hs_color":
        return color_text(raw)
    if key == "supported_color_modes":
        return ",".join(raw) if isinstance(raw, list) and all(isinstance(m, str) and len(m) < 16 for m in raw[:12]) and len(raw) <= 12 else None
    if key in NAME_LISTS:
        return name_list(raw)
    if key in CLIMATE_LISTS:
        return climate_words(raw)
    if key == "categories":
        # Cache only plain display rows and, server-only, each row's poster path in its
        # exact published shape. No artwork field ever enters the view model.
        return listing(raw)
    if key == PHOTO_URL_KEY:
        # The photo frame's path is kept only in its exact format; it never reaches a browser.
        return photo_reference(raw)
    if key == IDLE_URL_KEY:
        # Only the exact placeholder path of the notices publisher, and server-only as well.
        return idle_art(raw)
    if key == PHOTO_OPTIONS_KEY:
        # The names beside it on the photo frame's picker, kept whole or not at all.
        return photo_names(raw)
    if key in COVER_KEYS:
        # Only which player it names and the cover's hash: never HA's access token, and no path.
        return player_cover(raw)
    if key == _CHECKER_KEY:
        # Keep only fixed checker rows and sanitized, bounded results.
        # Discard IDs, arbitrary names, links and free text (OP1329, OP1393).
        return compact_checkers(raw)
    if key in BOARD_FIELDS:
        return board_field(key, raw, updated)
    if key == "current_frame":
        # Cache only the derived 132-cell board string; the raw JSON is never kept.
        return board_frame(raw)
    if key in {"today", "next", "days", "cycle"}:
        if not isinstance(raw, dict):
            return REJECTED_SCHEDULE_FIELD
        size = _json_size(raw)
        if size is None or size > _MAX_JSON:
            return REJECTED_SCHEDULE_FIELD
        if key != "cycle":
            for row in raw.values() if key == "days" else (raw,):
                if not isinstance(row, dict):
                    return REJECTED_SCHEDULE_FIELD
                classes = row.get("classes", [])
                if not isinstance(classes, list) or any(not isinstance(item, dict) for item in classes):
                    return REJECTED_SCHEDULE_FIELD
        return raw
    if key in SCHOOL_FACTS:
        # Dates and source marks beside the school rows. Without them the rows still stand.
        size = _json_size(raw) if isinstance(raw, dict) else None
        return raw if size is not None and size <= _MAX_JSON else None
    if key in {"active_countdown", "countdowns", "schools", "notifications"}:
        if not isinstance(raw, (dict, list)):
            return None
        # Countdowns keep only the fields rows read, so unused metadata (image
        # prompts, unapproved URLs) on any entry cannot push valid rows past the size
        # bound. An image path is kept only in its exact approved shape (art_reference).
        source = raw
        if key == "countdowns":
            raw = compact_countdowns(source)
        elif key == "active_countdown":
            raw = compact_countdown(source)
        elif key == "notifications":
            raw = compact_notifications(source)
        if raw is None:
            return None
        size = _json_size(raw)
        if size is not None and size > _MAX_JSON and key == "countdowns":
            # Artwork never costs a list its rows: over the bound, keep the rows alone.
            raw = compact_countdowns(source, art=False)
            size = _json_size(raw)
        if size is None or size > _MAX_JSON:
            return None
        return raw
    return attribute_value(raw)


class UpstreamError(Exception):
    pass


CONTEXT_LIFE = 5.0  # HA drops a call's context after this: a later report has one of its own


class _Observation(NamedTuple):
    seq: int
    at: float
    context: str | None  # HA's own, reconstructed
    states: Mapping[str, str]  # after this event, with the target as observed
    reported: Mapping[str, object]  # the target's declared attributes from this event
    fresh_state: bool  # this event explicitly reported the target's state
    changed: bool  # a change, not the snapshot of a new subscription
    known: Mapping[str, object]  # the declared attributes as they stood after it


class Report(NamedTuple):
    """What a call's target said after it was sent."""

    seq: int
    own: bool  # with the call's own context
    late: bool  # a change since HA dropped that context, so nothing tells whose doing it is
    state: str | None  # ``None``: this report did not name it
    known: Mapping[str, object]


_EMPTY: Mapping[str, object] = {}
_Forecast = tuple[str, str]  # weather entity, and sun, daily or hourly
_KEPT_FORECAST = 6 * 3600.0  # for the way back to Home only: HA's answer, moments later, replaces them
Reading = tuple[str, int | None]  # a state, and when HA last changed it


class UpstreamListener(Protocol):
    def upstream_changed(self) -> None: ...

    def upstream_availability(self, available: bool) -> None: ...


@dataclass(frozen=True)
class Dispatch:
    """A service call HA acknowledged: what a confirmation must be correlated with."""

    generation: int
    mark: int  # observation counter before the call was sent
    context_id: str | None  # HA's context for the call, when the result carries one
    at: float = 0.0  # when it was sent

    @property
    def usable_context(self) -> bool:
        # A repeated placeholder made of whitespace or control characters is not correlation.
        return bool(self.context_id) and str(self.context_id).isprintable() and not any(c.isspace() for c in str(self.context_id))


def _context_id(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("id")
    if isinstance(value, str) and 0 < len(value) <= _MAX_CONTEXT_LEN:
        return value
    return None


def backoff_delay(attempt: int, rng: random.Random, cap: float) -> float:
    """Full jitter; the result, jitter included, never exceeds ``cap``."""
    ceiling = min(cap, 0.25 * (2 ** min(attempt, 16)))
    return rng.uniform(0.0, ceiling)


class Upstream:
    def __init__(
        self,
        transport: Transport,
        url: str,
        token: Callable[[], str],
        entity_ids: frozenset[str],
        allowed_calls: frozenset[ServiceCall],
        clock: Clock,
        rng: random.Random,
        limits: Limits,
        attribute_keys: Mapping[str, frozenset[str]] | None = None,
        forecast_entities: frozenset[str] = frozenset(),
        weather_extras: bool = False,
        observed_attributes: Mapping[str, frozenset[str]] | None = None,
        last_changed_entities: frozenset[str] = frozenset(),
        observed_states: frozenset[str] = frozenset(),
        unknown_calls: frozenset[ServiceCall] = frozenset(),
        photo_settings: bool = False,
        optional_entities: frozenset[str] = frozenset(),
        tracker: str | None = None,
    ) -> None:
        self._transport = transport
        self._url = url
        self._token = token
        self.entity_ids = entity_ids  # the allowlist: the most that may ever be subscribed
        self._allowed_calls = allowed_calls
        self._unknown_calls = unknown_calls & allowed_calls
        self._photo_settings = photo_settings
        self._clock = clock
        self._rng = rng
        self._limits = limits
        self.states: dict[str, str] = {}
        self.state_revision = 0  # increments when the state and attribute cache may have changed
        # Per entity, only allowlisted, bounded fields. Nested values stay server-side.
        self._attribute_keys: Mapping[str, frozenset[str]] = attribute_keys or {}
        self.attributes: dict[str, dict[str, object]] = {}
        # When HA last changed each state, in epoch seconds. Only a detail's history says it, never a view.
        self.changed: dict[str, int] = {}
        # Private action inputs never replace Home's compact display projections.
        self._card_fields: dict[str, frozenset[str]] = {}
        self.card_attributes: dict[str, dict[str, object]] = {}
        # Entities whose validated HA ``lc`` is kept under LAST_CHANGED_MARKER (OP1291).
        self._last_changed = frozenset(last_changed_entities) & entity_ids
        # Per action target, the allowlisted attribute keys a confirmation reads (OP1228).
        # Observations keep only these, and only as their own event reported them.
        self._observed_keys: dict[str, frozenset[str]] = {
            eid: frozenset(keys) & self._attribute_keys.get(eid, frozenset())
            for eid, keys in (observed_attributes or {}).items()
            if eid in entity_ids and frozenset(keys) & self._attribute_keys.get(eid, frozenset())
        }
        self._observed_states = observed_states & entity_ids
        self.available = False
        self.reconnects = 0
        self.failed_attempts = 0
        self._listeners: set[UpstreamListener] = set()
        self._conn: Connection | None = None
        self._next_id = 1
        self._sub_id: int | None = None
        # A subscription being made before the current one is dropped: (id, scope, first event).
        self._next_sub: tuple[int, frozenset[str], asyncio.Future[None]] | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._peeks: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._task: asyncio.Task[None] | None = None
        # Subscription scope: what active views need now, and what HA was last asked for.
        self.desired: frozenset[str] = frozenset()
        self.subscribed: frozenset[str] = frozenset()
        # One scope worker per connection owns every subscribe/unsubscribe on it, so a caller
        # cancelled mid-move (a display's ASGI task) never abandons an HA-side transaction.
        self._scope_version = 0  # bumped by every set_scope
        self._scope_kick: asyncio.Event | None = None
        self._scope_waiters: list[tuple[int, asyncio.Future[None]]] = []
        self._scope_worker_conn: Connection | None = None
        # Each ready upstream connection is a new generation; state and commands are bound to it.
        self.generation = 0
        self._obs_seq = 0
        self._observations: dict[str, deque[_Observation]] = {}
        # Compact HA contexts are deltas too: an omitted id keeps the last explicit
        # id on this subscription. Never learn one from a service ACK.
        self._contexts: dict[str, str] = {}
        # Daily forecasts: only for weather entities the caller authorises that are also
        # allowlisted, desired, subscribed and reporting a usable state. Rows are sanitised
        # (``forecast.py``) and keyed by server-side entity_id.
        self._forecast_entities = frozenset(
            e for e in forecast_entities & entity_ids if e.startswith("weather.")
        )
        self._forecast_demand: frozenset[str] = frozenset()
        self.forecasts: dict[str, list[Row]] = {}
        self.hourly: dict[str, list[Row]] = {}
        self.updated: dict[str, float] = {}  # when HA last updated a forecast entity, in epoch seconds
        self.sun: dict[str, Row] = {}  # the sun beside each weather entity
        self._fc_rows: dict[str, dict[str, Any]] = {"sun": self.sun, "daily": self.forecasts, "hourly": self.hourly}
        # Each wanted entity has a daily subscription and, when asked for, one for the hours and
        # one for the sun. Each stands alone: HA may refuse, delay or never answer it, and
        # neither the entity subscription nor a snapshot ever waits for it.
        self._fc_kinds = ("sun", "daily", "hourly") if weather_extras else ("daily",)
        self._fc_kept: dict[_Forecast, tuple[float, Any]] = {}  # the last rows, from when nobody read them any more
        self._fc_subs: dict[_Forecast, int] = {}  # subscriptions on the current connection, including pending removals
        self._fc_ids: dict[int, _Forecast] = {}  # subscription id -> forecast for messages we still accept
        self._fc_unsupported: set[_Forecast] = set()  # HA refused it during its current period of eligibility
        # Entities read beside the views in one subscription of their own. No view waits for it,
        # and a refusal is not asked again on this connection.
        self._optional_entities = optional_entities - entity_ids
        self._optional_desired: frozenset[str] = frozenset()
        # Per entity, the attributes under which HA lists others that it stands for. Their names are not kept.
        self._listing: dict[str, frozenset[str]] = {}
        self._optional_sub: tuple[int, frozenset[str]] | None = None
        self._optional_refused: frozenset[str] = frozenset()
        self.optional: dict[str, Reading] = {}
        # The display that this device tracker follows. Its last known address stands until HA reports another.
        self._tracker = tracker
        self.address: str | None = None

    def configure_card_fields(self, fields: Mapping[str, frozenset[str]]) -> None:
        """Opt in only already mapped entities. This never changes subscription scope."""
        if self._task is not None:
            raise ValueError("card fields must be configured before start")
        self._card_fields = {e: keys for e, keys in fields.items() if e in self.entity_ids}

    def _merge_card_fields(self, eid: str, delta: object) -> None:
        fields = self._card_fields.get(eid)
        if not fields or not isinstance(delta, dict):
            return
        attrs = self.card_attributes.setdefault(eid, {})
        for key in fields.intersection(delta):
            value = delta[key]
            size = _json_size(value)
            # The board uses explicit null to signal an idle source/preview. Omitted
            # and invalid fields still leave the studio awaiting a fresh publication.
            idle = eid == "sensor.vestaboard_configuration_status" and key in (
                "current_frame", "current_source", "ai_art_preview",
            )
            if size is None or size > 524_288 or (value is None and not idle):
                attrs.pop(key, None)
            else:
                attrs[key] = value

    def add_listener(self, listener: UpstreamListener) -> None:
        self._listeners.add(listener)

    def remove_listener(self, listener: UpstreamListener) -> None:
        self._listeners.discard(listener)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def set_scope(
        self, entities: frozenset[str], *, forecast_demand: frozenset[str] | None = None,
        optional: frozenset[str] = frozenset(),
    ) -> None:
        """Set every scope before yielding to the worker.

        Forecast demand may further restrict the configured forecast entities in scope.
        """
        self._optional_desired = optional & self._optional_entities
        if self._tracker is not None and entities:
            self._optional_desired |= {self._tracker}
        self.desired = entities & self.entity_ids
        forecasts = self._forecast_entities & self.desired
        if forecast_demand is not None:
            forecasts &= forecast_demand
        dropped = self._forecast_demand - forecasts
        self._forecast_demand = forecasts
        changed = False
        for eid in dropped:
            changed |= self._drop_forecast(eid, keep=True)
        if changed:
            self._notify()
        self._scope_version += 1
        kick = self._scope_kick
        if self._conn is None or not self.available or kick is None:
            return  # the next connection subscribes the desired scope
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._scope_waiters.append((self._scope_version, fut))
        kick.set()
        # Shielded: cancelling the caller never cancels the worker's subscribe/unsubscribe,
        # which converges on whatever scope is desired by the time it runs.
        await asyncio.shield(fut)

    async def call_service(
        self, call: ServiceCall, generation: int, sending: Callable[[], None] | None = None,
    ) -> Dispatch:
        """``sending`` is told only once every check has passed and the call is on its way."""
        if call not in self._allowed_calls or call.entity_id not in self.entity_ids or not call.well_formed:
            raise PolicyError("service_not_allowed")
        conn = self._conn
        if conn is None or not self.available:
            raise UpstreamError("unavailable")
        if generation != self.generation:
            raise UpstreamError("stale_generation")
        if call.entity_id not in self.subscribed:
            raise UpstreamError("scope_not_ready")  # HA has not sent the target's first event yet
        if not self.controllable(call.entity_id, allow_unknown=call in self._unknown_calls):
            raise UpstreamError("target_unavailable")  # HA has not reported it, or reports it unavailable
        msg: dict[str, Any] = {
            "type": "call_service",
            "domain": call.domain,
            "service": call.service,
            "target": {"entity_id": call.entity_id},
        }
        data = call.data_for(self.attributes.get(call.entity_id, _EMPTY))  # only a declared call carries any
        if data is not None:
            msg["service_data"] = data
        mark, at = self._obs_seq, self._clock.now()
        if sending is not None:
            sending()
        reply = await self._request(conn, msg, self._limits.service_timeout)
        if reply.get("type") != "result" or reply.get("success") is not True:
            raise UpstreamError("service_failed")
        result = reply.get("result")
        context = _context_id(result.get("context")) if isinstance(result, dict) else None
        return Dispatch(generation=generation, mark=mark, context_id=context, at=at)

    async def photo_relay(self, command: str, payload: dict[str, Any], generation: int) -> None:
        """One typed Photos operation, already validated by PhotoSettings, never a client service."""
        from panel_gateway.photo_settings import PUBLISHERS

        if not self._photo_settings or generation != self.generation or not self.scope_ready(PUBLISHERS):
            raise UpstreamError("unavailable")
        if command in {"toggle_pause", "set_interval", "set_pause_auto_resume", "next", "previous", "select"}:
            script = "wall_display_photo_frame_relay"
        elif command in {"update_config", "sync_filter", "refresh_now"}:
            script = "immich_fetcher_relay"
        else:
            raise UpstreamError("service_not_allowed")
        conn = self._conn
        if conn is None:
            raise UpstreamError("unavailable")
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        reply = await self._request(conn, {
            "type": "call_service", "domain": "script", "service": script,
            "service_data": {"command": command, "payload": data},
        }, self._limits.service_timeout)
        if reply.get("type") != "result" or reply.get("success") is not True:
            raise UpstreamError("service_failed")

    async def five_minute_means(self, entity_id: str, start: int, generation: int) -> object:
        """HA's own means of one subscribed sensor since ``start`` (epoch seconds). Reads only."""
        conn = self._conn
        if (
            conn is None or generation != self.generation or not entity_id.startswith("sensor.")
            or not self.scope_ready(frozenset({entity_id}))
        ):
            raise UpstreamError("unavailable")
        reply = await self._request(conn, {
            "type": "recorder/statistics_during_period", "statistic_ids": [entity_id], "period": "5minute", "types": ["mean"],
            "start_time": datetime.fromtimestamp(start, UTC).isoformat(),
        }, self._limits.service_timeout)
        found = reply.get("result")
        if reply.get("type") != "result" or reply.get("success") is not True or not isinstance(found, dict):
            raise UpstreamError("history_failed")
        return found.get(entity_id, [])

    async def peek(self, entities: frozenset[str], generation: int) -> dict[str, tuple[str, dict[str, object]]]:
        """What HA reports at this moment for bound entities that no open view may need. Reads only.

        One subscription that ends with its first event, so a room nobody has open costs HA one answer.
        """
        conn = self._conn
        if conn is None or generation != self.generation or not entities or not entities <= self.entity_ids:
            raise UpstreamError("unavailable")
        mid = self._id()
        seen: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._peeks[mid] = seen
        try:
            await conn.send(json.dumps({"id": mid, "type": "subscribe_entities", "entity_ids": sorted(entities)}))
            event = await wait_for(self._clock, seen, self._limits.service_timeout)
        except TimeoutError:
            raise UpstreamError("timeout") from None
        except OSError:
            raise UpstreamError("disconnected") from None
        finally:
            del self._peeks[mid]
            with contextlib.suppress(OSError):
                await conn.send(json.dumps({"id": self._id(), "type": "unsubscribe_events", "subscription": mid}))
        rows = event.get("a")
        if not isinstance(rows, dict):
            raise UpstreamError("refused")
        return {
            eid: (row["s"], attributes if isinstance(attributes := row.get("a"), dict) else {})
            for eid, row in rows.items() if eid in entities and isinstance(row, dict) and isinstance(row.get("s"), str)
        }

    def scope_ready(self, entities: frozenset[str]) -> bool:
        """True when HA is available and has sent the first event for every entity in ``entities``.

        Until then the cache holds nothing authoritative for them on this connection.
        """
        return self.available and self._conn is not None and entities <= self.subscribed

    def controllable(self, entity_id: str, *, allow_unknown: bool = False) -> bool:
        """HA has initialised ``entity_id`` on this connection and reports a usable state for it."""
        unusable = _NOT_CONTROLLABLE - {"unknown"} if allow_unknown else _NOT_CONTROLLABLE
        state = self.states.get(entity_id)
        return self.scope_ready(frozenset({entity_id})) and state is not None and state not in unusable

    def is_group(self, entity_id: str) -> bool:
        """Whether HA lists other entities behind this one, so that a command for it reaches several devices."""
        return entity_id in self._listing

    def target_state(self, entity_id: str, *, allow_unknown: bool = False) -> str | None:
        """The latest raw state HA reported for a controllable ``entity_id``, else ``None``.

        Reads only the scoped cache, so it reveals nothing ``controllable`` does not gate.
        """
        return self.states.get(entity_id) if self.controllable(entity_id, allow_unknown=allow_unknown) else None

    def correlated_states(
        self, entity_id: str, dispatch: Dispatch, require_context: bool = False
    ) -> list[Mapping[str, str]]:
        """The states HA held at each observation of ``entity_id`` correlated to ``dispatch``.

        An observation counts when it arrived after the call was sent, on the same
        connection, and, when HA returned a context for the call, carries that context.
        Each entry is the whole state map recorded with that observation, never the
        current cache, so a later change by another actor, to the target or to any
        other entity a confirmation rule reads, cannot lend a match to the command.
        The target is absent when the observation carried no usable state.
        With ``require_context`` a call HA returned no usable context for has none.
        Strict state-only confirmation also requires an explicit target state field.
        """
        return [
            states for states, _ in self.correlated_observations(
                entity_id, dispatch, require_context, require_state=require_context,
            )
        ]

    def correlated_observations(
        self, entity_id: str, dispatch: Dispatch, require_context: bool = False,
        *, require_state: bool = False,
    ) -> list[tuple[Mapping[str, str], Mapping[str, object]]]:
        """Like ``correlated_states``, each with the target's observed attributes (OP1228).

        The attributes are only the keys declared for confirmation that this
        observation's own event reported with a valid value: never the cache, so an
        observation that carried only a state, or only other attributes, reports none.
        Strict observations require a fresh target state or declared attribute;
        ``require_state`` additionally excludes attribute-only observations.
        """
        if dispatch.generation != self.generation or not self.available:
            return []
        if require_context and not dispatch.usable_context:
            return []
        return [
            (seen.states, seen.reported)
            for seen in self._observations.get(entity_id, ())
            if seen.seq > dispatch.mark and (dispatch.context_id is None or seen.context == dispatch.context_id)
            and (not require_context or seen.fresh_state or seen.reported)
            and (not require_state or seen.fresh_state)
        ]

    def reports(self, entity_id: str, dispatch: Dispatch, since: int = 0) -> list[Report]:
        """What the target itself reported since the call, also once HA has dropped its context.

        Empty without a usable context: then nothing ties even the first report to the call.
        """
        if dispatch.generation != self.generation or not self.available or not dispatch.usable_context:
            return []
        return [
            Report(
                seen.seq, seen.context == dispatch.context_id, seen.changed and seen.at - dispatch.at > CONTEXT_LIFE,
                seen.states.get(entity_id) if seen.fresh_state else None, seen.known,
            )
            for seen in self._observations.get(entity_id, ())
            if seen.seq > max(dispatch.mark, since) and (seen.fresh_state or seen.reported)
        ]

    # -- internals -------------------------------------------------------------------

    def _id(self) -> int:
        mid = self._next_id
        self._next_id += 1
        return mid

    async def _request(
        self,
        conn: Connection,
        msg: dict[str, Any],
        timeout: float,
        mid: int | None = None,
    ) -> dict[str, Any]:
        mid = self._id() if mid is None else mid
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        try:
            await conn.send(json.dumps({"id": mid, **msg}))
            return await wait_for(self._clock, fut, timeout)
        except TimeoutError:
            raise UpstreamError("timeout") from None
        except OSError:  # ConnectionError included: the socket closed during send or wait
            raise UpstreamError("disconnected") from None
        finally:
            self._pending.pop(mid, None)

    async def _recv(self, conn: Connection) -> dict[str, Any]:
        text = await conn.recv()
        if len(text) > self._limits.max_upstream_message_bytes:
            raise UpstreamError("oversize")
        msg = json.loads(text)
        if not isinstance(msg, dict):
            raise UpstreamError("malformed")
        return msg

    async def _open(self) -> Connection:
        conn = await self._transport.connect(self._url)
        try:
            if (await self._recv(conn)).get("type") != "auth_required":
                raise UpstreamError("handshake")
            await conn.send(json.dumps({"type": "auth", "access_token": self._token()}))
            if (await self._recv(conn)).get("type") != "auth_ok":
                raise UpstreamError("auth")
            self._next_id = 1
            self._sub_id = None
            self.subscribed = frozenset()
            self._clear_state()
            self._observations.clear()
            self._reset_forecasts()
            if self.desired:
                await self._subscribe_inline(conn, self.desired)
            return conn
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.close()
            raise

    async def _subscribe_inline(self, conn: Connection, scope: frozenset[str]) -> None:
        """Subscribe during the handshake, before the reader runs; return after the first event."""
        sub_id = self._id()
        await conn.send(
            json.dumps(
                {
                    "id": sub_id,
                    "type": "subscribe_entities",
                    "entity_ids": sorted(scope),
                }
            )
        )
        while True:
            msg = await self._recv(conn)
            if msg.get("id") != sub_id:
                continue
            if msg.get("type") == "result" and msg.get("success") is not True:
                raise UpstreamError("subscribe")
            event = msg.get("event")
            if msg.get("type") == "event" and isinstance(event, dict) and isinstance(event.get("a"), dict):
                self._sub_id = sub_id
                self.subscribed = scope
                self._replace(event)
                return

    def _release_scope_waiters(self, version: int | None) -> None:
        """Wake callers whose requested scope version has been handled (all, when ``None``)."""
        keep: list[tuple[int, asyncio.Future[None]]] = []
        for wanted, fut in self._scope_waiters:
            if version is None or wanted <= version:
                if not fut.done():
                    fut.set_result(None)
            else:
                keep.append((wanted, fut))
        self._scope_waiters = keep

    async def _scope_worker(self, conn: Connection, kick: asyncio.Event) -> None:
        """Converge ``conn``'s subscription on the desired scope until the connection ends.

        Bound to one connection: it is cancelled with it and touches nothing of a later
        generation. A failed move fails closed: the connection is closed and the reconnect
        subscribes the desired scope afresh, so HA never keeps a subscription we lost track of.
        """
        try:
            while conn is self._conn:
                await kick.wait()
                kick.clear()
                version = self._scope_version
                try:
                    while self.desired != self.subscribed and conn is self._conn:
                        await self._sync_scope(conn)
                except (UpstreamError, ConnectionError) as exc:
                    log.info("upstream scope sync failed kind=%s", exc)
                    with contextlib.suppress(Exception):
                        await conn.close()
                    return
                self._release_scope_waiters(version)
                if conn is self._conn:
                    try:
                        await self._sync_forecasts(conn)
                        await self._sync_optional(conn)
                    except OSError as exc:  # the socket is gone; the reader ends this connection
                        log.info("upstream forecast sync failed kind=%s", type(exc).__name__)
                        return
        finally:
            if self._scope_worker_conn is conn:
                self._scope_kick = None
                self._scope_worker_conn = None
                self._release_scope_waiters(None)

    async def _sync_scope(self, conn: Connection) -> None:
        """Move the live subscription one step towards the desired scope. Worker only.

        Make before break: the current subscription keeps serving, and its scope stays
        initialised, until HA sends the new subscription's first event. The reader then
        switches to the new subscription in one step, and the old one is dropped, so a
        view that is in both scopes never loses readiness when another view moves.
        """
        scope = self.desired
        if scope == self.subscribed or conn is not self._conn:
            return
        old = self._sub_id
        if scope:
            ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            sub_id = self._id()
            self._next_sub = (sub_id, scope, ready)
            try:
                reply = await self._request(
                    conn,
                    {"type": "subscribe_entities", "entity_ids": sorted(scope)},
                    self._limits.service_timeout,
                    mid=sub_id,
                )
                if reply.get("success") is not True:
                    raise UpstreamError("subscribe")
                await wait_for(self._clock, ready, self._limits.service_timeout)
            except TimeoutError:
                raise UpstreamError("subscribe_timeout") from None
            finally:
                self._next_sub = None
        else:
            self._sub_id = None  # events for the old subscription are ignored from here on
            self.subscribed = frozenset()
            self._clear_state()
            self.forecasts.clear()
            self.hourly.clear()
            self.sun.clear()  # subscriptions are dropped by the forecast sync that follows
        if old is not None:
            reply = await self._request(
                conn,
                {"type": "unsubscribe_events", "subscription": old},
                self._limits.service_timeout,
            )
            if reply.get("success") is not True:
                raise UpstreamError("unsubscribe")
        self._notify()

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener.upstream_changed()

    async def _run(self) -> None:
        attempt = 0
        while True:
            try:
                conn = await wait_for(self._clock, self._open(), self._limits.attempt_timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure means retry
                self.failed_attempts += 1
                log.info("upstream attempt failed kind=%s", type(exc).__name__)
                await self._clock.sleep(backoff_delay(attempt, self._rng, self._limits.backoff_cap))
                attempt += 1
                continue
            attempt = 0
            self._conn = conn
            self.generation += 1
            self._set_available(True)
            try:
                await self._serve(conn)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any loss means reconnect
                log.info("upstream lost kind=%s", type(exc).__name__)
            finally:
                self._conn = None
                self._sub_id = None
                self.subscribed = frozenset()
                self._reset_optional()
                if self._reset_forecasts():
                    self._notify()
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("upstream lost"))
                self._pending.clear()
                self._set_available(False)
                with contextlib.suppress(Exception):
                    await conn.close()
            self.reconnects += 1
            await self._clock.sleep(backoff_delay(0, self._rng, self._limits.backoff_cap))

    async def _serve(self, conn: Connection) -> None:
        kick = asyncio.Event()
        self._scope_kick, self._scope_worker_conn = kick, conn
        reader = asyncio.ensure_future(self._reader(conn))
        pinger = asyncio.ensure_future(self._pinger(conn))
        # The scope may have changed while connecting; converge once the reader runs.
        sync = asyncio.ensure_future(self._scope_worker(conn, kick))
        kick.set()
        try:
            done, _ = await asyncio.wait({reader, pinger}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise UpstreamError("ended")
        finally:
            for task in (reader, pinger, sync):
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    async def _reader(self, conn: Connection) -> None:
        while True:
            msg = await self._recv(conn)
            mid = msg.get("id")
            kind = msg.get("type")
            nxt = self._next_sub
            if isinstance(mid, int) and mid in self._fc_ids:
                self._forecast_message(mid, msg)
                continue
            if self._optional_sub is not None and mid == self._optional_sub[0]:
                self._optional_message(msg)
                continue
            if isinstance(mid, int) and mid in self._peeks:
                seen = self._peeks[mid]
                if not seen.done() and (kind == "event" or msg.get("success") is not True):
                    event = msg.get("event")
                    seen.set_result(event if isinstance(event, dict) else {})
                continue
            if kind == "event" and isinstance(msg.get("event"), dict) and mid is not None:
                before = self._forecast_wanted()
                if nxt is not None and mid == nxt[0] and not nxt[2].done():
                    if not isinstance(msg["event"].get("a"), dict):
                        continue  # not its first event; the current subscription still serves
                    # The new subscription's first event is the fresh authoritative state:
                    # switch to it in one step; the old subscription is ignored from here on.
                    self._sub_id, self.subscribed = nxt[0], nxt[1]
                    self._replace(msg["event"])
                    nxt[2].set_result(None)
                elif mid == self._sub_id:
                    self._apply(msg["event"])
                else:
                    continue
                after = self._forecast_wanted()
                for eid in (before | self._forecast_demand & self.subscribed) - after:
                    self._drop_forecast(eid, keep=eid not in self.subscribed)
                if after != before and self._scope_kick is not None:
                    self._scope_kick.set()
                self._notify()
            elif kind in ("result", "pong") and isinstance(mid, int) and mid in self._pending:
                fut = self._pending[mid]
                if not fut.done():
                    fut.set_result(msg)

    async def _pinger(self, conn: Connection) -> None:
        while True:
            await self._clock.sleep(self._limits.ping_interval)
            reply = await self._request(conn, {"type": "ping"}, self._limits.ping_timeout)
            if reply.get("type") != "pong":
                raise UpstreamError("ping")

    def _clear_state(self) -> None:
        self.states.clear()
        self.attributes.clear()
        self.changed.clear()
        self.card_attributes.clear()
        self.updated.clear()
        self._contexts.clear()
        self.state_revision += 1

    def _replace(self, event: dict[str, Any]) -> None:
        self._clear_state()
        self._apply(event)

    def _apply(self, event: dict[str, Any]) -> None:
        """Apply one compact ``subscribe_entities`` event: ``a`` adds, ``c`` changes, ``r`` removes.

        ``a`` replaces an entity's state and attributes. ``c`` carries ``+`` (new state,
        context and changed attributes) and ``-`` (removed attribute keys). Only allowlisted
        entities in the current scope and their allowlisted attribute keys are kept; an
        invalid state drops the cached one, so it reads as missing rather than stale.
        """
        self.state_revision += 1
        scope = self.subscribed | self.desired
        seen: list[tuple[str, object, str | None, Mapping[str, object], bool, bool]] = []
        added = event.get("a")
        if isinstance(added, dict):
            for eid, data in added.items():
                if eid in scope and eid in self.entity_ids and isinstance(data, dict):
                    state = self._store(eid, data.get("s"))
                    context = self._update_context(eid, data, replace=True)
                    self.attributes.pop(eid, None)
                    self.card_attributes.pop(eid, None)
                    self._listing.pop(eid, None)
                    self._track_members(eid, data.get("a"))
                    if state is not None:
                        self._merge_attributes(eid, data.get("a"), data.get("lu", data.get("lc")))
                    self._track_last_changed(eid, data, state, keep=False)
                    # A snapshot combines attributes from different events with only
                    # the entity's latest context. Only a change can prove an attribute.
                    seen.append((eid, context, state, _EMPTY, state is not None, False))
        changed = event.get("c")
        if isinstance(changed, dict):
            for eid, data in changed.items():
                if eid not in scope or eid not in self.entity_ids or not isinstance(data, dict):
                    continue
                plus, minus = data.get("+"), data.get("-")
                self._track_members(eid, plus.get("a") if isinstance(plus, dict) else None, minus)
                if isinstance(minus, dict) and isinstance(minus.get("a"), list):
                    attrs = self.attributes.get(eid)
                    allowed = self._attribute_keys.get(eid, frozenset())
                    private = self.card_attributes.get(eid)
                    for key in minus["a"]:
                        if private is not None and isinstance(key, str):
                            private.pop(key, None)
                        # Only allowlisted HA keys are ever cached, so only they can be removed.
                        if attrs is not None and isinstance(key, str) and key in allowed:
                            attrs.pop(key, None)
                if not isinstance(plus, dict):
                    continue
                previous = self.states.get(eid)
                # An attribute-only change leaves the state as it was when HA reported it.
                state = self._store(eid, plus.get("s")) if "s" in plus else previous
                if state is None:
                    self.attributes.pop(eid, None)
                    self.card_attributes.pop(eid, None)
                else:
                    self._merge_attributes(eid, plus.get("a"), plus.get("lu", plus.get("lc")))
                # A last-updated-only, attribute-only or same-state change keeps the time.
                same = "s" not in plus or (previous is not None and state == previous)
                self._track_last_changed(eid, plus, state, keep=same)
                observed = None if eid in self._observed_states and "s" not in plus else state
                reported = self._reported(eid, state, plus.get("a"))
                context = self._update_context(eid, plus)
                # Context supplies identity, never evidence from cached values. Strict
                # confirmations separately require a fresh state or declared attribute.
                seen.append((eid, context, observed, reported, "s" in plus and state is not None, True))
        removed = event.get("r")
        if isinstance(removed, list):
            for eid in removed:
                if isinstance(eid, str):
                    self.states.pop(eid, None)
                    self.attributes.pop(eid, None)
                    self.card_attributes.pop(eid, None)
                    self._contexts.pop(eid, None)
        # The connected policy cannot dispatch commands. It needs no history of state maps.
        if seen and self._allowed_calls:
            self._observe(seen)

    def _track_members(self, eid: str, attributes: object, minus: object = None) -> None:
        listing = set(self._listing.get(eid, ()))
        if isinstance(minus, dict) and isinstance(minus.get("a"), list):
            listing -= {key for key in minus["a"] if isinstance(key, str)}
        if isinstance(attributes, dict):
            for key in _MEMBER_KEYS & attributes.keys():
                members = attributes[key]
                if isinstance(members, list) and any(member != eid for member in members):
                    listing.add(key)
                else:
                    listing.discard(key)
        if listing:
            self._listing[eid] = frozenset(listing)
        else:
            self._listing.pop(eid, None)

    def _update_context(self, eid: str, data: dict[str, Any], *, replace: bool = False) -> str | None:
        """Reconstruct only the id from HA's compact context, within one subscription."""
        if not self._allowed_calls:
            return None  # a read-only policy needs no command correlation data
        if replace:
            self._contexts.pop(eid, None)
        if "c" in data:
            raw = data["c"]
            # HA sends only changed context fields; parent/user changes keep the id.
            metadata_only = (
                isinstance(raw, dict) and bool(raw) and "id" not in raw
                and raw.keys() <= {"parent_id", "user_id"}
            )
            if not metadata_only:
                context = _context_id(raw)
                if context is None:
                    self._contexts.pop(eid, None)
                else:
                    self._contexts[eid] = context
        return self._contexts.get(eid)

    def _forecast_eligible(self, eid: str) -> bool:
        return (
            eid in self._forecast_demand
            and eid in self.subscribed
            and self.states.get(eid) not in (None, "", *_NOT_CONTROLLABLE)
        )

    def _forecast_wanted(self) -> frozenset[str]:
        return frozenset(eid for eid in self._forecast_demand if self._forecast_eligible(eid))

    def forecast(self, eid: str, kind: str) -> Any:
        """HA's rows, or the last ones of before until HA answers the subscription that replaces theirs."""
        rows = self._fc_rows[kind].get(eid)
        kept = self._fc_kept.get((eid, kind))
        if rows is None and kept and self._forecast_eligible(eid) and self._clock.now() - kept[0] <= _KEPT_FORECAST:
            return kept[1]
        return rows

    def _drop_forecast(self, eid: str, *, keep: bool = False) -> bool:
        """End its forecasts. ``keep`` their rows for a reader that comes back, unless its state is unusable."""
        # Retain the old ID for unsubscribe. Messages for it are invalid immediately,
        # including when demand or a usable state returns before the worker runs.
        had = False
        for kind in self._fc_kinds:
            sub_id = self._fc_subs.get((eid, kind))
            if sub_id is not None:
                self._fc_ids.pop(sub_id, None)
            self._fc_unsupported.discard((eid, kind))
            rows = self._fc_rows[kind].pop(eid, None)
            had |= rows is not None
            if not keep:
                self._fc_kept.pop((eid, kind), None)
            elif rows is not None:
                self._fc_kept[eid, kind] = self._clock.now(), rows
        return had

    def _reset_forecasts(self) -> bool:
        """Forget every forecast subscription and row (a new or lost connection)."""
        had = any(self._fc_rows.values())
        for rows in self._fc_rows.values():
            rows.clear()
        self._fc_kept.clear()
        self._fc_subs.clear()
        self._fc_ids.clear()
        self._fc_unsupported.clear()
        return had

    async def _sync_forecasts(self, conn: Connection) -> None:
        """Hold one subscription per wanted entity and kind of forecast. Scope worker only.

        Messages are sent without waiting for HA's result: the reader handles results and
        events, so a slow or refused forecast never delays a scope move or its ack. An entity
        that leaves the wanted set is forgotten before its unsubscribe is sent, so anything
        HA still sends for it is ignored. A refused unsubscribe is harmless and ignored.
        """
        for held, sub_id in sorted(self._fc_subs.items()):
            if sub_id in self._fc_ids:
                continue
            self._fc_subs.pop(held, None)
            await conn.send(
                json.dumps({"id": self._id(), "type": "unsubscribe_events", "subscription": sub_id})
            )
        # The sun is asked for first, so a night sky normally arrives with the forecast.
        for eid, kind in [(eid, kind) for eid in sorted(self._forecast_wanted()) for kind in self._fc_kinds]:
            if (eid, kind) in self._fc_subs or (eid, kind) in self._fc_unsupported:
                continue
            if conn is not self._conn:
                break
            if not self._forecast_eligible(eid):
                continue  # eligibility may have changed during a previous send
            sub_id = self._id()
            self._fc_subs[eid, kind] = sub_id
            self._fc_ids[sub_id] = eid, kind
            await conn.send(
                json.dumps(
                    {
                        "id": sub_id,
                        **({"type": "subscribe_entities", "entity_ids": [SUN]} if kind == "sun" else
                           {"type": "weather/subscribe_forecast", "entity_id": eid, "forecast_type": kind}),
                    }
                )
            )

    def optional_wanted(self, entity: str) -> bool:
        """An open view wants this optional entity now, and HA is there to ask."""
        return self.available and entity in self._optional_desired

    def _reset_optional(self) -> None:
        self._optional_sub = None
        self._optional_refused = frozenset()
        self.optional.clear()

    async def _sync_optional(self, conn: Connection) -> None:
        """Hold one subscription for the optional entities. Scope worker only, and never waited for."""
        wanted, held = self._optional_desired, self._optional_sub
        if held is not None and held[1] != wanted:
            old = held[0]
            self._optional_sub = held = None
            self.optional.clear()
            await conn.send(json.dumps({"id": self._id(), "type": "unsubscribe_events", "subscription": old}))
        if held is None and wanted and wanted != self._optional_refused and conn is self._conn:
            self._optional_sub = (self._id(), wanted)
            await conn.send(json.dumps(
                {"id": self._optional_sub[0], "type": "subscribe_entities", "entity_ids": sorted(wanted)}
            ))

    def _optional_message(self, msg: dict[str, Any]) -> None:
        """Keep the state and change time of each optional entity from HA's compact events."""
        assert self._optional_sub is not None
        entities = self._optional_sub[1]
        if msg.get("type") == "result" and msg.get("success") is not True:
            self._reset_optional()
            self._optional_refused = entities
            log.info("upstream optional entities refused count=%d", len(entities))
        event = msg.get("event")
        if msg.get("type") != "event" or not isinstance(event, dict):
            return
        for part in ("a", "c"):
            rows = event.get(part)
            for eid, data in rows.items() if isinstance(rows, dict) else ():
                if part == "c" and isinstance(data, dict):
                    data = data.get("+")
                if eid == self._tracker:
                    self._locate(data)
                    continue
                if eid not in entities or not isinstance(data, dict) or "s" not in data:
                    continue
                state, prior = data["s"], self.optional.get(eid)
                if not isinstance(state, str):
                    self.optional.pop(eid, None)
                elif "lc" in data or part == "a" or prior is None or prior[0] != state:
                    self.optional[eid] = state, last_changed_seconds(data.get("lc"))
        removed = event.get("r")
        for eid in removed if isinstance(removed, list) else ():
            if isinstance(eid, str):
                self.optional.pop(eid, None)
        self._notify()

    def _locate(self, data: object) -> None:
        """Keep the tracked display's address, and nothing else that the tracker says."""
        attributes = data.get("a") if isinstance(data, dict) else None
        ip = attributes.get("ip") if isinstance(attributes, dict) else None
        with contextlib.suppress(ValueError):
            if isinstance(ip, str):
                self.address = str(IPv4Address(ip))

    def _forecast_message(self, sub_id: int, msg: dict[str, Any]) -> None:
        """Apply a forecast subscription's result or event; never touches entity state."""
        held = self._fc_ids[sub_id]
        eid, forecast = held
        store = self._fc_rows[forecast]
        kind = msg.get("type")
        if kind == "result":
            if msg.get("success") is not True:  # not found, or no such forecast
                del self._fc_ids[sub_id]
                self._fc_subs.pop(held, None)
                self._fc_unsupported.add(held)
                kept = self._fc_kept.pop(held, None) is not None
                if store.pop(eid, None) is not None or kept:
                    self._notify()
            return
        if kind != "event":
            return
        event = msg.get("event")
        kept = self._fc_kept.pop(held, None) is not None  # HA has answered, whatever it said
        rows = (sun_row(store.get(eid), event) if forecast == "sun"
                else sanitize_daily(event) if forecast == "daily" else sanitize_hourly(event))
        if rows is None or not self._forecast_eligible(eid):
            if store.pop(eid, None) is not None or kept:
                self._notify()
        elif store.get(eid) != rows:
            store[eid] = rows
            self._notify()

    def _merge_attributes(self, eid: str, delta: object, updated: object = None) -> None:
        """Replace stale values with bounded data, a schedule rejection marker, or absence."""
        self._merge_card_fields(eid, delta)
        if eid in self._forecast_entities and isinstance(updated, (int, float)):
            self.updated[eid] = updated
        allowed = self._attribute_keys.get(eid)
        if not allowed or not isinstance(delta, dict):
            return
        attrs = self.attributes.setdefault(eid, {})
        for key in allowed:
            if key in delta:
                raw = delta[key]
                if self._photo_settings and eid == "sensor.immich_fetcher_status" and key in {
                    "filters", "people_available", "location_aliases", "albums_available",
                    "favorite_people", "empty_filters",
                }:
                    # A large or incomplete field must never become a writable subset.
                    value: object = raw if type(raw) is str and len(raw) <= 524288 else None
                else:
                    value = upstream_value(key, raw, updated)
                if value is None:
                    attrs.pop(key, None)
                else:
                    attrs[key] = value

    def _track_last_changed(self, eid: str, data: Mapping[str, object], state: str | None, *, keep: bool) -> None:
        """Keep or clear ``eid``'s HA last-changed time from this event's top-level ``lc`` only.

        Only for opted-in garage covers, entry locks, kitchen alarm indicators and the health
        check controller's heartbeat. A missing or unrecognized state clears it; so does a
        malformed ``lc``, or a replaced state that carries no ``lc``. Nested HA attributes,
        ``lu`` and receipt time are never read.
        """
        if (at := last_changed_seconds(data.get("lc"))) is not None:
            self.changed[eid] = at
        if eid not in self._last_changed:
            return
        seconds: int | None = None
        alarm = eid.startswith("input_boolean.kitchen_timer_") and eid.endswith("_ringing")
        beat = eid.startswith("input_datetime.") and state not in _NOT_CONTROLLABLE
        if beat or state in (("on", "off") if alarm else _TIMED_STATES.get(eid.partition(".")[0], ())):
            if "lc" in data:
                seconds = last_changed_seconds(data["lc"])
            elif keep:
                return
        if seconds is None:
            attrs = self.attributes.get(eid)
            if attrs is not None:
                attrs.pop(LAST_CHANGED_MARKER, None)
        else:
            # The garage and the locks show whole seconds. Alarm episode checks need the exact
            # validated change time, including fractions, for rapid replacements.
            self.attributes.setdefault(eid, {})[LAST_CHANGED_MARKER] = data["lc"] if alarm else seconds

    def _reported(self, eid: str, state: str | None, delta: object) -> Mapping[str, object]:
        """The target's confirmation attribute keys this event itself reported, sanitised.

        Empty unless an action declared keys for ``eid``, the event carried a usable
        state, and the delta held a valid value for the key. Nothing else is retained.
        """
        keys = self._observed_keys.get(eid)
        if not keys or state is None or not isinstance(delta, dict):
            return _EMPTY
        reported = {}
        for key in keys:
            if key in delta:
                value = upstream_value(key, delta[key])
                if value is not None:
                    reported[key] = value
        return reported or _EMPTY

    def _observe(self, seen: list[tuple[str, object, str | None, Mapping[str, object], bool, bool]]) -> None:
        """Record each observation with one consistent copy of the states after its event.

        Storage stays bounded: each entity keeps its last few observations, and each
        copy holds at most the allowlisted entities plus the target's own declared
        confirmation attributes as that event reported them.
        """
        after = dict(self.states)
        for eid, context, state, reported, fresh_state, changed in seen:
            states: Mapping[str, str] = after
            if after.get(eid) != state:  # the target exactly as this observation reported it
                own = dict(after)
                own.pop(eid, None)
                if state is not None:
                    own[eid] = state
                states = own
            self._obs_seq += 1
            ring = self._observations.setdefault(eid, deque(maxlen=_OBSERVATIONS_PER_ENTITY))
            now = self.attributes.get(eid, _EMPTY)
            known = {key: now[key] for key in self._observed_keys.get(eid, ()) if key in now}
            ring.append(_Observation(
                self._obs_seq, self._clock.now(), _context_id(context), states, reported, fresh_state, changed, known,
            ))

    def _store(self, eid: str, state: object) -> str | None:
        """Cache a valid reported state and return it; an invalid one is ignored (``None``)."""
        if isinstance(state, str) and len(state) <= _MAX_STATE_LEN:
            self.states[eid] = state
            return state
        self.states.pop(eid, None)  # an invalid report is not a usable state: never keep a stale one
        return None

    def _set_available(self, available: bool) -> None:
        if not available:
            self._contexts.clear()
        if available == self.available:
            return
        self.available = available
        log.info("upstream available=%s", available)
        for listener in list(self._listeners):
            listener.upstream_availability(available)
