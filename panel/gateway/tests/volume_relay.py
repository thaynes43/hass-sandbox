"""Offline two-speaker volume relay state machine for gateway tests (OP1226).

Test support, not production. Nothing imports it outside ``tests``; it calls no HA,
device or network, and its entities are synthetic: ``media_player.synthetic_kitchen``
and ``media_player.synthetic_den``. The production gateway's ``ServiceCall`` model
cannot carry a numeric payload, so this is deliberately not wired into
``panel_gateway``. It follows the shape of ``tests/climate_relay.py``.

``VolumeRelay(send)`` hands one fresh dict per accepted request to an injected,
trusted, synchronous ``send``::

    {"entity_id": "media_player.synthetic_<speaker>", "service": "volume_set",
     "data": {"volume_level": level / 100}}

API::

    relay.observe(speaker, reading, context=None) -> "confirmed" | "error" | None
    relay.request(action_id, args, context) -> "accepted" | "rejected" | "error"
    relay.expire(speaker, context) -> "error" | None

``speaker`` is ``"kitchen"`` or ``"den"``. A reading is exactly
``{"state", "volume"}`` with ``state`` one of ``playing``, ``paused``, ``idle``,
``buffering`` and ``volume`` an ``int`` in 0..100 (booleans are invalid). Any other
reading, including a missing volume or an unknown state, is invalid. A speaker
whose last reading is invalid, missing or ``buffering`` accepts no command until a
settled (``playing``/``paused``/``idle``) valid reading arrives.

Action ids are ``kitchen.volume`` and ``den.volume`` with args exactly
``{"from": baseline, "level": n}``, where the baseline must match the latest reading.
The requested level is that reading plus or minus 5, clipped
to 0..100, and different from it (so at 100 only 95 is allowed, at 98 only 100 and
93). ``context`` must be a fresh 1..64 character ``[A-Za-z0-9_.:-]`` token: a
context this relay has ever accepted (or failed to send) is rejected. A request is
``rejected`` (nothing sent) for any shape, type, value, stale step, context or
no-change fault, a speaker without a settled reading, or a second request while
one is pending on that speaker. ``error`` means ``send`` raised (including a
transport timeout) while still pending. A completed observation stands even if
the callback then raises.

``accepted`` only means the call was handed to ``send``. A pending request ends:

    confirmed: observe on its speaker carrying its context and a settled valid
               reading whose volume equals the requested level
    error:     observe on its speaker carrying its context with a settled reading
               at any other volume, any invalid reading on its speaker (whatever
               its context), or ``expire(speaker, context)`` with its context

A ``buffering`` reading, or one with no or another context, updates the speaker's
reading but never confirms or fails a valid pending request.

Limits:

* ``confirmed`` means only that the trusted caller reported a matching
  observation with the right context. It is not evidence that Home Assistant or a
  speaker did anything; nothing here was checked against real HA, and whether
  HA's state ``context.id`` matches the call context is an assumption.
* The relay has no clock. The caller owns the timeout and must call ``expire``.
* Uniqueness of contexts is checked only within one relay instance and only for
  contexts it accepted or failed to send; the caller must still supply unique ones.
* Volume is modelled as whole percent. It does not model mute, groups, source,
  HA's float ``volume_level`` rounding or device volume steps, and a matching
  change made by another screen with this context would confirm.
* ``send`` is trusted. It may call ``observe`` re-entrantly: the request is pending
  before ``send`` runs, so such an observation can resolve it before ``request``
  returns ``accepted``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

SPEAKERS = ("kitchen", "den")
ENTITIES = {speaker: f"media_player.synthetic_{speaker}" for speaker in SPEAKERS}
ACTION_IDS = frozenset(f"{speaker}.volume" for speaker in SPEAKERS)
STATES = frozenset({"playing", "paused", "idle", "buffering"})
SETTLED = frozenset({"playing", "paused", "idle"})
STEP = 5
MIN_VOLUME = 0
MAX_VOLUME = 100
CONTEXT_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")

RequestResult = Literal["accepted", "rejected", "error"]
Outcome = Literal["confirmed", "error"]
Call = dict[str, object]
Send = Callable[[Call], None]


@dataclass(frozen=True)
class Reading:
    state: str
    volume: int

    @property
    def settled(self) -> bool:
        return self.state in SETTLED


@dataclass(frozen=True)
class Pending:
    context: str
    level: int


def _valid_speaker(speaker: object) -> bool:
    return isinstance(speaker, str) and speaker in SPEAKERS


def _valid_context(context: object) -> bool:
    return isinstance(context, str) and CONTEXT_RE.fullmatch(context) is not None


def _valid_volume(value: object) -> bool:
    return type(value) is int and MIN_VOLUME <= value <= MAX_VOLUME


def allowed_levels(volume: int) -> frozenset[int]:
    """The levels one step from ``volume``, clipped, excluding ``volume`` itself."""
    steps = {min(MAX_VOLUME, volume + STEP), max(MIN_VOLUME, volume - STEP)}
    return frozenset(steps - {volume})


def parse_reading(reading: object) -> Reading | None:
    """A strict synthetic reading, or ``None`` if anything about it is off."""
    if not isinstance(reading, dict) or set(reading) != {"state", "volume"}:
        return None
    state, volume = reading["state"], reading["volume"]
    if not isinstance(state, str) or state not in STATES:
        return None
    if not _valid_volume(volume):
        return None
    assert isinstance(volume, int)
    return Reading(state, volume)


class VolumeRelay:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._seen: dict[str, Reading | None] = {}
        self._pending: dict[str, Pending] = {}
        self._used: set[str] = set()

    def pending(self, speaker: str) -> int | None:
        item = self._pending.get(speaker) if _valid_speaker(speaker) else None
        return item.level if item else None

    def request(self, action_id: str, args: object, context: str) -> RequestResult:
        if not isinstance(action_id, str) or action_id not in ACTION_IDS:
            return "rejected"
        if not _valid_context(context) or context in self._used:
            return "rejected"
        speaker = action_id.removesuffix(".volume")
        seen = self._seen.get(speaker)
        if seen is None or not seen.settled or speaker in self._pending:
            return "rejected"
        if not isinstance(args, dict) or set(args) != {"from", "level"}:
            return "rejected"
        if not _valid_volume(args["from"]) or args["from"] != seen.volume:
            return "rejected"
        level = args["level"]
        if not _valid_volume(level) or level not in allowed_levels(seen.volume):
            return "rejected"
        assert isinstance(level, int)
        item = Pending(context, level)
        self._pending[speaker] = item
        self._used.add(context)
        call: Call = {
            "entity_id": ENTITIES[speaker],
            "service": "volume_set",
            "data": {"volume_level": level / 100},
        }
        try:
            self._send(call)
        except Exception:  # noqa: BLE001 - a failed send ends a pending request
            if self._pending.get(speaker) is item:
                del self._pending[speaker]
                return "error"
            # A reentrant observation already gave this command its terminal result.
        return "accepted"

    def observe(
        self, speaker: str, reading: object, context: str | None = None
    ) -> Outcome | None:
        if not _valid_speaker(speaker):
            return None
        seen = parse_reading(reading)
        self._seen[speaker] = seen
        item = self._pending.get(speaker)
        if item is None:
            return None
        outcome: Outcome | None
        if seen is None:
            outcome = "error"
        elif context is None or context != item.context or not seen.settled:
            outcome = None
        else:
            outcome = "confirmed" if seen.volume == item.level else "error"
        if outcome is not None:
            del self._pending[speaker]
        return outcome

    def expire(self, speaker: str, context: str) -> Outcome | None:
        if not _valid_speaker(speaker) or not _valid_context(context):
            return None
        item = self._pending.get(speaker)
        if item is None or item.context != context:
            return None
        del self._pending[speaker]
        return "error"
