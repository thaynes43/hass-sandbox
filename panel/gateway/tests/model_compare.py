"""Redacted structural comparison of two normalized view models (OP1214).

Test support, not production: nothing in ``panel_gateway`` imports it. It loads no
source and calls nothing; callers pass two already-normalized, JSON-shaped
snapshots (an adapter's and a candidate's) and get back issue codes only.

``compare_models(adapter, candidate) -> tuple[str, ...]`` is empty exactly when
both models are valid, within bounds and equal. Otherwise it holds codes from
``CODES`` and never a path, key, value or exception text:

    missing  a key or list item present in ``adapter`` is absent from ``candidate``
    extra    a key or list item present in ``candidate`` is absent from ``adapter``
    type     the two values have different exact types
    value    two scalars of the same type differ
    invalid  either model is not plain JSON data (see below), including cycles
    limit    a bound below was exceeded, or the report was truncated

Plain JSON data is ``None``, ``bool``, ``int``, finite ``float``, ``str``,
``list`` and ``dict`` with ``str`` keys, matched by exact type, so subclasses,
tuples, sets, bytes, NaN and infinities are ``invalid``. Types are strict:
``True`` vs ``1`` and ``1`` vs ``1.0`` are ``type`` differences; ``0.0`` and
``-0.0`` compare equal. Lists are ordered; mapping key order is ignored.

Both models are validated before any comparison, so a malformed model is
reported even when the two arguments are the same object. Validation runs no
code from the inputs: exact type checks come first, and only built-in
``dict``, ``list``, ``str``, ``int`` and ``float`` operations follow. Neither
input is mutated. Any validation failure returns only ``invalid`` and/or
``limit``, without comparing. Each input stops at its first validation issue in
insertion order. Only validated mappings are compared in sorted key order.

Bounds, per model: ``MAX_DEPTH`` container nesting, ``MAX_NODES`` values plus
keys, ``MAX_TEXT`` characters per string or key, and ``|int| <= MAX_INT``.
A cycle longer than ``MAX_DEPTH`` reports ``limit`` rather than ``invalid``.
Comparison stops after ``MAX_ISSUES`` codes; when more differences remain, the
last code is ``limit``. Codes follow a deterministic walk (sorted keys, list
index order), may repeat, and need not list every difference.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import islice

MISSING, EXTRA, TYPE, VALUE, INVALID, LIMIT = (
    "missing",
    "extra",
    "type",
    "value",
    "invalid",
    "limit",
)
CODES = (MISSING, EXTRA, TYPE, VALUE, INVALID, LIMIT)

MAX_DEPTH = 32
MAX_NODES = 10_000
MAX_TEXT = 4096
MAX_INT = 2**53
MAX_ISSUES = 16


def compare_models(adapter: object, candidate: object) -> tuple[str, ...]:
    problems = {_validate(adapter), _validate(candidate)} - {None}
    if problems:
        return tuple(code for code in (INVALID, LIMIT) if code in problems)
    issues = tuple(islice(_diff(adapter, candidate), MAX_ISSUES + 1))
    if len(issues) > MAX_ISSUES:
        return issues[: MAX_ISSUES - 1] + (LIMIT,)
    return issues


def _validate(model: object) -> str | None:
    budget = [MAX_NODES]
    return _check(model, 0, set(), budget)


def _check(value: object, depth: int, path: set[int], budget: list[int]) -> str | None:
    budget[0] -= 1
    if budget[0] < 0:
        return LIMIT
    if value is None or type(value) is bool:
        return None
    if type(value) is str:
        return LIMIT if len(value) > MAX_TEXT else None
    if type(value) is int:
        return LIMIT if value < -MAX_INT or value > MAX_INT else None
    if type(value) is float:
        return None if math.isfinite(value) else INVALID
    if type(value) is not list and type(value) is not dict:
        return INVALID
    if id(value) in path:
        return INVALID
    if depth >= MAX_DEPTH:
        return LIMIT
    path.add(id(value))
    try:
        if type(value) is dict:
            for key, item in value.items():
                budget[0] -= 1
                if type(key) is not str:
                    return INVALID
                if budget[0] < 0 or len(key) > MAX_TEXT:
                    return LIMIT
                if problem := _check(item, depth + 1, path, budget):
                    return problem
        else:
            for item in value:
                if problem := _check(item, depth + 1, path, budget):
                    return problem
    finally:
        path.discard(id(value))
    return None


def _diff(adapter: object, candidate: object) -> Iterator[str]:
    """Yield issue codes for two already-validated models."""
    if adapter is candidate:
        return
    if type(adapter) is not type(candidate):
        yield TYPE
    elif type(adapter) is dict and type(candidate) is dict:
        for key in sorted(adapter.keys() | candidate.keys()):
            if key not in candidate:
                yield MISSING
            elif key not in adapter:
                yield EXTRA
            else:
                yield from _diff(adapter[key], candidate[key])
    elif type(adapter) is list and type(candidate) is list:
        for left, right in zip(adapter, candidate):
            yield from _diff(left, right)
        surplus = len(candidate) - len(adapter)
        yield from (EXTRA if surplus > 0 else MISSING for _ in range(abs(surplus)))
    elif adapter != candidate:
        yield VALUE
