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

An acknowledged call only means that Home Assistant passed the command on. The reply says
``confirmed`` once the controller's own publication shows the result. Nothing is ever sent
twice, and nothing is sent while AppDaemon's heartbeat is late, because nobody would answer.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Protocol

from panel_gateway.checker_rows import (
    _CHECKERS,
    _HOME_ZONE,
    ATTRIBUTE,
    PUBLISHED,
    PUBLISHER,
    _stamp,
)

RELAY = ("script", "health_check_relay")
SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
# The relay takes a checker ID in its payload, never a target.
TARGETS: frozenset[str] = frozenset()
FIELDS: dict[str, frozenset[str]] = {PUBLISHER: frozenset({ATTRIBUTE})}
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
_FIELDS = {
    "read": {"op"}, "recheck": {"op"}, "clear": {"op"},
    "mute": {"op", "checker", "days"}, "unmute": {"op", "checker"},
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


def _seconds(stamp: str) -> float:
    return datetime.fromisoformat(stamp).replace(tzinfo=_HOME_ZONE).timestamp()


def _report(ctx: CardContext) -> Report:
    """The known checkers as published now, or ``unavailable`` when nobody would act on a command."""
    if not ctx.valid():
        raise ValueError("unavailable")
    states = ctx.states
    beat = states.get(HEARTBEAT)
    stamp = _stamp(beat.replace(" ", "T")) if type(beat) is str else None
    if stamp is None or not abs(ctx.now - _seconds(stamp)) <= HEARTBEAT_LATE or states.get(PUBLISHER) not in PUBLISHED:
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
    return until is not None and abs(_seconds(until) - now - span) <= DRIFT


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
