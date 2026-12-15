"""Sample feature source for the OP1028 template: standard library only.

``project(fixture, mode)`` turns a trusted fixture into the view model. It reads
no live data and has no side effects. The ``adapter`` mode reads ``state``, a
canonical decimal string ``"0"`` to ``"99"``. The ``native`` mode counts
``items``, a list of 0 to 99 positive integer IDs. A missing or null field gives
``unavailable``. Any other malformed field gives ``error``. An unknown mode
raises ``ValueError``.
"""

from __future__ import annotations

import re

MODES = ("adapter", "native")
MAX_COUNT = 99
_DECIMAL = re.compile(r"0|[1-9][0-9]?")


def project(fixture: object, mode: str) -> dict[str, object]:
    if type(mode) is not str or mode not in MODES:
        raise ValueError("unknown mode")
    if type(fixture) is not dict:
        return _error()
    field = "state" if mode == "adapter" else "items"
    value = fixture.get(field)
    if value is None:
        return {"status": "unavailable", "count": None}
    count = _from_state(value) if mode == "adapter" else _from_items(value)
    if count is None:
        return _error()
    return {"status": "ready", "count": count}


def _from_state(value: object) -> int | None:
    if type(value) is not str or _DECIMAL.fullmatch(value) is None:
        return None
    return int(value)


def _from_items(value: object) -> int | None:
    if type(value) is not list or len(value) > MAX_COUNT:
        return None
    if not all(type(item) is int and item > 0 for item in value):
        return None
    return len(value)


def _error() -> dict[str, object]:
    return {"status": "error", "count": None}
