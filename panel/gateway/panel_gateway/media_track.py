"""How far a player's track is.

Home Assistant tells where the track was, and when that was. In between it plays on, and nobody reports it.

- A row of the model says when a playing track would have begun (``from``, whole epoch seconds). That stays the
  same while it plays on, so the row changes only when somebody moves the track. One that stands says where (``at``).
- The Music card, which asks again and again, gets the place itself (``music_actions``).

A stream has no length, and so no such line.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

TRACK_KEYS: Final = frozenset({"media_position", "media_position_updated_at", "media_duration"})
_LONGEST: Final = 360_000  # seconds


def track_line(reported: Mapping[str, Any], state: str) -> tuple[float, float | None, int] | None:
    """Where the track was, when that was if it plays, and its length, in seconds."""
    at, whole = reported.get("media_position"), reported.get("media_duration")
    if state not in ("playing", "paused", "buffering"):
        return None
    if not isinstance(at, (int, float)) or not isinstance(whole, (int, float)) or bool in (type(at), type(whole)):
        return None
    if not 0 <= at <= 2 * _LONGEST or not 1 <= whole <= _LONGEST:
        return None
    if state != "playing":
        return min(at, int(whole)), None, int(whole)
    try:
        return at, datetime.fromisoformat(str(reported.get("media_position_updated_at"))).timestamp(), int(whole)
    except (ValueError, OverflowError):
        return None


def track_row(reported: Mapping[str, Any], state: str) -> dict[str, float] | None:
    """The line for a row of the model."""
    if (line := track_line(reported, state)) is None:
        return None
    at, since, whole = line
    return {"at": round(at, 1), "of": whole} if since is None else {"from": round(since - at), "of": whole}
