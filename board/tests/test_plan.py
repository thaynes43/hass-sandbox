"""One file says what a house wants. A slip in it is an error and not a card that is missing."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

import pytest

from boardkeeper.ai.memory import Memory
from boardkeeper.ai.stock import Stock, Topic
from boardkeeper.ai.studio import Studio
from boardkeeper.card import Setting
from boardkeeper.house import Event, House, Weather
from boardkeeper.plan import Calendar, Making, Plan, read
from boardkeeper.sources.drawings import Drawings
from boardkeeper.sources.school import Departure
from boardkeeper.sources.shelf import Shelf
from boardkeeper.store import Store
from tests.day import MORNING
from tests.test_studio import studio, words

EXAMPLE = (Path(__file__).resolve().parents[1] / "example.toml").read_text()
LEAST = 'zone = "America/New_York"\n[home_assistant]\naddress = "a"\nweather = "weather.home"\n'


def keys(plan: Plan) -> list[str]:
    return [source.key for source in plan.sources(House(), Store(":memory:"), Studio(None, Memory(lambda known: None, lambda: MORNING)))]


def test_the_example_has_all_there_is() -> None:
    plan = read(EXAMPLE)
    assert keys(plan) == [
        "clock", "weather", "quote", "riddle", "drawings", "messages", "agenda family", "today family", "birthday family", "sleeps family",
        "agenda chores", "today holidays", "sleeps holidays", "reminder", "school", "ai message", "ai picture"]
    names = [source.name for source in plan.sources(House(), Store(":memory:"), Studio(None, Memory(lambda known: None, lambda: MORNING)))]
    assert len(set(names)) == len(names), "whoever turns one of them off must know which"
    assert plan.quiet == (time(22), time(6)) and plan.settings["riddle"] == Setting(rest=timedelta(hours=3), hours=(time(15, 30), time(20)))
    assert plan.calendars[1] == Calendar("chores", "calendar.chores", "Chores", ("agenda", "reminder"), days=2) and plan.schools == ("Hillside",)
    reader = plan.reader("a token")
    assert (reader.token, reader.weather, reader.school, reader.menus) == ("a token", "weather.home", "sensor.school_days", "sensor.school_menus")
    assert (reader.calendars, reader.schools) == ({"family": "calendar.family", "chores": "calendar.chores", "holidays": "calendar.holidays"}, ("Hillside",))


def cards(plan: Plan, house: House, now: datetime) -> dict[str, str]:
    offers = [source.offer(now, {}) for source in plan.sources(house, Store(":memory:"), Studio(None, Memory(lambda known: None, lambda: MORNING)))]
    return {card.source: card.title for card in offers if card}


def test_the_weather_comes_when_this_house_looks_for_it() -> None:
    house, text = House(Weather("Clear", 68, 72, 55, 45, 8.0, MORNING)), EXAMPLE.split("[calendars", 1)[0]
    for hour, there in ((7, True), (15, True), (18, False)):
        assert ("weather" in cards(read(text), house, MORNING.replace(hour=hour, minute=30))) is there
    text = text.replace("[15:00:00, 16:30:00]", "[17:00:00, 19:00:00]")
    for hour, there in ((7, True), (15, False), (18, True)):
        assert ("weather" in cards(read(text), house, MORNING.replace(hour=hour, minute=30))) is there


def test_what_starts_together_in_two_calendars_is_one_reminder() -> None:
    def event(title: str) -> tuple[Event, ...]:
        return (Event(title, MORNING + timedelta(minutes=20), MORNING + timedelta(hours=1)),)

    house = House(calendars={"family": event("Chess"), "chores": event("Water the plants"), "holidays": event("Halloween")})
    assert cards(read(EXAMPLE.split("[school]")[0]), house, MORNING)["reminder"] == "Chess · Water the plants"
    assert "reminder" not in cards(read(EXAMPLE.split("[school]")[0].replace(', "reminder"', "")), house, MORNING)


def test_a_saved_message_does_not_go_on_after_something_else() -> None:
    shelf = next(source for source in read(LEAST).sources(House(), Store(":memory:"), Studio(None, Memory(lambda known: None, lambda: MORNING))) if source.key == "messages")
    assert isinstance(shelf, Shelf) and shelf.returns == 0 and Drawings().returns == 1


def test_each_calendar_looks_as_far_ahead_as_it_says_and_counts_to_its_own_days() -> None:
    def event(title: str, days: int) -> tuple[Event, ...]:
        return (Event(title, MORNING + timedelta(days=days), MORNING + timedelta(days=days, hours=1)),)

    house = House(calendars={"family": event("Chess", 5), "chores": event("Water the plants", 3), "holidays": (*event("Halloween", 9), *event("Birthday of the old king", 2))},
                  weather=Weather("Clear", 68, 72, 55, 45, 8.0, MORNING))  # fmt: skip
    text = EXAMPLE.replace("[school]", "[schools]", 1).split("[schools]")[0]
    told = cards(read(text), house, MORNING)
    assert "agenda family" in told and "agenda chores" not in told and told["sleeps holidays"] == "9 sleeps: Halloween"
    assert "agenda chores" in cards(read(text.replace("days = 2 ", "days = 3 ")), house, MORNING)


def test_what_the_ai_makes_by_itself_is_in_the_plan_and_its_key_is_not() -> None:
    plan = read(EXAMPLE)
    assert plan.ai and plan.ai.messages == (Topic("a joke that a child can tell"), Topic("a true and surprising fact about an animal"), Topic("the pool", ("Water",)))
    assert plan.ai.pictures == (Topic("something that fits this month"),) and plan.reader("a token").values == {"Water": "sensor.pool_water"}
    assert read(LEAST).reader("a token").values == {} and read(LEAST + '[ai]\naddress = "a"').ai == Making("a")


def test_messages_and_pictures_have_their_own_topics_and_their_own_piece() -> None:
    plan, store, (make, _, _, _) = read(EXAMPLE), Store(":memory:"), studio(words("A cat can sleep"))

    def stocks() -> list[Stock]:
        return [source for source in plan.sources(House(), store, make) if isinstance(source, Stock)]

    message, picture = stocks()
    assert plan.ai and (message.topics, picture.topics) == (plan.ai.messages, plan.ai.pictures)
    message.make(MORNING, {})
    assert [card and card.title for card in (one.offer(MORNING, {}) for one in stocks())] == ["A cat can sleep", None]


def test_a_house_with_the_weather_only_has_a_board_too() -> None:
    plan = read(LEAST)
    assert keys(plan) == ["clock", "weather", "quote", "riddle", "drawings", "messages"] and plan.quiet is None and plan.old == ""


def test_all_schools_can_be_named_and_the_card_can_know_when_an_early_day_ends() -> None:
    text = EXAMPLE.replace("# schools", "schools").replace("# early", "early", 1).replace('{ "Lunch" = "Hillside" }', '{ "Lunch" = "Hillside" }\nbefore = 40')
    plan = read(text)
    assert plan.schools == ("Hillside", "Lakeside") and plan.lessons == {
        "calendar": "family", "departures": (Departure(time(7, 30), lunch={"Lunch": "Hillside"}, early=time(12, 30)),), "before": timedelta(minutes=40)}
    assert "school" in keys(plan)


def test_a_time_that_is_none_is_found_at_once_and_not_on_the_first_early_day() -> None:
    for old, new in (("# early = 12:30:00", 'early = "12:30"'), ("\nleave =", '\nhome = "16:00"\nleave ='), ("\nleave = 07:30:00", '\nleave = "7:30"')):
        with pytest.raises(AttributeError, match="tzinfo"):
            read(EXAMPLE.replace(old, new, 1))


@pytest.mark.parametrize("old, new, reason", [
    ("quiet =", "quite =", "quite"), ("weather =", "wether =", "weather"), ("menus =", "menu =", "menu"), ('gives = ["agenda", "reminder"]', 'gives = ["agendas"]', "agendas"),
    ('name = "Chores"', 'name = "Chores"\ncolor = "red"', "color"), ("\nleave =", "\nleaves =", "leaves"), ('calendar = "family"', 'calendar = "work"', "one of the calendars"),
    ("[settings.riddle]", "[settings.riddles]", "riddles"), ('fun = ["riddle"', 'fun = ["joke"', "joke"), ("rest = 360", "pause = 360", "pause"), ("rest = 360", "rest = -5", "rest"),
    ("rest = 360", "minutes = 0", "time"), ("days = 2", "day = 2", "day"), ("days = 2", "days = 0", "ahead"), ("count_to = [\"Halloween\"", "count_to = [\"-\"", "counts"),
    ("weather_times = [[07:00:00, 08:30:00]", "weather_times = [[07:00:00, 07:00:00]", "from and to"), ("weather_times =", "weather_time =", "weather_time"), ("quiet = [22:00:00, 06:00:00]", "quiet = [22:00:00, 6]", "replace|tzinfo|int"), ("quiet = [22:00:00, 06:00:00]", "quiet = [01:00:00]", "values to unpack"), ("America/New_York", "America/Nowhere", "Nowhere"),
    ("messages = [\"a joke", "message = [\"a joke", "message"), ('"the pool" = ["Water"]', '"the pool" = ["Wind"]', "Wind"), ('address = "https', 'adress = "https', "adress")])
def test_a_slip_is_an_error_that_names_it(old: str, new: str, reason: str) -> None:
    assert EXAMPLE.count(old) == 1
    with pytest.raises((AttributeError, LookupError, ValueError), match=reason):
        keys(read(EXAMPLE.replace(old, new)))


def test_there_is_no_place_for_a_secret() -> None:
    with pytest.raises(ValueError, match="token"):
        read(LEAST + 'token = "abc"\n')
