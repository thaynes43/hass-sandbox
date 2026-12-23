"""Kitchen timer actions for one approved display: +1 min, two-tap cancel and stop ringing.

The only call is the one the deployed kitchen timer card makes,
``script.kitchen_timer_relay`` with ``{"command": ..., "payload": "<json>"}``::

    add     {"slot": N, "seconds": 60}    active or paused
    cancel  {"slot": N}                   active or paused
    stop    {"slot": N}                   ringing and not running

Requests are exactly ``{"op": "read"}`` or ``{"op": add|cancel|stop, "slot": 1..3,
"episode": <token>}``. The token names the run of the timer the screen acted on. It is
compared with HA's current reading immediately before the call, with nothing awaited in
between, so a late tap is refused rather than applied to another timer.

An acknowledged call proves nothing: the reply says ``confirmed`` only once HA's own
state shows the result. Nothing is ever sent twice.

``ctx.states`` and ``ctx.attributes`` must give the gateway's cache as it is at each access.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from panel_gateway.policy import LAST_CHANGED_MARKER, last_changed_seconds

SLOTS = (1, 2, 3)
RELAY = ("script", "kitchen_timer_relay")
ADD_SECONDS = 60
# The relay refuses to leave more than this on a timer (its ``max_seconds``).
MAX_LEFT = 12 * 3600
# A timer's total length grows with each +1 min, so it can pass ``MAX_LEFT``.
MAX_TOTAL = 7 * 24 * 3600
# The relay works in whole seconds, so its new end is only near +60 s.
DRIFT = 5.0
# How long HA's state may trail the relay's acknowledgement: at most 3 s, counted in
# checks so that it ends whatever the clock does.
CHECKS = 30
CHECK_SECONDS = 0.1

SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
# The relay takes a slot number in its payload, never a target.
TARGETS: frozenset[str] = frozenset()
FIELDS: dict[str, frozenset[str]] = {
    f"timer.kitchen_timer_{slot}": frozenset({"duration", "finishes_at", "remaining"}) for slot in SLOTS
}

State = Literal["idle", "active", "paused", "ringing"]
_PERMITS: Mapping[State, tuple[str, ...]] = {
    "idle": (), "active": ("add", "cancel"), "paused": ("add", "cancel"), "ringing": ("stop",),
}
_EPISODE = re.compile(r"[0-9a-f]{32}", re.ASCII)
_LENGTH = re.compile(r"(\d{1,3}):([0-5]\d):([0-5]\d)", re.ASCII)
_END = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:[0-5]\d)", re.ASCII)


class CardContext(Protocol):
    """What this module uses of ``panel_gateway.card_context.CardContext``."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Reading:
    state: State
    episode: str
    total: int = 0  # the timer's length in seconds, while active or paused
    ends: float = 0.0  # epoch seconds, while active
    remaining: int = 0  # while paused


def _length(raw: object) -> int | None:
    match = _LENGTH.fullmatch(raw) if isinstance(raw, str) else None
    if match is None:
        return None
    hours, minutes, seconds = map(int, match.groups())
    total = hours * 3600 + minutes * 60 + seconds
    return total if 0 < total <= MAX_TOTAL else None


def _end(raw: object) -> float | None:
    if not isinstance(raw, str) or not _END.fullmatch(raw):
        return None
    try:
        return datetime.fromisoformat(raw).timestamp()
    except (ValueError, OverflowError):
        return None


def _episode(slot: int, state: State, *facts: object) -> str:
    return hashlib.sha256(json.dumps([slot, state, *facts]).encode()).hexdigest()[:32]


