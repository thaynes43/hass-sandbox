"""School detail uses the same policy gates as the Home summary."""

from datetime import UTC, datetime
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
