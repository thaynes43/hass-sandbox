"""A six-day rotation of visible period, class and local icon labels only."""

from collections.abc import Mapping
from typing import TypedDict

from .schedule_glance import subject_icon
from .schedule_week import class_label, period_code
from .summaries import _schedule_visible


class Rotation(TypedDict):
    status: str
    days: list[list[dict[str, str]]]


def _names(block: Mapping[str, object]) -> set[str]:
    return {
        value.strip().casefold()
        for key in ("short", "course")
        if isinstance(value := block.get(key), str) and value.strip()
    }


def schedule_cycle(attrs: Mapping[str, object], *, source_state: str | None) -> Rotation | None:
    """Called only inside the Home school-season gate, independently of dated rows.

    A hidden date suppresses this optional overview. A hidden class cannot
    reappear via an unmarked rotation copy with the same short or course name.
    """
    cycle = attrs.get("cycle")
    dated = attrs.get("days", {})
    if source_state not in ("ok", "partial") or not isinstance(cycle, Mapping):
        return None
    if not isinstance(dated, Mapping) or len(dated) > 366:
        return None
    withheld: set[str] = set()
    columns = [cycle.get(str(day), []) for day in range(1, 7)]
    sources = list(columns)
    for row in [*dated.values(), attrs.get("today", {}), attrs.get("next", {})]:
        if not isinstance(row, Mapping) or not _schedule_visible(row):
            return None
        sources.append(row.get("classes", []))
    for blocks in sources:
        if not isinstance(blocks, list) or len(blocks) > 32:
            return None
        for block in blocks:
            if isinstance(block, Mapping) and not _schedule_visible(block):
                withheld.update(_names(block))

    days: list[list[dict[str, str]]] = []
    for blocks in columns:
        day: list[dict[str, str]] = []
        for block in blocks:
            if not isinstance(block, Mapping) or not _schedule_visible(block) or withheld & _names(block):
                continue
            name, period = class_label(block), period_code(block)
            if name and period:
                day.append({"period": period, "name": name, "icon": subject_icon(block)})
        days.append(day)
    if not any(days):
        return None
    return {"status": "partial" if source_state == "partial" else "normal", "days": days}