def read_slot(ctx: CardContext, slot: int) -> Reading | None:
    """The slot as HA reports it, or ``None`` when it is not mapped or any part is unusable.

    A running timer outranks its indicator, as on the deployed card: a ring left on
    beside a timer that was just extended is not something to stop.
    """
    timer, indicator = f"timer.kitchen_timer_{slot}", f"input_boolean.kitchen_timer_{slot}_ringing"
    if timer not in ctx.entities or indicator not in ctx.entities:
        return None
    states, attributes = ctx.states, ctx.attributes
    state, ring = states.get(timer), states.get(indicator)
    if ring not in ("on", "off"):
        return None
    attrs = attributes.get(timer, {})
    if state == "active":
        total, ends = _length(attrs.get("duration")), _end(attrs.get("finishes_at"))
        if total is None or ends is None:
            return None
        return Reading("active", _episode(slot, "active", total, ends), total, ends=ends)
    if state == "paused":
        total, remaining = _length(attrs.get("duration")), _length(attrs.get("remaining"))
        if total is None or remaining is None or remaining > total:
            return None
        return Reading("paused", _episode(slot, "paused", total, remaining), total, remaining=remaining)
    if state != "idle":
        return None
    if ring == "off":
        return Reading("idle", _episode(slot, "idle"))
    # Even two identically named rings of the same length need distinct tickets.
    # Keep HA's full precision after validating its timestamp. The ordinary display
    # still shows a ring without a timestamp, but no Stop is offered for it.
    since = attributes.get(indicator, {}).get(LAST_CHANGED_MARKER)
    if last_changed_seconds(since) is None:
        return None
    name = states.get(f"input_text.kitchen_timer_{slot}_name")
    return Reading("ringing", _episode(slot, "ringing", since, name, _length(attrs.get("duration"))))


def permitted(reading: Reading | None, now: float) -> tuple[str, ...]:
    if reading is None:
        return ()
    commands = _PERMITS[reading.state]
    if reading.state in ("active", "paused"):
        left = reading.ends - now if reading.state == "active" else float(reading.remaining)
        # Past its end, HA has not said yet that it rang. ``add`` would then start a new timer.
        if left <= 0 or left > reading.total + DRIFT:
            return ()
        if left + ADD_SECONDS > MAX_LEFT:
            return tuple(command for command in commands if command != "add")
    return commands


def _snapshot(ctx: CardContext) -> dict[str, Any]:
    slots = []
    for slot in SLOTS:
        reading = read_slot(ctx, slot)
        slots.append({
            "slot": slot,
            "state": reading.state if reading else None,
            "episode": reading.episode if reading else None,
            "actions": list(permitted(reading, ctx.now)),
        })
    return {"slots": slots}


def _service_data(command: str, slot: int) -> dict[str, Any]:
    payload = {"slot": slot}
    if command == "add":
        payload["seconds"] = ADD_SECONDS
    return {"command": command, "payload": json.dumps(payload, separators=(",", ":"))}


def _achieved(command: str, before: Reading, after: Reading | None) -> bool:
    if after is None:
        return False
    if command != "add":
        return after.state == "idle"
    # A paused timer runs for a moment inside the relay: only paused again is the result.
    if after.state != before.state or after.total != before.total + ADD_SECONDS:
        return False
    moved = after.ends - before.ends if after.state == "active" else after.remaining - before.remaining
    return abs(moved - ADD_SECONDS) <= DRIFT


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    """Answers one request, or raises ``ValueError`` with one of the fixed codes."""
    if type(body) is not dict:
        raise ValueError("rejected")
    op = body.get("op")
    if type(op) is not str:
        raise ValueError("rejected")
    if op == "read":
        if set(body) != {"op"}:
            raise ValueError("rejected")
        if not ctx.valid():
            raise ValueError("unavailable")
        return _snapshot(ctx)
    slot, episode = body.get("slot"), body.get("episode")
    if (
        op not in ("add", "cancel", "stop")
        or set(body) != {"op", "slot", "episode"}
        or type(slot) is not int
        or slot not in SLOTS
        or type(episode) is not str
        or not _EPISODE.fullmatch(episode)
    ):
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    before = read_slot(ctx, slot)
    if before is None:
        raise ValueError("unavailable")
    if before.episode != episode or op not in permitted(before, ctx.now):
        raise ValueError("conflict")
    try:
        await ctx.call(*RELAY, None, _service_data(op, slot))
    except ValueError as error:
        # Only "rejected" is certain to be from before sending. HA also answers a relay that
        # failed part way with an error, so nothing else may read as "did not happen".
        raise ValueError("rejected" if str(error) == "rejected" else "unconfirmed") from None
    for check in range(CHECKS + 1):
        if not ctx.valid():
            break
        if _achieved(op, before, read_slot(ctx, slot)):
            return {"confirmed": True, **_snapshot(ctx)}
        if check < CHECKS:
            await asyncio.sleep(CHECK_SECONDS)
    raise ValueError("unconfirmed")
