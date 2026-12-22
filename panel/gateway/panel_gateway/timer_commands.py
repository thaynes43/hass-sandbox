"""Closed kitchen timer commands for the existing relay script (OP1411).

Isolated: nothing in the gateway imports this, no display is granted a timer action,
and ``ServiceCall`` cannot carry the relay's payload. This module decides and builds;
it never sends. The caller supplies each display's exact grants, HA's scoped cache and
the clock, and owns the connection. The only call it can describe is the one the
kitchen timer card makes, ``script.kitchen_timer_relay`` with::

    add     {"slot": N, "seconds": 60}    active or paused
    cancel  {"slot": N}                   active or paused
    stop    {"slot": N}                   ringing and not running

A request is ``timer{1,2,3}.{add,cancel,stop}`` with exactly ``{"episode": <token>}``.
The token names the reading the screen acted on. Any change to that run of the timer
(end, length, pause, a new ring) changes it, so a late tap is refused, not applied to
another timer. Both checks, at ``begin`` and at the single ``release`` just before
sending, require the originating display's current grants.

``observe`` confirms only on an observation the caller correlated to this call's HA
context, received after release and within the confirmation window. Another
screen's +1 min leaves the ticket pending until its deadline. Nothing is retried.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from panel_gateway.policy import (
    LAST_CHANGED_MARKER,
    Attributes,
    PolicyError,
    last_changed_seconds,
)

RELAY = ("script", "kitchen_timer_relay")
SLOTS = (1, 2, 3)
COMMANDS = ("add", "cancel", "stop")
ADD_SECONDS = 60
# The relay refuses to leave more than this on a timer (its ``max_seconds``).
MAX_LEFT = 12 * 3600
# A timer's total length grows with each +1 min, so it can pass ``MAX_LEFT``.
MAX_TOTAL = 7 * 24 * 3600
# The relay restarts the timer from whole seconds, so its new end is only near +60 s.
# Also the clock difference tolerated between HA and the gateway.
DRIFT = 5.0
# From ``begin``: covers the queue, the call and its confirmation.
DEADLINE = 10.0
# From release, within the overall deadline, matching the panel protocol.
CONFIRM_TIMEOUT = 3.0

State = Literal["idle", "active", "paused", "ringing"]
_PERMITS: Mapping[str, tuple[str, ...]] = {"active": ("add", "cancel"), "paused": ("add", "cancel"), "ringing": ("stop",)}
_ACTIONS = {f"timer{slot}.{command}": (slot, command) for slot in SLOTS for command in COMMANDS}
ACTION_IDS = frozenset(_ACTIONS)
_EPISODE = re.compile(r"[0-9a-f]{32}", re.ASCII)
_LENGTH = re.compile(r"(\d{1,3}):([0-5]\d):([0-5]\d)", re.ASCII)
_END = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:[0-5]\d)", re.ASCII)


@dataclass(frozen=True)
class TimerCall:
    """One relay call. Only the nine fixed combinations can be built."""

    slot: int
    command: str

    def __post_init__(self) -> None:
        if type(self.slot) is not int or self.slot not in SLOTS or type(self.command) is not str or self.command not in COMMANDS:
            raise PolicyError("timer_call")

    def service_data(self) -> dict[str, str]:
        payload = {"slot": self.slot}
        if self.command == "add":
            payload["seconds"] = ADD_SECONDS
        return {"command": self.command, "payload": json.dumps(payload, separators=(",", ":"))}


@dataclass(frozen=True)
class TimerReading:
    state: State
    episode: str
    total: int = 0  # the timer's length in seconds, while active or paused
    ends: float = 0.0  # epoch seconds, while active
    remaining: int = 0  # while paused

    def left(self, now: float) -> float:
        return self.ends - now if self.state == "active" else float(self.remaining)


@dataclass(frozen=True, eq=False)
class Ticket:
    """One admitted command. Compared by identity: a copy or an old ticket is never current."""

    call: TimerCall
    before: TimerReading
    deadline: float


@dataclass
class _Pending:
    ticket: Ticket
    released_at: float | None = None

    def expires_at(self) -> float:
        if self.released_at is None:
            return self.ticket.deadline
        return min(self.ticket.deadline, self.released_at + CONFIRM_TIMEOUT)


def entities(slot: int) -> tuple[str, str]:
    """The slot's timer and ringing indicator."""
    if type(slot) is not int or slot not in SLOTS:
        raise PolicyError("timer_slot")
    return f"timer.kitchen_timer_{slot}", f"input_boolean.kitchen_timer_{slot}_ringing"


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


def read_slot(slot: int, states: Mapping[str, str], attributes: Attributes) -> TimerReading | None:
    """The slot as HA reports it, or ``None`` when any part it rests on is missing or malformed.

    A running timer outranks its indicator, as on the card: a ring left on beside a
    timer that was just extended is not something to stop.
    """
    timer, indicator = entities(slot)
    state, ring = states.get(timer), states.get(indicator)
    if ring not in ("on", "off"):
        return None
    attrs = attributes.get(timer, {})

    def reading(name: State, *facts: object, **fields: float) -> TimerReading:
        digest = hashlib.sha256(json.dumps([slot, name, *facts]).encode()).hexdigest()[:32]
        return TimerReading(name, digest, **fields)  # type: ignore[arg-type]

    if state in ("active", "paused"):
        total = _length(attrs.get("duration"))
        if total is None:
            return None
        if state == "active":
            ends = _end(attrs.get("finishes_at"))
            return None if ends is None else reading("active", total, ends, total=total, ends=ends)
        remaining = _length(attrs.get("remaining"))
        if remaining is None or remaining > total:
            return None
        return reading("paused", total, remaining, total=total, remaining=remaining)
    if state != "idle":
        return None
    if ring == "off":
        return reading("idle")
    # Without the time it began, this ring cannot be told from the slot's next one.
    since = last_changed_seconds(attributes.get(indicator, {}).get(LAST_CHANGED_MARKER))
    return None if since is None else reading("ringing", since)


