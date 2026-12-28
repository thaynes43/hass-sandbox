"""Health check actions for one approved display: check again, mute paging and clear the history.

The only call is the one the deployed health card makes, ``script.health_check_relay``
with ``{"command": ..., "payload": "<json>"}``::

    force_recheck        {}
    clear_alert_history  {}
    mute_checker         {"checker_id": ID, "duration_s": 86400 or 604800, or left out for no end}
    unmute_checker       {"checker_id": ID}

Requests are exactly ``{"op": "read"}``, ``{"op": "recheck"}``, ``{"op": "clear"}``,
``{"op": "mute", "checker": LABEL, "days": 1, 7 or 0}`` or ``{"op": "unmute", "checker": LABEL}``.
The label is the public one of a row on the screen. It is turned into the controller's ID here,
and only for a checker in the list the controller publishes now.

``for_home(repair=True)`` adds what the deployed card offers for a checker that can be
repaired. It is a switch of its own because a repair cuts the power of real equipment::

    start_repair          {"checker_id": ID}
    cancel_repair         {"checker_id": ID}
    update_repair_config  {"checker_id": ID, "auto_repair_enabled": bool, "auto_repair_delay_min": int}

``{"op": "repair", "checker": LABEL, "last": STAMP or null}`` names the last attempt the
screen shows. A tap is good for that state only: once the controller has published a newer
attempt, a copy of the request is refused. So is a second one before it has, unless the
controller's heartbeat proves that the first one was lost.
``{"op": "cancel", "checker": LABEL}`` needs a pending repair. When the repair started first, the
reply is ``{"confirmed": false, "started": true}``.
``{"op": "auto", "checker": LABEL, "on": bool, "delay": int, "asked": bool}`` needs a delay inside
the published limits. The controller counts an outage from its start, also while auto-repair is
off. So for a checker that is failing now, turning it on or making its delay shorter can cut the
power at the next check, with no countdown. ``asked`` says that the display put that question to
the person, and without it such a request is refused.

An acknowledged call only means that Home Assistant passed the command on. The reply says
``confirmed`` once the controller's own publication shows the result. Nothing is ever sent
twice, and nothing is sent while AppDaemon's heartbeat is late, because nobody would answer.
"""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable, Mapping
from datetime import datetime
from types import ModuleType
from typing import Any, Protocol

from panel_gateway.checker_rows import (
    _CHECKERS,
    _HOME_ZONE,
    ATTRIBUTE,
    PUBLISHED,
    PUBLISHER,
    Repair,
    _stamp,
    repair_state,
    wall_seconds,
)

RELAY = ("script", "health_check_relay")
SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
# The relay takes a checker ID in its payload, never a target.
TARGETS: frozenset[str] = frozenset()
FIELDS: dict[str, frozenset[str]] = {PUBLISHER: frozenset({ATTRIBUTE})}
# Reading what this display may do sends nothing. A wall opens Health while another one's tap still waits.
SHARED = frozenset({"read"})
HEARTBEAT = "input_datetime.appdaemon_heartbeat"
# The screen calls it late, and empties every row, at the same age.
HEARTBEAT_LATE = 180.0
# How far the controller's clock may be from this one when it dates the end of a mute.
DRIFT = 120.0
# How long the publication may trail the relay's acknowledgement: at most 8 s, counted in
# checks so that it ends whatever the clock does. The first checker to finish a new round
# has to ping its devices first.
CHECKS = 80
CHECK_SECONDS = 0.1

_IDS = {label: checker_id for checker_id, label, _ in _CHECKERS}
_SPANS = {0: None, 1: 86_400, 7: 604_800}
# What the second tap names. A checker without a line here is never repaired from the panel.
REPAIRS = {
    "zwave": "restart the Z-Wave radio",
    "printer": "power-cycle the printer",
    "movie_room_sonos": "power-cycle the Movie Room Sonos",
    "pve04": "power-cycle the pve04 server",
    "fans": "power-cycle the fans that are down",
    "shade_gateway": "power-cycle the shade gateway",
    "spa": "power-cycle the hot tub controller",
    "protect": "reload UniFi Protect",
}
# A start that was sent holds its checker until the controller reports the attempt, or until the
# controller's heartbeat is this much newer. Then it was there after the start and did not get it.
# A second start would be harmless too: every checker ignores it while its repair runs.
HEARD_SECONDS = 15.0
_FIELDS = {
    "read": {"op"}, "recheck": {"op"}, "clear": {"op"},
    "mute": {"op", "checker", "days"}, "unmute": {"op", "checker"},
}
_REPAIR_FIELDS = {
    "repair": {"op", "checker", "last"}, "cancel": {"op", "checker"}, "auto": {"op", "checker", "on", "delay", "asked"},
}
Report = Mapping[str, Mapping[str, Any]]


