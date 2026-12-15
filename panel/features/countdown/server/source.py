"""Native, side-effect-free countdown candidate (OP1287).

An independent reimplementation of what ``CountdownApp._publish_sensor`` writes
to ``sensor.countdown_status``, for offline shadow comparison on trusted
synthetic rows only. It imports nothing from AppDaemon, does no I/O, reads no
clock (``now`` is a parameter) and never mutates its inputs.

Semantics mirrored from the publisher:

* ``countdown_text`` is ``"XD YH ZM"`` while the target is ahead (whole seconds,
  truncated), ``"NOW"`` from the target until just before 24 hours after it, and
  ``""`` once 24 hours have elapsed, or when the target is absent, empty, not a
  string or not ISO 8601.
* A row is visible when it is not ``hidden`` (truthy, as the publisher reads it)
  and its text is not ``""``. ``private`` does not affect visibility here.
* The active row is ``visible[index % len(visible)]``; with no visible row the
  state is ``"idle"`` and ``active_countdown`` is ``{}``.
* ``rotate=True`` is one rotation tick: when any row is visible the cursor
  becomes ``(index + 1) % len(visible)``; otherwise it is left unchanged. Without
  rotation the cursor is returned as given, never reduced.

Limits: one ``now`` serves the whole call (the publisher reads the clock per
row and again after a rotation tick). A target with a UTC offset is refused with
``UnsupportedTarget`` rather than guessed: the publisher compares against naive
local time, where an aware target raises.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

_GRACE = timedelta(days=1)
_FIELDS = ("id", "title", "target_datetime", "hidden", "private")


class UnsupportedTarget(ValueError):
    """A target carries a UTC offset, which naive local comparison cannot place."""


def _countdown_text(target: object, now: datetime) -> str:
    if not isinstance(target, str) or not target:
        return ""
    try:
        when = datetime.fromisoformat(target)
    except ValueError:
        return ""
    if when.tzinfo is not None:
        raise UnsupportedTarget("offset_target")
    delta = when - now
    if delta > timedelta(0):
        # Same float conversion as the publisher, so far targets truncate alike.
        total = int(delta.total_seconds())
        days, rest = divmod(total, 86400)
        return f"{days}D {rest // 3600}H {rest % 3600 // 60}M"
    return "NOW" if -delta < _GRACE else ""


def _entry(row: dict[str, Any], text: str) -> dict[str, Any]:
    out = {key: row[key] for key in _FIELDS if key in row}
    out["countdown_text"] = text
    return out


def run(
    rows: list[dict[str, Any]],
    now: datetime,
    index: int,
    *,
    rotate: bool = False,
) -> dict[str, Any]:
    """Return the sensor ``state`` and the four compared attributes."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise TypeError("rows")
    if not isinstance(now, datetime) or now.tzinfo is not None:
        raise TypeError("now")
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("index")

    texts = [_countdown_text(row.get("target_datetime", ""), now) for row in rows]
    entries = [_entry(row, text) for row, text in zip(rows, texts, strict=True)]
    visible = [
        entry
        for row, entry, text in zip(rows, entries, texts, strict=True)
        if text and not row.get("hidden", False)
    ]

    if rotate and visible:
        index = (index + 1) % len(visible)
    active = dict(visible[index % len(visible)]) if visible else {}
    return {
        "state": active["countdown_text"] if active else "idle",
        "attributes": {
            "countdowns": entries,
            "active_countdown": active,
            "visible_count": len(visible),
            "active_index": index,
        },
    }
