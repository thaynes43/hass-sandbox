"""What one device did since a given moment: Home Assistant's own state history, cut to what a sheet draws.

Read with ``GET /api/history/period`` on a connection of its own. The shared socket closes when a
message passes its limit, and the number of changes in a day has none. HA lets any signed-in user read
it: no new grant or token scope. Only server code names the entity.

A *change* is ``(seconds since the start, state, attributes)``. A *run* is ``(seconds, word)``: from
then until the next run the device said ``word``, or nothing usable (``None``).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, Protocol

from panel_gateway.calendar_feed import CalendarFetchError, HttpCalendarFetcher
from panel_gateway.upstream import UpstreamError

DAY = 86_400
MOST = 400  # runs in one answer
LATEST = 40  # the newest runs are never merged
_ENTITY_ID = re.compile(r"[a-z_]+\.[a-z0-9_]+", re.ASCII)

Change = tuple[float, str, dict[str, Any]]
Run = tuple[float, str | None]
Series = list[float | None]


class StateReader(Protocol):
    async def read(self, entity: str, start: int, attributes: bool) -> bytes: ...


TOO_LONG = "history_size"  # the reason when the answer passes the limit: another read would end the same way


class HttpStateReader:
    """The day that begins at ``start``, from the HA host the gateway is configured for."""

    def __init__(self, ws_url: str, token: Callable[[], str]) -> None:
        self._http = HttpCalendarFetcher(ws_url, token, max_bytes=1 << 20)

    async def read(self, entity: str, start: int, attributes: bool) -> bytes:
        if not _ENTITY_ID.fullmatch(entity):
            raise UpstreamError("history_failed")
        since = datetime.fromtimestamp(start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Attributes change without the state. Without them a row is the state and its time.
        rows = "significant_changes_only=0" if attributes else "minimal_response=1&no_attributes=1"
        try:
            return await self._http.get(f"/api/history/period/{since}?filter_entity_id={entity}&{rows}")
        except CalendarFetchError as exc:
            raise UpstreamError(TOO_LONG if exc.args == ("size",) else "history_failed") from exc


def changes(body: bytes, start: int) -> list[Change]:
    """HA's rows for one entity in order. The state it had at the start counts from second 0."""
    try:
        found = json.loads(body)
    except ValueError as exc:
        raise UpstreamError("history_failed") from exc
    if not isinstance(found, list) or len(found) > 1 or not all(isinstance(rows, list) for rows in found):
        raise UpstreamError("history_failed")
    kept: list[Change] = []
    for row in found[0] if found else []:
        state = row.get("state") if isinstance(row, dict) else None
        at = row.get("last_updated", row.get("last_changed")) if isinstance(row, dict) else None
        if not isinstance(state, str) or not isinstance(at, str):
            continue
        try:
            seconds = round(datetime.fromisoformat(at).timestamp() - start, 1)
        except (ValueError, OverflowError, OSError):
            continue
        attributes = row.get("attributes")
        kept.append((max(0.0, seconds), state, attributes if isinstance(attributes, dict) else {}))
    return sorted(kept, key=lambda change: change[0])


def _joined(said: Iterable[Run]) -> list[Run]:
    runs: list[Run] = [(0.0, None)]
    for at, word in said:
        while runs and runs[-1][0] >= at:
            runs.pop()  # it lasted no time at all
        if not runs or runs[-1][1] != word:
            runs.append((at, word))
    return runs


def _shared(runs: Sequence[Run], slot: int) -> Iterable[Run]:
    """The older runs, with every word of a slot said once for its whole share of it."""
    old, new = runs[:-LATEST], runs[-LATEST:]
    slots: dict[int, dict[str | None, float]] = {}
    for (at, word), (end, _) in pairwise([*old, new[0]]):
        while at < end:
            place = int(at // slot)
            stop = min(end, (place + 1.0) * slot)
            shares = slots.setdefault(place, {})
            shares[word] = shares.get(word, 0.0) + stop - at
            at = stop
    for place, shares in slots.items():
        at = float(place * slot)
        for word, span in shares.items():
            yield round(at, 1), word
            at += span
    yield from new


def timeline(said: Iterable[Run]) -> tuple[list[Run], Mapping[str | None, int], float]:
    """One run per change of the word, how often each word came, and from when on the runs are as they were.

    Before that second, which is 0 on all but a very busy day, they are drawn coarser: never calmer than
    it was, but no longer single changes.
    """
    runs = _joined(said)
    counts = Counter(word for _, word in runs)
    exact = runs[-LATEST][0] if len(runs) > MOST else 0.0
    for slot in (600, 1800, 3600):
        if len(runs) > MOST:
            runs = _joined(_shared(runs, slot))
    return runs if len(runs) <= MOST else [(0.0, None), *runs[-MOST + 1:]], counts, exact


def number(value: object) -> float | None:
    """A finite reading, from a state's text or an attribute. Anything else is no reading."""
    try:
        found = float(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else math.nan
    except ValueError:
        return None
    return found if math.isfinite(found) else None


def averaged(readings: Sequence[tuple[float, float | None]], points: int, step: int, until: float) -> Series:
    """Mean of each step, weighted by how long each reading stood. No reading leaves a gap."""
    sums, spans = [0.0] * points, [0.0] * points
    for (at, value), (end, _) in pairwise([*readings, (until, None)]):
        while value is not None and at < end and (place := int(at // step)) < points:
            stop = min(end, (place + 1.0) * step)
            sums[place] += value * (stop - at)
            spans[place] += stop - at
            at = stop
    return [round(total / span, 2) if span else None for total, span in zip(sums, spans, strict=True)]


def held(readings: Sequence[tuple[float, float | None]], points: int, step: int, until: float) -> Series:
    """What stood at the end of each step. A target is set, so a mean would name one nobody chose."""
    found: Series = [None] * points
    for (at, value), (end, _) in pairwise([*readings, (until, None)]):
        for place in range(int(at // step), points):
            if place * step >= end:
                break
            found[place] = value
    return found
