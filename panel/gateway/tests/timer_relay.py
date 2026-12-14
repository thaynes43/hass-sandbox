"""Offline kitchen-timer relay state machine for gateway tests (OP1207).

Test support, not production. Nothing imports it outside ``tests``; it calls no HA,
device or network. It reproduces the exact relay call the kitchen timer card makes
(``home-assistant/cards/unifi-connect/kitchen-timer/kitchen-timer-card.js``
``_callRelay``), which is ``script.kitchen_timer_relay`` with::

    {"command": "add" | "cancel" | "stop", "payload": JSON.stringify(payload)}
    add:    payload {"slot": N, "seconds": 60}
    cancel: payload {"slot": N}
    stop:   payload {"slot": N}

``TimerRelay(send)`` hands that dict to an injected, trusted, synchronous ``send``.
The production gateway's ``ServiceCall`` model cannot carry this payload, so this
is deliberately not wired into ``panel_gateway``.

API::

    relay.request(action_id, args) -> "accepted" | "rejected" | "error"
    relay.observe(slot, state, episode, seconds) -> "confirmed" | "error" | None
    relay.expire(slot) -> "error" | None

Action ids are ``timer{1,2,3}.{add,cancel,stop}``; ``args`` is exactly
``{"episode": <id>}``, where the episode is a bounded opaque run id (``run1``)
that must equal the slot's last observed episode. A request is ``rejected``
(nothing sent) for an unknown id, bad args, a stale episode, a slot never or
invalidly observed, a state that does not permit the action (``active`` or
``paused`` permit add and cancel, ``ringing`` permits stop; ``idle`` permits
nothing), or a second action while one is pending in that slot. ``error`` means
``send`` raised; nothing stays pending.

``accepted`` only means the call was handed to ``send``. A pending action ends
only on a later ``observe`` in the same slot:

    add     confirmed: same episode, active or paused, seconds == before + 60
            a paused timer must return to paused before confirmation
    cancel  confirmed: same episode, idle
    stop    confirmed: same episode, idle
    error:  another episode, an invalid or malformed observation, or a state
            the action cannot lead to (add -> idle or ringing; cancel -> ringing;
            stop -> active or paused)

Anything else (for example an add observed before its duration changes) leaves it
pending, and ``observe`` returns ``None``. ``seconds`` is the timer's total duration.

Limits:

* ``confirmed`` means only that the trusted caller reported a matching
  observation. It is not evidence that Home Assistant, the relay script or a timer
  did anything, and nothing here was checked against real HA.
* The relay has no clock. The caller owns the timeout: it must call
  ``expire(slot)`` for the pending action it timed, and it must correlate that
  timer to the request itself, because ``expire`` drops whatever is pending in
  the slot.
* Observations carry no call context, so a matching change made by another screen
  (the same +60 s, or a cancel) confirms this relay's action too.
* ``send`` is trusted. It may call ``observe`` re-entrantly: the action is pending
  before ``send`` runs, so such an observation can confirm it before ``request``
  returns ``accepted``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

SLOTS = (1, 2, 3)
COMMANDS = ("add", "cancel", "stop")
ACTION_IDS = frozenset(
    f"timer{slot}.{command}" for slot in SLOTS for command in COMMANDS
)
ADD_SECONDS = 60
MAX_SECONDS = 7 * 24 * 3600
EPISODE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
STATES = frozenset({"idle", "active", "paused", "ringing"})
PERMITS: Mapping[str, frozenset[str]] = {
    "active": frozenset({"add", "cancel"}),
    "paused": frozenset({"add", "cancel"}),
    "ringing": frozenset({"stop"}),
    "idle": frozenset(),
}
# States a pending action can still reach its outcome from, without being contradicted.
STILL_PENDING: Mapping[str, frozenset[str]] = {
    "add": frozenset({"active", "paused"}),
    "cancel": frozenset({"active", "paused"}),
    "stop": frozenset({"ringing"}),
}

RequestResult = Literal["accepted", "rejected", "error"]
Outcome = Literal["confirmed", "error"]
Send = Callable[[dict[str, str]], None]


@dataclass(frozen=True)
class Snapshot:
    state: str  # one of STATES, or "invalid"
    episode: str
    seconds: int


@dataclass(frozen=True)
class Pending:
    command: str
    initial_state: str
    episode: str
    seconds: int


def relay_call(command: str, slot: int) -> dict[str, str]:
    """The card's exact relay data: ``JSON.stringify`` has no spaces."""
    payload: dict[str, int] = {"slot": slot}
    if command == "add":
        payload["seconds"] = ADD_SECONDS
    return {"command": command, "payload": json.dumps(payload, separators=(",", ":"))}


def _valid_episode(value: object) -> bool:
    return isinstance(value, str) and EPISODE_RE.fullmatch(value) is not None


def _valid_seconds(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_SECONDS


class TimerRelay:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._seen: dict[int, Snapshot] = {}
        self._pending: dict[int, Pending] = {}

    def pending(self, slot: int) -> str | None:
        if type(slot) is not int or slot not in SLOTS:
            return None
        item = self._pending.get(slot)
        return item.command if item else None

    def request(self, action_id: str, args: object) -> RequestResult:
        if not isinstance(action_id, str) or action_id not in ACTION_IDS:
            return "rejected"
        if not isinstance(args, dict) or set(args) != {"episode"}:
            return "rejected"
        episode = args["episode"]
        if not _valid_episode(episode):
            return "rejected"
        name, command = action_id.split(".")
        slot = int(name.removeprefix("timer"))
        seen = self._seen.get(slot)
        if seen is None or slot in self._pending or seen.episode != episode:
            return "rejected"
        if command not in PERMITS.get(seen.state, frozenset()):
            return "rejected"
        if command == "add" and seen.seconds > MAX_SECONDS - ADD_SECONDS:
            return "rejected"
        item = Pending(command, seen.state, episode, seen.seconds)
        self._pending[slot] = item
        try:
            self._send(relay_call(command, slot))
        except Exception:  # noqa: BLE001 - any send failure is a terminal "error"
            if self._pending.get(slot) is item:
                del self._pending[slot]
            return "error"
        return "accepted"

    def observe(
        self, slot: int, state: str, episode: str, seconds: int
    ) -> Outcome | None:
        if type(slot) is not int or slot not in SLOTS:
            return None
        valid = isinstance(state, str) and state in STATES and _valid_episode(episode) and _valid_seconds(seconds)
        seen = (
            Snapshot(state, episode, seconds) if valid else Snapshot("invalid", "", 0)
        )
        self._seen[slot] = seen
        item = self._pending.get(slot)
        if item is None:
            return None
        outcome = self._judge(item, seen)
        if outcome is not None:
            del self._pending[slot]
        return outcome

    def expire(self, slot: int) -> Outcome | None:
        if type(slot) is not int or slot not in SLOTS:
            return None
        if self._pending.pop(slot, None) is None:
            return None
        return "error"

    @staticmethod
    def _judge(item: Pending, seen: Snapshot) -> Outcome | None:
        if seen.state == "invalid" or seen.episode != item.episode:
            return "error"
        if item.command == "add":
            if (
                seen.state in STILL_PENDING["add"]
                and (item.initial_state != "paused" or seen.state == "paused")
                and seen.seconds == item.seconds + ADD_SECONDS
            ):
                return "confirmed"
        elif seen.state == "idle":
            return "confirmed"
        if seen.state in STILL_PENDING[item.command]:
            return None
        return "error"
