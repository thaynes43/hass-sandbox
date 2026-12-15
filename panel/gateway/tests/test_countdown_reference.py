from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any

import pytest

from tests.countdown_reference import run

NOW = datetime(2026, 12, 15, 12, 0, 0, 123456)


@pytest.mark.parametrize(
    ("delta", "text"),
    [
        (timedelta(days=1, hours=2, minutes=3, seconds=59), "1D 2H 3M"),
        (timedelta(minutes=1), "0D 0H 1M"),
        (timedelta(minutes=1, microseconds=-1), "0D 0H 0M"),
        (timedelta(microseconds=1), "0D 0H 0M"),
        (timedelta(), "NOW"),
        (timedelta(days=-1, microseconds=1), "NOW"),
        (timedelta(days=-1), ""),
        (timedelta(days=-1, microseconds=-1), ""),
    ],
)
def test_countdown_boundaries(delta: timedelta, text: str) -> None:
    row = {"id": "a", "title": "Picnic", "target_datetime": (NOW + delta).isoformat()}
    published_row = row | {"countdown_text": text}
    assert run([row], NOW, 7) == {
        "state": text or "idle",
        "attributes": {
            "countdowns": [published_row],
            "active_countdown": published_row if text else {},
            "visible_count": int(bool(text)),
            "active_index": 7,
        },
    }


def test_publish_and_rotate_use_the_visible_rows_and_keep_raw_order() -> None:
    future = (NOW + timedelta(days=1)).isoformat()
    expired = (NOW - timedelta(days=2)).isoformat()
    rows: list[dict[str, Any]] = [
        {"id": "a", "title": "Picnic", "target_datetime": future, "hidden": False},
        {"id": "b", "title": "Rehearsal", "target_datetime": future, "hidden": True},
        {"id": "c", "title": "Surprise", "target_datetime": future, "private": True},
        {"id": "d", "title": "Parade", "target_datetime": expired},
        {"id": "e", "title": "Market", "target_datetime": "invalid"},
        {"id": "f", "title": "Screening"},
        {
            "id": "g",
            "title": "Race",
            "target_datetime": NOW.isoformat(),
            "private": False,
        },
    ]
    original = [dict(row) for row in rows]
    extra_fields = {"countdown_text": "old", "unrelated": "ignored"}
    rows[0].update(extra_fields)
    texts = ("1D 0H 0M", "1D 0H 0M", "1D 0H 0M", "", "", "", "NOW")
    expected_rows = [
        row | {"countdown_text": text}
        for row, text in zip(original, texts, strict=True)
    ]

    assert run(rows, NOW, 4) == {
        "state": "1D 0H 0M",
        "attributes": {
            "countdowns": expected_rows,
            "active_countdown": expected_rows[2],
            "visible_count": 3,
            "active_index": 4,
        },
    }
    assert run(rows, NOW, 4, rotate=True) == {
        "state": "NOW",
        "attributes": {
            "countdowns": expected_rows,
            "active_countdown": expected_rows[6],
            "visible_count": 3,
            "active_index": 2,
        },
    }
    assert run(rows, NOW, 5, rotate=True)["attributes"]["active_index"] == 0
    assert rows == [original[0] | extra_fields, *original[1:]]


def test_rotate_with_no_visible_rows_keeps_the_cursor() -> None:
    empty_target = {"id": "a", "title": "Picnic", "target_datetime": ""}
    hidden = {
        "id": "b",
        "title": "Recital",
        "target_datetime": NOW.isoformat(),
        "hidden": True,
    }
    assert run([empty_target, hidden], NOW, 9, rotate=True) == {
        "state": "idle",
        "attributes": {
            "countdowns": [
                empty_target | {"countdown_text": ""},
                hidden | {"countdown_text": "NOW"},
            ],
            "active_countdown": {},
            "visible_count": 0,
            "active_index": 9,
        },
    }


def test_full_fixture_size_preserves_rows_and_selects_the_last() -> None:
    rows = [
        {"id": str(i), "title": f"Event {i}", "target_datetime": "2026-12-16"}
        for i in range(1024)
    ]
    result = run(rows, NOW, 2047)["attributes"]
    assert result["visible_count"] == 1024
    assert result["countdowns"] == [
        row | {"countdown_text": "0D 11H 59M"} for row in rows
    ]
    assert result["active_countdown"] == result["countdowns"][-1]
    assert result["active_index"] == 2047


@pytest.mark.parametrize("preloaded", [False, True])
def test_runner_preserves_import_state(
    monkeypatch: pytest.MonkeyPatch, preloaded: bool
) -> None:
    names = (
        "hassapi",
        "providers",
        "providers.secrets",
        "_panel_countdown_reference_app",
    )
    loaded: dict[str, ModuleType] = {}
    for name in names:
        if preloaded:
            module = loaded[name] = ModuleType(name)
            monkeypatch.setitem(sys.modules, name, module)
        else:
            monkeypatch.delitem(sys.modules, name, raising=False)
    path = sys.path
    entries = path.copy()

    assert run([], NOW, 0)["state"] == "idle"
    aware_target = {
        "id": "a",
        "title": "Picnic",
        "target_datetime": NOW.replace(tzinfo=UTC).isoformat(),
    }
    with pytest.raises(TypeError, match="offset-naive and offset-aware"):
        run([aware_target], NOW, 0)

    assert sys.path is path and sys.path == entries
    assert {name: sys.modules[name] for name in names if name in sys.modules} == loaded