class CardContext(Protocol):
    """What this module uses of ``panel_gateway.card_context.CardContext``."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


def _wall(now: float) -> str:
    """The time as the controller writes it: the home's own, to the second."""
    return datetime.fromtimestamp(now, _HOME_ZONE).replace(tzinfo=None).isoformat(timespec="seconds")


def _beat(ctx: CardContext) -> float:
    """When the controller last said that it is there."""
    beat = ctx.states.get(HEARTBEAT)
    stamp = _stamp(beat.replace(" ", "T")) if type(beat) is str else None
    return -math.inf if stamp is None else wall_seconds(stamp)


def _report(ctx: CardContext) -> Report:
    """The known checkers as published now, or ``unavailable`` when nobody would act on a command."""
    if not ctx.valid():
        raise ValueError("unavailable")
    if not abs(ctx.now - _beat(ctx)) <= HEARTBEAT_LATE or ctx.states.get(PUBLISHER) not in PUBLISHED:
        raise ValueError("unavailable")
    raw = ctx.attributes.get(PUBLISHER, {}).get(ATTRIBUTE)
    rows = raw if isinstance(raw, Mapping) else {}
    report = {checker_id: rows[checker_id] for checker_id, _, _ in _CHECKERS if isinstance(rows.get(checker_id), Mapping)}
    if not report:
        raise ValueError("unavailable")
    return report


def _checked(report: Report) -> dict[str, str]:
    return {name: stamp for name, row in report.items() if (stamp := _stamp(row.get("last_check")))}


def _alerts(report: Report) -> set[tuple[str, str]]:
    """Every listed alert. The controller keeps 50 for a checker."""
    found = set()
    for name, row in report.items():
        history = row.get("alert_history")
        for alert in history[:50] if isinstance(history, list) else ():
            found.add((name, json.dumps(alert, sort_keys=True)))
    return found


def _muted(report: Report, checker_id: str, now: float, span: int | None) -> bool:
    """Muted until the end that was asked for."""
    row = report.get(checker_id, {})
    if row.get("muted") is not True:
        return False
    if span is None:
        return row.get("muted_until") is None
    until = _stamp(row.get("muted_until"))
    return until is not None and abs(wall_seconds(until) - now - span) <= DRIFT


async def _send(ctx: CardContext, command: str, payload: dict[str, Any], done: Callable[[Report], bool]) -> None:
    try:
        await ctx.call(*RELAY, None, {"command": command, "payload": json.dumps(payload, separators=(",", ":"))})
    except ValueError as error:
        # Only "rejected" is certain to be from before sending.
        raise ValueError("rejected" if str(error) == "rejected" else "unconfirmed") from None
    for check in range(CHECKS + 1):
        try:
            if done(_report(ctx)):
                return
        except ValueError:
            # The publication is replaced as a whole and may be missing for a moment.
            if not ctx.valid():
                break
        if check < CHECKS:
            await asyncio.sleep(CHECK_SECONDS)
    raise ValueError("unconfirmed")


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    """Answers one request, or raises ``ValueError`` with one of the fixed codes."""
    op = body.get("op") if type(body) is dict else None
    if type(op) is not str or op not in _FIELDS or body.keys() != _FIELDS[op]:
        raise ValueError("rejected")
    checker_id = ""
    if "checker" in _FIELDS[op]:
        label = body["checker"]
        if type(label) is not str or label not in _IDS:
            raise ValueError("rejected")
        checker_id = _IDS[label]
    if op == "mute" and (type(body["days"]) is not int or body["days"] not in _SPANS):
        raise ValueError("rejected")

    before = _report(ctx)
    if op == "read":
        return {"actions": ["recheck", "clear", "mute", "unmute"]}
    now = ctx.now
    if op == "recheck":
        asked, old = _wall(now), _checked(before)
        await _send(ctx, "force_recheck", {}, lambda report: any(
            stamp >= asked and stamp != old.get(name) for name, stamp in _checked(report).items()
        ))
        # The screen counts the rest of the round in the rows themselves.
        return {"confirmed": True, "asked": asked}
    if op == "clear":
        listed = _alerts(before)
        if not listed:
            raise ValueError("conflict")
        # A new alert can arrive with the cleared list. Only the old ones have to be gone.
        await _send(ctx, "clear_alert_history", {}, lambda report: not listed & _alerts(report))
        return {"confirmed": True}

    row = before.get(checker_id)
    if row is None or type(row.get("muted")) is not bool:
        raise ValueError("unavailable")
    # A second tap, or a tap on an old screen, finds the work done and sends nothing.
    if row["muted"] is (op == "mute"):
        raise ValueError("conflict")
    if op == "unmute":
        await _send(ctx, "unmute_checker", {"checker_id": checker_id},
                    lambda report: report.get(checker_id, {}).get("muted") is False)
        return {"confirmed": True}
    span = _SPANS[body["days"]]
    payload: dict[str, Any] = {"checker_id": checker_id}
    if span is not None:
        payload["duration_s"] = span
    await _send(ctx, "mute_checker", payload, lambda report: _muted(report, checker_id, now, span))
    return {"confirmed": True}


