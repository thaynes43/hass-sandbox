"""Offline two-zone climate relay state machine for gateway tests (OP1222).

Test support, not production. Nothing imports it outside ``tests``; it calls no HA,
device or network, and its entities are synthetic. It models the two thermostats of
``home-assistant/cards/unifi-connect/bubble-cards/climate-control-popup.yaml``
(modes ``off``, ``heat``, ``cool``, ``auto``) as ``climate.synthetic_zone1`` and
``climate.synthetic_zone2``. The production gateway's ``ServiceCall`` model cannot
carry these payloads, so this is deliberately not wired into ``panel_gateway``.

``ClimateRelay(send)`` hands one fresh dict per accepted request to an injected,
trusted, synchronous ``send``::

    {"entity_id": "climate.synthetic_zoneN", "service": "set_hvac_mode",
     "data": {"hvac_mode": mode}}
    {"entity_id": ..., "service": "set_temperature", "data": {"temperature": t}}
    {"entity_id": ..., "service": "set_temperature",
     "data": {"target_temp_low": low, "target_temp_high": high}}

API::

    relay.observe(zone, reading, context=None) -> "confirmed" | "error" | None
    relay.request(action_id, args, context) -> "accepted" | "rejected" | "error"
    relay.expire(zone, context) -> "error" | None

A reading is exactly ``{"mode", "current"}`` for ``off``, plus ``"target"`` for
``heat``/``cool`` or ``"low"`` and ``"high"`` for ``auto``. Targets are integers in 55..85 with
``high - low >= 2``. The measured ``current`` can be fractional in -40..140.
Booleans are invalid. Any other reading, a missing one, or one for an unknown zone is invalid:
an invalid observation disables commands for that zone until a valid one arrives.

Action ids are ``zone{1,2}.mode`` with args exactly ``{"mode": m}`` (a different
mode) and ``zone{1,2}.set`` with exactly ``{"target": t}`` in heat/cool, or
``{"low": l, "high": h}`` in auto, moving one value by 1 and leaving any other
unchanged, inside the bounds and gap. ``off`` has no setpoint. ``context`` must be
a fresh 1..64 character ``[A-Za-z0-9_.:-]`` token: a context this relay has ever
accepted (or failed to send) is rejected. A request is ``rejected`` (nothing sent)
for any shape, type, value, context or no-change fault, a zone without a valid
reading, or a second request while one is pending in that zone. ``error`` means
``send`` raised while still pending. A completed observation stands even if
the callback then raises.

``accepted`` only means the call was handed to ``send``. A pending request ends:

    confirmed: observe in its zone carrying its context and a valid reading
               equal to the expected result (mode for ``mode``; mode and the
               requested setpoint or bounds for ``set``)
    error:     observe in its zone carrying its context with any other reading,
               any invalid reading in its zone (whatever its context), or
               ``expire(zone, context)`` with its context

Observations with no or another context update the zone's reading but never
confirm or fail a valid pending request.

Limits:

* ``confirmed`` means only that the trusted caller reported a matching
  observation with the right context. It is not evidence that Home Assistant or a
  thermostat did anything; nothing here was checked against real HA, and whether
  HA's state ``context.id`` matches the call context is an assumption.
* The relay has no clock. The caller owns the timeout and must call ``expire``.
* Uniqueness of contexts is checked only within one relay instance and only for
  contexts it accepted or failed to send; the caller must still supply unique ones.
* It never re-reads a value the call did not name (for example ``current``), does
  not model fan, humidity, presets, °C, device min/max or deadbands beyond the gap,
  and a matching change made by another screen with this context would confirm.
* ``send`` is trusted. It may call ``observe`` re-entrantly: the request is pending
  before ``send`` runs, so such an observation can resolve it before ``request``
  returns ``accepted``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeGuard

ZONES = (1, 2)
ENTITIES = {zone: f"climate.synthetic_zone{zone}" for zone in ZONES}
MODES = ("off", "heat", "cool", "auto")
ACTION_IDS = frozenset(
    f"zone{zone}.{kind}" for zone in ZONES for kind in ("mode", "set")
)
MIN_TARGET = 55
MAX_TARGET = 85
MIN_GAP = 2
MIN_CURRENT = -40
MAX_CURRENT = 140
CONTEXT_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
READING_KEYS = {
    "off": frozenset({"mode", "current"}),
    "heat": frozenset({"mode", "current", "target"}),
    "cool": frozenset({"mode", "current", "target"}),
    "auto": frozenset({"mode", "current", "low", "high"}),
}

RequestResult = Literal["accepted", "rejected", "error"]
Outcome = Literal["confirmed", "error"]
Call = dict[str, object]
Send = Callable[[Call], None]


@dataclass(frozen=True)
class Reading:
    mode: str
    current: float
    target: int | None = None
    low: int | None = None
    high: int | None = None


@dataclass(frozen=True)
class Pending:
    kind: str  # "mode" or "set"
    context: str
    mode: str
    target: int | None = None
    low: int | None = None
    high: int | None = None


def _is_int(value: object) -> TypeGuard[int]:
    return type(value) is int


def _in_range(value: object) -> TypeGuard[int]:
    return _is_int(value) and MIN_TARGET <= value <= MAX_TARGET


def _valid_zone(zone: object) -> bool:
    return _is_int(zone) and zone in ZONES


def _valid_context(context: object) -> bool:
    return isinstance(context, str) and CONTEXT_RE.fullmatch(context) is not None


def parse_reading(reading: object) -> Reading | None:
    """A strict synthetic reading, or ``None`` if anything about it is off."""
    if not isinstance(reading, dict):
        return None
    mode = reading.get("mode")
    if not isinstance(mode, str) or mode not in READING_KEYS:
        return None
    if set(reading) != READING_KEYS[mode]:
        return None
    current = reading["current"]
    if isinstance(current, bool) or not isinstance(current, (int, float)) or not MIN_CURRENT <= current <= MAX_CURRENT:
        return None
    if mode in ("heat", "cool"):
        target = reading["target"]
        if not _in_range(target):
            return None
        return Reading(mode, current, target=target)
    if mode == "auto":
        low, high = reading["low"], reading["high"]
        if not (_in_range(low) and _in_range(high)) or high - low < MIN_GAP:
            return None
        return Reading(mode, current, low=low, high=high)
    return Reading(mode, current)


class ClimateRelay:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._seen: dict[int, Reading | None] = {}
        self._pending: dict[int, Pending] = {}
        self._used: set[str] = set()

    def pending(self, zone: int) -> str | None:
        if not _valid_zone(zone):
            return None
        item = self._pending.get(zone)
        return item.kind if item else None

    def request(self, action_id: str, args: object, context: str) -> RequestResult:
        if not isinstance(action_id, str) or action_id not in ACTION_IDS:
            return "rejected"
        if not _valid_context(context) or context in self._used:
            return "rejected"
        name, kind = action_id.split(".")
        zone = int(name.removeprefix("zone"))
        seen = self._seen.get(zone)
        if seen is None or zone in self._pending or not isinstance(args, dict):
            return "rejected"
        planned = (
            self._plan_mode(seen, args, context)
            if kind == "mode"
            else self._plan_set(seen, args, context)
        )
        if planned is None:
            return "rejected"
        item, data = planned
        self._pending[zone] = item
        self._used.add(context)
        service = "set_hvac_mode" if kind == "mode" else "set_temperature"
        try:
            self._send({"entity_id": ENTITIES[zone], "service": service, "data": data})
        except Exception:  # noqa: BLE001 - a failed send ends a pending request
            if self._pending.get(zone) is item:
                del self._pending[zone]
                return "error"
            # A reentrant observation already gave this command its terminal result.
        return "accepted"

    def observe(
        self, zone: int, reading: object, context: str | None = None
    ) -> Outcome | None:
        if not _valid_zone(zone):
            return None
        seen = parse_reading(reading)
        self._seen[zone] = seen
        item = self._pending.get(zone)
        if item is None:
            return None
        if seen is None:
            outcome: Outcome | None = "error"
        elif context is None or context != item.context:
            outcome = None
        else:
            outcome = "confirmed" if self._matches(item, seen) else "error"
        if outcome is not None:
            del self._pending[zone]
        return outcome

    def expire(self, zone: int, context: str) -> Outcome | None:
        if not _valid_zone(zone) or not _valid_context(context):
            return None
        item = self._pending.get(zone)
        if item is None or item.context != context:
            return None
        del self._pending[zone]
        return "error"

    @staticmethod
    def _plan_mode(
        seen: Reading, args: dict[object, object], context: str
    ) -> tuple[Pending, dict[str, object]] | None:
        if set(args) != {"mode"}:
            return None
        mode = args["mode"]
        if not isinstance(mode, str) or mode not in MODES or mode == seen.mode:
            return None
        return Pending("mode", context, mode), {"hvac_mode": mode}

    @staticmethod
    def _plan_set(
        seen: Reading, args: dict[object, object], context: str
    ) -> tuple[Pending, dict[str, object]] | None:
        if seen.mode in ("heat", "cool"):
            if set(args) != {"target"}:
                return None
            target = args["target"]
            if not _in_range(target) or seen.target is None:
                return None
            if abs(target - seen.target) != 1:
                return None
            return Pending("set", context, seen.mode, target=target), {
                "temperature": target
            }
        if seen.mode == "auto":
            if set(args) != {"low", "high"}:
                return None
            low, high = args["low"], args["high"]
            if not (_in_range(low) and _in_range(high)):
                return None
            if seen.low is None or seen.high is None or high - low < MIN_GAP:
                return None
            if sorted((abs(low - seen.low), abs(high - seen.high))) != [0, 1]:
                return None
            return Pending("set", context, "auto", low=low, high=high), {
                "target_temp_low": low,
                "target_temp_high": high,
            }
        return None

    @staticmethod
    def _matches(item: Pending, seen: Reading) -> bool:
        if seen.mode != item.mode:
            return False
        if item.kind == "mode":
            return True
        if item.mode == "auto":
            return seen.low == item.low and seen.high == item.high
        return seen.target == item.target
