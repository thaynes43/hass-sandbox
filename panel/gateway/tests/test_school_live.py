"""The school cards as a display receives them: through the running gateway, not through ``project_view``."""

from __future__ import annotations

import random
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.gateway import Gateway
from panel_gateway.school_card import hide_people
from panel_gateway.server import create_app
from tests.fakes import FakeClock, MockHA, PanelClient
from tests.harness import Harness, async_test, make_config, of_type
from tests.test_home_summary import (
    MENU,
    PICKER,
    SCHEDULE,
    SEASON,
    SELECTED,
    _config,
    _school_attributes,
)
from tests.test_schedule_glance import _published

NOW = datetime(2025, 3, 10, 8, tzinfo=ZoneInfo("America/New_York"))


def _attributes() -> dict[str, dict[str, Any]]:
    """Made-up publishers on one school day."""
    attributes = _school_attributes(day=10)
    attributes[MENU]["schools"][1]["days"][0]["month"] = 3
    return attributes | {SCHEDULE: _published()}


STATES = {MENU: "ok", PICKER: SELECTED, SEASON: "on", SCHEDULE: "ok"}


class SchoolHarness(Harness):
    def __init__(self, states: Mapping[str, str]) -> None:
        self.clock = FakeClock()
        self.ha = MockHA(dict(states))
        self.ha.attributes.update(_attributes())
        self.config = make_config(load_policy(_config(SEASON)))
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7), wall=lambda: NOW)
        self.app = create_app(self.gateway)
        self.clients: list[PanelClient] = []


async def _received(states: Mapping[str, str]) -> dict[str, Any]:
    async with SchoolHarness(states) as h:
        home = await h.client()
        model: dict[str, Any] = of_type(home.drain(), "snapshot")[-1]["model"]
        return model


@pytest.fixture(autouse=True)
def _today(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)


@async_test
async def test_a_display_receives_both_ready_cards() -> None:
    model = await _received(STATES)
    lunch, schedule = model["lunch"]["schoolCard"], model["rotation"]["schoolCard"]
    assert (lunch["today"], lunch["when"], lunch["title"]) == ("2025-03-10", "Today · ", "Monday, March 10")
    assert [(row["title"], row["text"]) for row in lunch["rows"]] == [("Sample West", "Pasta")]
    assert schedule["today"] == "2025-03-10" and [(row["when"], row["day"]) for row in schedule["rows"]] == [("Today", 2), ("Tomorrow", 3)]


@async_test
async def test_a_display_is_told_when_the_season_is_off_or_a_publisher_is_lost() -> None:
    off = await _received({**STATES, SEASON: "off"})
    assert off["lunch"]["schoolCard"]["when"].startswith("No school today")
    assert off["rotation"]["schoolCard"]["rows"][0]["text"] == "No school"
    lost = await _received({**STATES, MENU: "unavailable", SCHEDULE: "unavailable"})
    for key in ("lunch", "rotation"):
        assert lost[key]["schoolCard"]["note"] == f"{lost[key]['label']} is not updating"
        assert lost[key]["schoolCard"]["rows"] == []


@async_test
async def test_the_running_gateway_and_project_view_give_the_same_home() -> None:
    """Tests and tools read ``project_view``. A card that only one of the two knows is a card nobody sees."""
    policy = load_policy(_config(SEASON))
    cases: list[dict[str, str]] = [
        {}, {SEASON: "off"}, {SEASON: "unknown"}, {MENU: "unavailable"},
        {SCHEDULE: "partial"}, {SCHEDULE: "unavailable", SEASON: "off"},
    ]
    for changes in cases:
        states = {**STATES, **changes}
        shared = project_view(policy, "home", states, _attributes())
        hide_people(shared)  # This display may only look. tests/test_school_people.py has one that may act.
        assert await _received(states) == shared, changes
        assert "schoolOut" not in str(await _received(states))
