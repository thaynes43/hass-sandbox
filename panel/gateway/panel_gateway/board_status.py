"""Read-only Vestaboard controller summary. All display names come from this table.

The source records also include message templates, preview frames, automation
configuration and user content. None is needed even in the upstream cache.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from panel_gateway.policy import last_changed_seconds

BOARD_FIELDS = {
    "current_source": "source",
    "current_ttl_expires": "expires",
    "sleeping": "sleeping",
    "sleep_end": "wake",
    "queue_sequence": "sequence",
    "automations": "scheduled",
    "current_frame_write": "waits",
}

# Why the frame the controller has chosen does not hang on the board. It tries again after 5 seconds, and then ever later.
# "written" needs no words, and an AppDaemon before 1.33.1 does not tell.
WAITS = {
    "trying": "The board does not answer. It is tried again by itself.",
    "asleep": "It shows when the board wakes, if its time has not ended.",
}

_AUTOMATIONS = {
    "calendar_clock": "Calendar clock",
    "messages_from_library": "Message library",
    "art_from_library": "Art library",
    "art_generated_by_ai": "AI art",
    "message_generated_by_ai": "AI message",
    "calendar_summary_family": "Family calendar",
    "calendar_summary_hot_tub_maintenance": "Hot tub maintenance",
    "calendar_summary_holidays": "Holidays",
    "weather_schedule": "Weather",
}
_SOURCES = {**_AUTOMATIONS, "user": "Manual", "external": "External"}
_MAX_ROWS = 32


@dataclass(frozen=True)
class BoardField:
    """Distinguish a normalized reading from an arbitrary HA value."""

    value: object


def _source(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw or raw == "none":
        return None
    return _SOURCES.get(raw, "Other source")


def _sequence(rows: list[object], updated: object) -> list[dict[str, object]] | None:
    # HA's publication timestamp anchors the publisher's *relative* times.
    # Never rebase on receipt, reconnect or an unrelated attribute change.
    anchor = last_changed_seconds(updated)
    results: list[dict[str, object]] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or type(row.get("seq")) is not int or row["seq"] != index:
            return None
        zone = row.get("zone")
        source = _source(row.get("source"))
        if zone not in ("fallback", "pending") or source is None:
            return None
        item: dict[str, object] = {"source": source, "zone": zone}
        delay = row.get("est_display_in_s")
        if anchor and isinstance(delay, (int, float)) and not isinstance(delay, bool) and 0 <= delay <= _MAX_ROWS * 86400:
            at = last_changed_seconds(anchor + round(delay))
            if at is not None:
                item["at"] = at
        results.append(item)
    return results


def _scheduled(rows: list[object]) -> list[dict[str, object]] | None:
    results: list[dict[str, object]] = []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("enabled")) is not bool:
            return None
        if not row["enabled"] or row.get("next_fire_time") is None:
            continue
        at = last_changed_seconds(row.get("next_fire_time"))
        key = row.get("id")
        if at is None or not isinstance(key, str) or not key:
            return None
        results.append({"source": _AUTOMATIONS.get(key, "Other automation"), "at": at})
    return results


def board_field(key: str, raw: object, updated: object = None) -> BoardField | None:
    value: object = None
    if key == "current_source":
        value = _source(raw)
    elif key == "current_ttl_expires" and isinstance(raw, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", raw
    ):
        try:
            value = last_changed_seconds(datetime.fromisoformat(raw).timestamp())
        except ValueError:
            return None
    elif key == "sleeping" and isinstance(raw, bool):
        value = raw
    elif key == "sleep_end" and isinstance(raw, str) and re.fullmatch(
        r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", raw
    ):
        hour = int(raw[:2])
        value = f"{hour % 12 or 12}:{raw[3:5]} {'AM' if hour < 12 else 'PM'}"
    elif key == "current_frame_write" and isinstance(raw, str):
        value = WAITS.get(raw)
    elif isinstance(raw, list) and len(raw) <= _MAX_ROWS:
        if key == "queue_sequence":
            value = _sequence(raw, updated)
        elif key == "automations":
            value = _scheduled(raw)
    return BoardField(value) if value is not None else None


def board_status(attributes: Mapping[str, object]) -> dict[str, object]:
    return {
        label: field.value for key, label in BOARD_FIELDS.items()
        if isinstance(field := attributes.get(key), BoardField)
    }
