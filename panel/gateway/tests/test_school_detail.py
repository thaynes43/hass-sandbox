"""School detail uses the same policy gates as the Home summary."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest

from panel_gateway.connected import load_policy, project_view
from tests.test_home_summary import (
    MENU,
    PICKER,
    SCHEDULE,
    SEASON,
    SELECTED,
    _config,
    _school_attributes,
)


def test_detail_visibility_and_independent_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2025, 6, 28, 12, tzinfo=UTC)
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    policy = load_policy(_config(SEASON))
    states = {MENU: "ok", PICKER: SELECTED, SEASON: "on", SCHEDULE: "ok"}
    attributes = _school_attributes()
    model = project_view(policy, "home", states, attributes)
    assert model["lunch"]["schoolDays"] == [
        {"title": "Sample West", "date": "2025-06-30", "text": "Pasta", "status": "normal"},
    ]
    # That day is a Saturday. The next one with a class follows it.
    saturday, sunday, monday = model["rotation"]["schoolDays"]
    assert (saturday["title"], sunday["title"], monday["text"]) == ("No school", "No school", "Gym")
    summer = project_view(policy, "home", {**states, SEASON: "off"}, attributes)
    for hidden in ("Private diagnostic", PICKER, SEASON):
        assert hidden not in str(model) and hidden not in str(summer)
    for shown in (model, summer):
        # The sheets have what the dashboard's own popups have: a school nobody selected, under its
        # own tab, and a period that the card leaves out, muted.
        (other,) = [school for school in shown["lunch"]["lunchMenus"]["schools"] if school["title"] == "Unselected School"]
        assert other == {"title": "Unselected School", "status": "normal", "days": [], "other": True}
        assert [(row["name"], row.get("quiet")) for row in shown["rotation"]["schoolDays"][2]["classes"]] == [
            ("Gym", None), ("Hidden Period", True),
        ]
        # Home, the week and every summary leave both out.
        for key, private in (("lunch", "Unselected"), ("rotation", "Hidden Period")):
            assert private not in str(shown[key]["state"])
            assert not any(private in row["text"] + row["title"] for row in shown[key]["schoolDays"])
    for changed in ({SEASON: "unknown"}, {SEASON: "unavailable"}, {MENU: "unknown", SCHEDULE: "unavailable"}):
        assert "schoolDays" not in str(project_view(policy, "home", {**states, **changed}, attributes))
    # Out of season the same visible listings stay, marked, without a summary.
    for key in ("lunch", "rotation"):
        assert summer[key]["state"] is None and "schoolOut" not in summer[key]
        assert summer[key]["schoolDays"] == model[key]["schoolDays"]
    hidden_menu = project_view(policy, "home", {**states, PICKER: "[]"}, attributes)
    assert "schoolDays" not in hidden_menu["lunch"]
    assert hidden_menu["rotation"] == model["rotation"]


def test_hidden_values_are_absent_even_from_the_compact_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2025, 6, 28, 12, tzinfo=UTC)
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    policy = load_policy(_config(SEASON))
    states = {MENU: "ok", PICKER: SELECTED, SEASON: "on", SCHEDULE: "ok"}
    attrs = _school_attributes()
    school = attrs[MENU]["schools"][1]
    day = school["days"][0]
    for row in (school, day, day["items"][0]):
        row["hidden"] = True
        assert "Pasta" not in str(project_view(policy, "home", states, attrs))
        del row["hidden"]
    attrs[SCHEDULE].pop("days")
    attrs[SCHEDULE]["today"]["classes"] = [
        {"short": "Hidden", "hidden": "TRUE"}, {"short": "sensor.school_02"}, {"short": "Music"},
    ]
    model = project_view(policy, "home", states, attrs)
    assert "Hidden" not in str(model) and "sensor.school_02" not in str(model)
    assert [row["text"] for row in model["rotation"]["schoolDays"] if row["text"] != "No classes."] == ["Music"]


@pytest.mark.parametrize("source", ["ok", "error", "stale", "failed", "unknown", "unavailable", "", None])
def test_lunch_rows_never_come_without_the_menus(monkeypatch: pytest.MonkeyPatch, source: str | None) -> None:
    """The sheet draws the menus alone. It has no view of its own for rows that would come without them."""
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2025, 6, 28, 12, tzinfo=UTC)
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    policy = load_policy(_config(SEASON))
    day = {"year": 2025, "month": 6, "day": 30, "items": [{"role": "option", "name": "Pasta"}]}
    west = {"name": "Sample West", "days": [day]}
    published: list[Any] = [
        [west],
        [{**west, "fetch_status": "error"}],  # A failed fetch keeps the last menus.
        [{**west, "days": []}, {"name": "Sample East", "days": [day]}],  # One selected school without a menu.
        [{"name": "Sample East", "days": [day]}],
        [{**west, "days": [{**day, "items": []}]}],
        [{**west, "days": [{**day, "items": [{"role": "secret", "name": "Pasta"}]}]}],  # Not to be read.
        [{**west, "days": [{**day, "month": 7, "day": 30}]}],  # An empty week, and a menu in the next month.
        [{**west, "days": None}], [{"name": "Sample West"}], [west, west], [{**west, "hidden": True}],
        [{**west, "name": "Sample West " + "x" * 80}], [None, "Sample West", west], [], None, "Sample West",
    ]
    rows = 0
    for schools in published:
        for selection in (SELECTED, '["Sample West", "Sample East"]', '["Gone"]', "[]", "", "unknown", None):
            for season in ("on", "off", "unknown", None):
                # A state that has not arrived is what the gateway has right after a restart.
                states = {entity: state for entity, state in ((MENU, source), (PICKER, selection), (SEASON, season)) if state is not None}
                attributes = {} if schools is None else {MENU: {"schools": schools, "show_tomorrow_after": "15:30:00"}}
                lunch = project_view(policy, "home", states, attributes)["lunch"]
                if "schoolDays" in lunch:
                    rows += 1
                    assert any(school["days"] for school in lunch["lunchMenus"]["schools"])
    # Rows exist only for a source that has published, so the check above has seen some.
    assert bool(rows) is (source in ("ok", "error"))
