"""Display-only school selection and published-month navigation via the lunch relay."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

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
_CONFIRM_SECONDS = 3.0


class CardContext(Protocol):
    @property
    def states(self) -> Mapping[str, str]: ...

    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...

    @property
    def entities(self) -> frozenset[str]: ...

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


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    op = body.get("op")
    if op in ("read", "settings") and body.keys() == {"op"}:
        return _read(ctx).project(settings=op == "settings")
    if not (
        (op == "save" and body.keys() == {"op", "revision", "indices"})
        or (op == "month" and body.keys() == {"op", "revision", "school", "direction"})
    ) or not isinstance(body.get("revision"), str):
        raise ValueError("rejected")
    before = _read(ctx)
    if body["revision"] != before.revision:
        raise ValueError("conflict")

    expected = before.selected
    source: _School | None = None
    payload: dict[str, Any]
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
        command, payload = "select_schools", {"schools": expected}
    else:
        source = next((s for s in before.schools if s.selected and s.title == body["school"]), None)
        if not source or not source.month or body["direction"] not in ("previous", "next"):
            raise ValueError("rejected")
        pointer = source.previous if body["direction"] == "previous" else source.next
        if not pointer:
            raise ValueError("rejected")
        command, payload = "fetch_month", {"school": source.title, "menu_id": pointer}

    await ctx.call(*_RELAY, None, {"command": command, "payload": json.dumps(payload)})
    # A relay ACK only starts AppDaemon work. Observe the helper or the
    # publisher's month moving in the requested direction, including gaps.
    try:
        async with asyncio.timeout(_CONFIRM_SECONDS):
            while True:
                after = _read(ctx)
                if after.selected == expected:
                    if source is None:
                        return after.project(settings=True)
                    current = next(s for s in after.schools if s.title == source.title)
                    if current.month and source.month and current.month != source.month:
                        if (current.month > source.month) == (body["direction"] == "next"):
                            return after.project()
                        break
                elif after.selected != before.selected:
                    break
                await asyncio.sleep(0.1)
    except (TimeoutError, ValueError):
        pass
    raise ValueError("unconfirmed")