async def _repair(ctx: CardContext, body: dict[str, Any], spent: dict[str, tuple[str | None, float]]) -> dict[str, Any]:
    op, label = body["op"], body["checker"]
    if body.keys() != _REPAIR_FIELDS[op] or type(label) is not str or _IDS.get(label) not in REPAIRS:
        raise ValueError("rejected")
    checker_id = _IDS[label]
    last = body.get("last")
    if op == "repair" and last is not None and (type(last) is not str or _stamp(last) != last):
        raise ValueError("rejected")
    if op == "auto" and not (type(body["on"]) is type(body["asked"]) is bool and type(body["delay"]) is int):
        raise ValueError("rejected")

    def published(report: Report) -> Repair | None:
        return repair_state(report.get(checker_id))

    before = _report(ctx)
    now = published(before)
    if now is None:
        raise ValueError("unavailable")
    if op == "cancel":
        then = now
        if now.status == "pending":
            def settled(report: Report) -> bool:
                nonlocal then
                then = published(report) or then
                return then.status != "pending" or then.last != now.last

            await _send(ctx, "cancel_repair", {"checker_id": checker_id}, settled)
        elif now.status != "in_progress":
            raise ValueError("conflict")
        # A repair that is over by now has still left its attempt.
        started = then.status == "in_progress" or then.last != now.last
        return {"confirmed": False, "started": True} if started else {"confirmed": True}
    if op == "auto":
        on, delay = body["on"], body["delay"]
        low, high, step = now.bounds
        # Home Assistant can hold a delay between two steps. The switch must not need another one.
        if delay != now.delay and (not low <= delay <= high or (delay - low) % step):
            raise ValueError("rejected")
        if (now.auto, now.delay) == (on, delay):
            raise ValueError("conflict")
        # Any other status than ok counts: a partial failure is published as less than the
        # controller acts on, and no status at all is not a healthy one.
        failing = before[checker_id].get("status") != "ok"
        if failing and on and (not now.auto or delay < now.delay) and not body["asked"]:
            raise ValueError("conflict")
        await _send(
            ctx, "update_repair_config",
            {"checker_id": checker_id, "auto_repair_enabled": on, "auto_repair_delay_min": delay},
            lambda report: (then := published(report)) is not None and (then.auto, then.delay) == (on, delay),
        )
        return {"confirmed": True}

    if now.status in ("pending", "in_progress") or now.last != last:
        raise ValueError("conflict")
    # Two displays, a second tap and a copy of the request all name the same last attempt. The list
    # shows nothing new for them, so this is no conflict.
    held = spent.get(checker_id)
    if held is not None and held[0] == last and held[1] <= ctx.now and _beat(ctx) <= held[1] + HEARD_SECONDS:
        raise ValueError("busy")
    spent[checker_id] = last, ctx.now
    started = False

    def answered(report: Report) -> bool:
        nonlocal started
        then = published(report)
        if then is None:
            return False
        started = then.status == "in_progress" or then.last != last
        # The controller can also refuse, as Z-Wave does between two restarts. It publishes why, and no attempt.
        # A second refusal with the same words changes nothing, but the limit it names still holds.
        return started or then.status == "failed" and (
            (then.status, then.says) != (now.status, now.says) or then.refused is not None and then.refused > ctx.now
        )

    try:
        await _send(ctx, "start_repair", {"checker_id": checker_id}, answered)
    except ValueError as error:
        if str(error) == "rejected":  # Certainly not sent.
            spent.pop(checker_id, None)
        raise
    if not started:
        spent.pop(checker_id, None)
    return {"confirmed": True}


def for_home(*, repair: bool) -> ModuleType:
    """This module for the card endpoint, with repairs only where they were switched on."""
    spent: dict[str, tuple[str | None, float]] = {}

    async def answer(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        op = body.get("op") if type(body) is dict else None
        if repair and type(op) is str and op in _REPAIR_FIELDS:
            return await _repair(ctx, body, spent)
        reply = await handle(ctx, body)
        if repair and op == "read":
            reply["repairs"] = {label: REPAIRS[checker_id] for label, checker_id in _IDS.items() if checker_id in REPAIRS}
        return reply

    module = ModuleType(__name__)
    module.__dict__.update(handle=answer, SERVICES=SERVICES, TARGETS=TARGETS, FIELDS=FIELDS, SHARED=SHARED)
    return module
