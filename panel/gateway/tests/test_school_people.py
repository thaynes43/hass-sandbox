"""Who may read where a child is: the displays chosen for control, and nobody else.

The school's name, the teachers and the rooms go to those. Every other display gets the subjects,
the days, the reasons for a day off and the menus. All values are made up.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest

from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.school_card import hide_people, updated_line
from tests.harness import async_test, of_type
from tests.test_connected import _item
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_room_device_policy import binding

SCHEDULE, SEASON = "sensor.made_up_schedule", "binary_sensor.made_up_season"
SECRETS = ("Sample West", "Alder", "Birch", "R7", "R8", "Hall")


def _class(name: str, period: str, teacher: str | None, room: str | None) -> dict[str, object]:
    return {"course": f"{name} 6", "short": name, "period": period, "teacher": teacher, "room": room, "start": "08:15", "end": "09:05"}


def _published(teacher: str = "Alder, Mx") -> dict[str, Any]:
    classes = [_class("Science", "6B1", teacher, "R7"), _class("Lunch", "6B5", "Lunch, X", "Hall") | {"hidden": True}, _class("Art", "6B3", None, None)]
    return {
        "school": "Sample West", "cycle_length": 6, "last_updated": "2025-03-10T05:00:00-04:00", "sources": {"day_cycle": {"status": "ok"}},
        "dates": {"2025-03-10": 1, "2025-03-12": 2}, "closures": {"2025-03-11": "Made-up Day - No School"},
        "days": {"2025-03-10": {"cycle_day": 1, "classes": classes}, "2025-03-12": {"cycle_day": 2, "classes": classes[:1]}},
        "cycle": {"1": classes, "2": classes[:1]},
    }


def _people(model: dict[str, Any]) -> tuple[str, list[str | None], list[str | None]]:
    (row,) = [row for row in model.values() if row and "scheduleCycle" in row]
    day = next(day for day in row["schoolDays"] if day.get("classes"))
    return (
        row["schoolUpdated"].split(" · ")[0],
        [item.get("who") for item in day["classes"]],
        [item.get("who") for item in row["scheduleCycle"]["days"][0]],
    )


@async_test
async def test_only_a_display_that_may_act_reads_the_school_the_teachers_and_the_rooms(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2025, 3, 10, 16, tzinfo=UTC)
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    data = binding()
    data["views"]["home"] += [_item("rotation", SCHEDULE, "schedule", label="Made-up classes"), _item("season", SEASON, "lunch", label="Season")]
    async with LanHarness(compile_lan_controls(data, identities(), approval())) as h:
        h.ha.states = {**h.ha.states, SCHEDULE: "ok", SEASON: "on"}
        h.ha.attributes = {**h.ha.attributes, SCHEDULE: _published()}
        first, second, reader = [await h.display(address, "home") for address in (FIRST, SECOND, READER)]
        for wall in (first, second):
            who = ["Alder, Mx · R7", "Hall", None]
            assert _people(of_type(wall.drain(), "snapshot")[-1]["model"]) == ("Sample West", who, who)
        messages = reader.drain()
        assert _people(of_type(messages, "snapshot")[-1]["model"]) == ("6-day rotation", [None] * 3, [None] * 3)
        # What is left: the subjects with their times, the day off with its reason, and the sources.
        told = json.dumps(messages, ensure_ascii=False)
        assert not [word for word in SECRETS if word in told]
        for word in ("Science", "Lunch", "8:15–9:05 AM", "Made-up Day", "Updated Mar 10, 5:00 AM · Calendar ✓"):
            assert word in told

        # A later publication comes as a change, by the same rule.
        h.ha.push_raw_event({"c": {SCHEDULE: {"+": {"a": _published("Birch, Mx")}}}})
        await h.clock.advance(0)
        for wall in (first, second):
            assert _people(of_type(wall.drain(), "diff")[-1]["changes"])[1][0] == "Birch, Mx · R7"
        told = json.dumps(reader.drain(), ensure_ascii=False)
        assert not [word for word in SECRETS if word in told]


@pytest.mark.parametrize("school", ["Sample West", "West · 6-day rotation", "Updated · West", "6-day rotation", "", None])
def test_no_name_of_a_school_survives_in_the_line(school: str | None) -> None:
    attrs = _published() | {"school": school}
    model = {"rotation": {"schoolUpdated": updated_line(attrs)}, "lunch": {"schoolUpdated": "Updated Mar 10, 5:00 AM"}, "gone": None}
    hide_people(model)
    assert model == {
        "rotation": {"schoolUpdated": "6-day rotation · Updated Mar 10, 5:00 AM · Calendar ✓"}, "lunch": {"schoolUpdated": "Updated Mar 10, 5:00 AM"},
        "gone": None,
    }


def test_hiding_people_changes_only_a_copy() -> None:
    row = {
        "schoolDays": [{"date": "2025-03-10", "classes": [{"name": "Science", "who": "Alder"}]}, {"date": "2025-03-11", "note": "Off"}],
        "scheduleCycle": {"status": "normal", "periods": 1, "days": [[{"name": "Science", "who": "Alder"}], []]},
    }
    before, model = json.dumps(row), {"rotation": row}
    hide_people(model)
    assert json.dumps(row) == before
    assert model == {"rotation": {
        "schoolDays": [{"date": "2025-03-10", "classes": [{"name": "Science"}]}, {"date": "2025-03-11", "note": "Off"}],
        "scheduleCycle": {"status": "normal", "periods": 1, "days": [[{"name": "Science"}], []]},
    }}
