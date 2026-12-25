"""One file says what a house wants. A slip in it is an error and not a card that is missing."""

from __future__ import annotations

from datetime import time, timedelta
from pathlib import Path

import pytest

from boardkeeper.card import Setting
from boardkeeper.house import House
from boardkeeper.plan import Calendar, Plan, read
from boardkeeper.store import Store

EXAMPLE = (Path(__file__).resolve().parents[1] / "example.toml").read_text()
LEAST = 'zone = "America/New_York"\n[home_assistant]\naddress = "a"\nweather = "weather.home"\n'


def keys(plan: Plan) -> list[str]:
    return [source.key for source in plan.sources(House(), Store(":memory:"))]


def test_the_example_has_all_there_is() -> None:
    plan = read(EXAMPLE)
    assert keys(plan) == [
        "clock", "weather", "quote", "riddle", "drawings", "messages", "agenda family", "today family", "reminder family", "birthday family", "sleeps family",
        "agenda chores", "reminder chores", "school"]
    assert plan.quiet == (time(22), time(6)) and plan.settings["riddle"] == Setting(rest=timedelta(hours=3), hours=(time(15, 30), time(20)))
    assert plan.calendars[1] == Calendar("chores", "calendar.chores", "Chores", ("agenda", "reminder")) and plan.schools == ("Hillside",)
    reader = plan.reader("a token")
    assert (reader.token, reader.weather, reader.school, reader.menus) == ("a token", "weather.home", "sensor.school_days", "sensor.school_menus")
    assert (reader.calendars, reader.schools) == ({"family": "calendar.family", "chores": "calendar.chores"}, ("Hillside",))


def test_a_house_with_the_weather_only_has_a_board_too() -> None:
    plan = read(LEAST)
    assert keys(plan) == ["clock", "weather", "quote", "riddle", "drawings", "messages"] and plan.quiet is None and plan.old == ""


def test_all_schools_can_be_named_and_the_card_can_know_when_an_early_day_ends() -> None:
    text = EXAMPLE.replace("# schools", "schools").replace("# early", "early").replace('{ "Lunch" = "Hillside" }', '{ "Lunch" = "Hillside" }\nbefore = 40')
    plan = read(text)
    assert plan.schools == ("Hillside", "Lakeside") and plan.lessons == {
        "calendar": "family", "leave": time(7, 30), "lunch": {"Lunch": "Hillside"}, "early": time(12, 30), "before": timedelta(minutes=40)}
    assert "school" in keys(plan)


@pytest.mark.parametrize("old, new, reason", [
    ("quiet =", "quite =", "quite"), ("weather =", "wether =", "weather"), ("menus =", "menu =", "menu"), ('gives = ["agenda", "reminder"]', 'gives = ["agendas"]', "agendas"),
    ('name = "Chores"', 'name = "Chores"\ncolor = "red"', "color"), ("leave =", "leaves =", "leaves"), ('calendar = "family"', 'calendar = "work"', "one of the calendars"),
    ("[settings.riddle]", "[settings.riddles]", "riddles"), ('fun = ["riddle"', 'fun = ["joke"', "joke"), ("rest = 360", "pause = 360", "pause"), ("rest = 360", "rest = -5", "rest"),
    ("rest = 360", "minutes = 0", "time"), ("quiet = [22:00:00, 06:00:00]", "quiet = [22:00:00, 6]", "replace|tzinfo|int"), ("quiet = [22:00:00, 06:00:00]", "quiet = [01:00:00]", "values to unpack"), ("America/New_York", "America/Nowhere", "Nowhere")])
def test_a_slip_is_an_error_that_names_it(old: str, new: str, reason: str) -> None:
    assert EXAMPLE.count(old) == 1
    with pytest.raises((AttributeError, LookupError, ValueError), match=reason):
        keys(read(EXAMPLE.replace(old, new)))


def test_there_is_no_place_for_a_secret() -> None:
    with pytest.raises(ValueError, match="token"):
        read(LEAST + 'token = "abc"\n')
