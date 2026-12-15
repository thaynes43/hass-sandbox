"""Compare a pure countdown candidate with repository AppDaemon code offline.

Use the same civil time, ordered list and rotation cursor on both sides. Keep
the serving projection independent of the candidate, even on a disagreement.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any, Protocol

import pytest

from panel_gateway.countdown_rows import countdown_rows
from tests.countdown_reference import run as publisher
from tests.shadow import shadow_check

Rows = list[dict[str, Any]]
Model = dict[str, Any]
TARGET = datetime(2027, 1, 1)


class Source(Protocol):
    def __call__(
        self, rows: Rows, now: datetime, index: int, *, rotate: bool = False
    ) -> Model: ...


def _candidate() -> Source:
    # A fixed reviewed source file. No path comes from a fixture or the gateway.
    path = Path(__file__).resolve().parents[2] / "features/countdown/server/source.py"
    spec = spec_from_file_location("countdown_candidate", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    source: Source = module.run
    return source


native = _candidate()


def entry(key: int, target: datetime = TARGET, **fields: Any) -> Model:
    return {
        "id": str(key), "title": f"Event {key}", "target_datetime": target.isoformat(),
        "countdown_text": "obsolete", **fields,
    }


def project(source: Source, rows: Rows, now: datetime, index: int, rotate: bool) -> Model:
    published = source(rows, now, index, rotate=rotate)
    attrs = published["attributes"]
    return {
        "state": published["state"],
        "visible": attrs["visible_count"],
        "cursor": attrs["active_index"],
        "rows": countdown_rows(attrs),
    }


def compare(rows: Rows, now: datetime, index: int = 0, *, rotate: bool = False) -> Model:
    before = deepcopy(rows)
    served, issues = shadow_check(
        rows,
        lambda data: project(publisher, data, now, index, rotate),
        lambda data: project(native, data, now, index, rotate),
    )
    assert rows == before
    assert issues == ()
    return served


@pytest.mark.parametrize(("offset", "status"), [
    (-90060, "1D 1H 1M"), (-60, "0D 0H 1M"), (-0.5, "0D 0H 0M"),
    (0, "NOW"), (86399.9, "NOW"), (86400, "idle"), (86401, "idle"),
])
def test_publication_boundaries(offset: float, status: str) -> None:
    model = compare([entry(1)], TARGET + timedelta(seconds=offset))
    assert model["state"] == status
    assert len(model["rows"]) == int(status != "idle")


@pytest.mark.parametrize("day", [datetime(2026, 3, 8), datetime(2026, 11, 1)])
def test_local_day_arithmetic_is_civil_even_on_clock_change(day: datetime) -> None:
    assert compare([entry(1, day + timedelta(days=1))], day)["state"] == "1D 0H 0M"


def test_refresh_and_rotation_use_the_visible_order_and_retain_cursor_on_idle() -> None:
    rows = [
        entry(1, hidden=True), entry(2, TARGET + timedelta(days=2)),
        entry(3, TARGET - timedelta(days=1)), entry(4), entry(5, target_datetime="bad"),
    ]
    current = compare(rows, TARGET, 6)
    assert current["cursor"] == 6
    assert [row["title"] for row in current["rows"]] == ["Event 2", "Event 4"]
    assert [row["active"] for row in current["rows"]] == [True, False]
    next_model = compare(rows, TARGET, current["cursor"], rotate=True)
    assert next_model["cursor"] == 1 and next_model["state"] == "NOW"
    shrunk = compare(rows, TARGET + timedelta(days=1), next_model["cursor"])
    assert shrunk["visible"] == 1 and shrunk["rows"][0]["active"]
    assert compare([], TARGET, shrunk["cursor"], rotate=True) == {
        "state": "idle", "visible": 0, "cursor": 1, "rows": [],
    }


def test_last_active_is_retained_and_private_titles_never_reach_panel_rows() -> None:
    rows = [entry(i) for i in range(40)]
    rows[1]["private"] = True
    shown = compare(rows, TARGET, 39)["rows"]
    assert len(shown) == 32 and shown[-1]["active"]
    assert shown[-1]["title"] == "Event 39"
    assert "Event 1" not in [row["title"] for row in shown]
    assert not any(row["active"] for row in compare(rows, TARGET, 1)["rows"])


def test_wrong_rotation_is_detected_without_changing_the_serving_row() -> None:
    served, issues = shadow_check(
        [entry(1), entry(2)],
        lambda data: project(publisher, data, TARGET, 0, False),
        lambda data: project(native, data, TARGET, 0, True),
    )
    assert issues and set(issues) == {"value"}
    assert [row["active"] for row in served["rows"]] == [True, False]


def test_manual_negative_index_selects_from_end_then_wraps_on_rotation() -> None:
    rows = [entry(1), entry(2)]
    current = compare(rows, TARGET, -1)
    assert current["cursor"] == -1
    assert [row["active"] for row in current["rows"]] == [False, True]
    rotated = compare(rows, TARGET, current["cursor"], rotate=True)
    assert rotated["cursor"] == 0
    assert [row["active"] for row in rotated["rows"]] == [True, False]