def _permitted(reading: TimerReading | None, now: float) -> tuple[str, ...]:
    if reading is None:
        return ()
    commands = _PERMITS.get(reading.state, ())
    if reading.state in ("active", "paused"):
        left = reading.left(now)
        # Past its end, HA has not said yet that it rang. ``add`` would then start a new timer.
        if left <= 0 or left > reading.total + DRIFT:
            return ()
        if left + ADD_SECONDS > MAX_LEFT:
            return tuple(command for command in commands if command != "add")
    return commands


def _granted(grants: frozenset[str], slot: int, command: str) -> bool:
    # A malformed string in place of the set would give substring membership.
    return isinstance(grants, frozenset) and f"timer{slot}.{command}" in grants


class TimerCommands:
    """The three slots of one HA connection, shared by every display that may act on them.

    A slot takes one command at a time, whichever display sent it. The other slots are
    independent. ``now`` is always epoch seconds.
    """

    def __init__(self) -> None:
        self._seen: dict[int, TimerReading | None] = {}
        self._pending: dict[int, _Pending] = {}

    def update(self, states: Mapping[str, str], attributes: Attributes) -> None:
        """Replaces every reading from HA's scoped cache."""
        self._seen = {slot: read_slot(slot, states, attributes) for slot in SLOTS}

    def disconnect(self) -> None:
        """Forgets every reading and command. Nothing on a later connection proves an earlier call."""
        self._seen.clear()
        self._pending.clear()

    def episode(self, slot: int) -> str | None:
        reading = self._seen.get(slot)
        return reading.episode if reading else None

    def offered(self, grants: frozenset[str], slot: int, now: float) -> tuple[str, ...]:
        """The commands this display could send now: what a screen may show as enabled."""
        if self._active(slot, now) is not None:
            return ()
        return tuple(c for c in _permitted(self._seen.get(slot), now) if _granted(grants, slot, c))

    def begin(self, grants: frozenset[str], action_id: object, args: object, now: float) -> Ticket:
        """Admits one command and reserves its slot, or raises ``PolicyError``."""
        target = _ACTIONS.get(action_id) if isinstance(action_id, str) else None
        if target is None or not _granted(grants, *target):
            raise PolicyError("action_not_allowed")
        if type(args) is not dict or set(args) != {"episode"}:
            raise PolicyError("args_shape")
        episode = args["episode"]
        if type(episode) is not str or not _EPISODE.fullmatch(episode):
            raise PolicyError("args_type")
        slot, command = target
        if self._active(slot, now) is not None:
            raise PolicyError("target_pending")
        ticket = Ticket(TimerCall(slot, command), self._current(slot, command, episode, now), now + DEADLINE)
        self._pending[slot] = _Pending(ticket)
        return ticket

    def release(self, ticket: Ticket, now: float, *, grants: frozenset[str]) -> TimerCall:
        """Return the call once. A duplicate release must leave the original awaiting confirmation."""
        call = ticket.call
        pending = self._active(call.slot, now)
        if pending is None or pending.ticket is not ticket:
            raise PolicyError("timer_expired")
        if pending.released_at is not None:
            raise PolicyError("timer_released")
        try:
            if not _granted(grants, call.slot, call.command):
                raise PolicyError("action_not_allowed")
            self._current(call.slot, call.command, ticket.before.episode, now)
        except PolicyError:
            self.finish(ticket)
            raise
        pending.released_at = now
        return call

    def observe(self, ticket: Ticket, states: Mapping[str, str], attributes: Attributes, *, correlated: bool, now: float) -> bool:
        """True, once, when an observation carrying this call's own HA context shows its result.

        ``states`` and ``attributes`` are the slot's whole reading at that observation. HA's
        events carry only what changed, so one event's attributes alone never confirm an add.
        """
        pending = self._active(ticket.call.slot, now)
        if pending is None or pending.ticket is not ticket or correlated is not True:
            return False
        if pending.released_at is None or now < pending.released_at:
            return False
        after = read_slot(ticket.call.slot, states, attributes)
        if after is None or not _achieved(ticket, after):
            return False
        self.finish(ticket)
        return True

    def finish(self, ticket: Ticket) -> None:
        """Frees the slot after a failure or timeout. An old ticket never frees a newer one."""
        pending = self._pending.get(ticket.call.slot)
        if pending is not None and pending.ticket is ticket:
            del self._pending[ticket.call.slot]

    def _active(self, slot: int, now: float) -> _Pending | None:
        pending = self._pending.get(slot)
        if pending is None or now < pending.expires_at():
            return pending
        del self._pending[slot]
        return None

    def _current(self, slot: int, command: str, episode: str, now: float) -> TimerReading:
        reading = self._seen.get(slot)
        if reading is None:
            raise PolicyError("target_unavailable")
        if reading.episode != episode:
            raise PolicyError("timer_stale")
        if command not in _permitted(reading, now):
            raise PolicyError("target_ineligible")
        return reading


def _achieved(ticket: Ticket, after: TimerReading) -> bool:
    before = ticket.before
    if ticket.call.command != "add":
        return after.state == "idle"
    # A paused timer runs for a moment inside the relay: only paused again is the result.
    if after.state != before.state or after.total != before.total + ADD_SECONDS:
        return False
    moved = after.ends - before.ends if after.state == "active" else after.remaining - before.remaining
    return abs(moved - ADD_SECONDS) <= DRIFT
