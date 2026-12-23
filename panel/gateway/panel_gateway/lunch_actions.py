"""Display-only school selection and published-month navigation via the lunch relay."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from panel_gateway.card_context import Refused
from panel_gateway.lunch_week import _fits
from panel_gateway.summaries import (
    _MAX_SCHOOLS,
    _NOTICE_ID,
    _array,
    _object,
    _plain,
    _visible,
)

_MENU = "sensor.school_lunch_menu"
_SELECTION = "input_text.school_lunch_selected_schools"
_SEASON = "binary_sensor.school_lunch_in_season"
_RELAY = ("script", "school_lunch_relay")
SERVICES = frozenset({_RELAY})
TARGETS: frozenset[str] = frozenset()
# The existing schools projection retains the month pointers server-side.
FIELDS: dict[str, frozenset[str]] = {}
_REVISION_KEY = secrets.token_bytes(32)
# Reads change nothing. One that waits for a menu must not hold back the other display.
SHARED = frozenset({"read", "settings"})
# One answer waits this long, inside the 12 s of a card action.
_CONFIRM_SECONDS = 11.0
# AppDaemon fetches one menu at a time, behind a running refresh, and says
# nothing when a fetch fails. After this long a person may ask again.
_GIVE_UP_SECONDS = 30.0
_clock = time.monotonic


class CardContext(Protocol):
    @property
    def states(self) -> Mapping[str, str]: ...

    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...

    @property
    def entities(self) -> frozenset[str]: ...

    @property
    def dispatched(self) -> bool: ...

    def valid(self) -> bool: ...

    async def call(
        self, domain: str, service: str, target: str | None,
        data: dict[str, Any], *, response: bool = False,
    ) -> dict[str, Any]: ...


def _pointer(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{24}", value) else None


@dataclass(frozen=True)
class _School:
    title: str
    selected: bool
    month: str | None
    previous: str | None
    next: str | None


@dataclass(frozen=True)
class _Report:
    schools: tuple[_School, ...]

    @property
    def revision(self) -> str:
        # Opaque even for a short roster. Reordering schools or replacing a
        # pointer must invalidate an open editor before indices are resolved.
        fingerprint = [(s.title, s.selected, s.month, s.previous, s.next) for s in self.schools]
        return hashlib.blake2s(json.dumps(fingerprint).encode(), key=_REVISION_KEY, digest_size=16).hexdigest()

    @property
    def selected(self) -> list[str]:
        return [s.title for s in self.schools if s.selected]

    def project(self, *, settings: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "revision": self.revision,
            "months": [
                {"title": s.title, "month": s.month, "previous": bool(s.previous), "next": bool(s.next)}
                for s in self.schools if s.selected and s.month
            ],
        }
        # Only the explicitly opened, granted editor needs unselected labels.
        if settings:
            result["choices"] = [{"title": s.title, "selected": s.selected} for s in self.schools]
        return result


@dataclass(frozen=True)
class _Fetch:
    """The menu a display sent for. While it is on its way nothing else is sent for."""

    school: str
    month: str
    later: bool
    pointer: str
    sent: float

    def over(self, report: _Report) -> bool:
        school = next((s for s in report.schools if s.selected and s.title == self.school), None)
        if school is None:
            return True
        # A refresh can publish its own month first. That one still links to
        # the menu that was asked for, and no menu links to itself.
        return (
            school.month is not None and school.month != self.month
            and (school.month > self.month) == self.later
            and self.pointer not in (school.previous, school.next)
        )


_fetch: _Fetch | None = None


def _news(report: _Report) -> dict[str, Any]:
    """What to say about the menu that was sent for. Empty once it is there."""
    global _fetch
    if _fetch is not None and _fetch.over(report):
        _fetch = None
    if _fetch is None:
        return {}
    if _clock() - _fetch.sent < _GIVE_UP_SECONDS:
        return {"waiting": True, "note": "The menu is still on its way."}
    return {"note": "The menu did not arrive. Try again."}


async def _follow(ctx: CardContext, until: float) -> dict[str, Any]:
    """Watch for that menu. This never asks AppDaemon again."""
    while True:
        try:
            report = _read(ctx)
        except ValueError:
            # A failed refresh marks the source until the next menu is published.
            if _fetch is None or not ctx.valid() or _clock() >= until:
                raise
        else:
            news = _news(report)
            if "waiting" not in news or _clock() >= until:
                return {**report.project(), **news}
        await asyncio.sleep(0.1)


def _read(ctx: CardContext) -> _Report:
    states = ctx.states
    if (
        not ctx.valid() or not {_MENU, _SELECTION, _SEASON} <= ctx.entities
        or states.get(_SEASON) != "on" or states.get(_MENU) != "ok"
    ):
        raise ValueError("unavailable")
    try:
        value = states.get(_SELECTION)
        if not isinstance(value, str) or len(value) > 255:
            raise ValueError
        selected = _array(json.loads(value), _MAX_SCHOOLS)
        schools: list[_School] = []
        seen: set[str] = set()
        for raw in _array(ctx.attributes.get(_MENU, {}).get("schools"), _MAX_SCHOOLS):
            school = _object(raw)
            title = _plain(school.get("name"))
            if title in seen or title != school["name"]:
                raise ValueError
            seen.add(title)
            if not _visible(school) or school.get("private", False) is not False:
                continue
            if not _fits(title, 80) or _NOTICE_ID.search(title) or school.get("fetch_status", "ok") != "ok":
                raise ValueError
            _array(school.get("days"), 128)
            year, month = school.get("year"), school.get("month")
            stamp = None
            if type(year) is int and type(month) is int and 1 <= year <= 9999 and 1 <= month <= 12:
                stamp = f"{year:04d}-{month:02d}"
            schools.append(_School(
                title, title in selected, stamp,
                _pointer(school.get("prev_month_id")), _pointer(school.get("next_month_id")),
            ))
        report = _Report(tuple(schools))
        # Hidden, obsolete, duplicate or malformed selections cannot be
        # silently dropped by saving the visible subset.
        if not selected or len(selected) != len(report.selected):
            raise ValueError
        return report
    except (ValueError, RecursionError):
        raise ValueError("unavailable") from None


async def _send(ctx: CardContext, command: str, payload: dict[str, Any]) -> None:
    await ctx.call(*_RELAY, None, {"command": command, "payload": json.dumps(payload)})


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    global _fetch
    until = _clock() + _CONFIRM_SECONDS
    op = body.get("op")
    if op == "settings" and body.keys() == {"op"}:
        return _read(ctx).project(settings=True)
    if op == "read" and body.keys() == {"op"}:
        report = _read(ctx)
        news = _news(report)
        # An old failure is told to those who waited for it, not to a display that opens Lunch later.
        return {**report.project(), **(news if "waiting" in news else {})}
    if op == "read" and body.keys() == {"op", "wait"} and body["wait"] is True:
        return await _follow(ctx, until)
    if not (
        (op == "save" and body.keys() == {"op", "revision", "indices"})
        or (op == "month" and body.keys() == {"op", "revision", "school", "direction"})
    ) or not isinstance(body.get("revision"), str):
        raise ValueError("rejected")
    before = _read(ctx)
    if body["revision"] != before.revision:
        raise ValueError("conflict")

    if op == "save":
        indices = body["indices"]
        if (
            not isinstance(indices, list) or not 1 <= len(indices) <= len(before.schools)
            or any(type(i) is not int or not 0 <= i < len(before.schools) for i in indices)
            or indices != sorted(set(indices))
        ):
            raise ValueError("rejected")
        expected = [before.schools[i].title for i in indices]
        # The publisher sets the 255-character helper with json.dumps defaults.
        if expected == before.selected or len(json.dumps(expected)) > 255:
            raise ValueError("rejected")
        await _send(ctx, "select_schools", {"schools": expected})
        # A relay ACK only starts AppDaemon work. The helper confirms it.
        try:
            while _clock() < until:
                after = _read(ctx)
                if after.selected == expected:
                    return after.project(settings=True)
                if after.selected != before.selected:
                    break
                await asyncio.sleep(0.1)
        except ValueError:
            pass
        raise ValueError("unconfirmed")

    source = next((s for s in before.schools if s.selected and s.title == body["school"]), None)
    if not source or not source.month or body["direction"] not in ("previous", "next"):
        raise ValueError("rejected")
    pointer = source.previous if body["direction"] == "previous" else source.next
    if not pointer:
        raise ValueError("rejected")
    if "waiting" in _news(before):
        raise ValueError("busy")
    _fetch = _Fetch(source.title, source.month, body["direction"] == "next", pointer, _clock())
    try:
        await _send(ctx, "fetch_month", {"school": source.title, "menu_id": pointer})
    except Refused:
        # An answer, unlike silence: no menu is on its way.
        _fetch = None
        raise ValueError("rejected") from None
    except ValueError:
        # A lost answer proves nothing: the menu may still come.
        if not ctx.dispatched:
            _fetch = None
            raise
    return await _follow(ctx, until)
