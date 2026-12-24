"""The six-day rotation of the Schedule sheet: each class with its period row, teacher and room."""

from collections.abc import Mapping
from typing import TypedDict

from .schedule_week import _short_text, period_numbers, rotation_blocks, sheet_class


class Rotation(TypedDict):
    status: str
    periods: int
    days: list[list[dict[str, object]]]


def schedule_cycle(attrs: Mapping[str, object], *, source_state: str | None) -> Rotation | None:
    """Called only inside the Home school-season gate, independently of dated rows."""
    columns = rotation_blocks(attrs) if source_state in ("ok", "partial") else None
    if not columns or not any(columns):
        return None
    numbers = period_numbers(columns)
    days: list[list[dict[str, object]]] = []
    for blocks in columns:
        day = []
        for block in blocks:
            row = sheet_class(block, numbers)
            # The full name is news only where the card shortens it.
            if (course := _short_text(block.get("course"))) and course != row["name"]:
                row["course"] = course
            day.append(row)
        days.append(day)
    return {"status": "partial" if source_state == "partial" else "normal", "periods": len(numbers), "days": days}
