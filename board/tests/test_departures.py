"""Two children who leave one after the other: each has an own card with the own name, time and lunch. A child of six reads it, so nothing on it is about the
other one. The times, the names, the schools and the dishes are made up."""

from __future__ import annotations

import re
from datetime import date, time, timedelta
from pathlib import Path

import pytest

from boardkeeper.card import Setting
from boardkeeper.core import State
from boardkeeper.house import Event, House, Menu, NoSchool, SchoolDay, Weather
from boardkeeper.plan import read
from boardkeeper.sources.calendar import Reminder
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.quote import Quote
from boardkeeper.sources.riddle import Riddle
from boardkeeper.sources.school import LAST, Departure, School
from tests.day import MORNING, Day, message
from tests.test_no_school import Snow
from tests.test_plan import EXAMPLE, keys
from tests.test_school import BOOK, DAYS, EVENING, MIDNIGHT, NOW, OFF, OPEN, PIANO, SOCCER, TODAY, all_day, menu, said, told

ROBO = Departure(time(7, 30), "Robo", "leave", {"Lunch": "Hillside"}, ("Acorn",), time(12, 30))
NOODLE = Departure(time(8, 10), "Noodle", "bus", {"Lunch": "Lakeside"}, ("B", "Birch"), time(11, 45))
#: From here on the second card is there.
THEN = NOW.replace(hour=7, minute=30)
TOMORROW = TODAY + DAYS
EARLY = SchoolDay(True, "Early Release")
Kitchen = dict[date, Menu]


def two(*days: SchoolDay | None, events: tuple[Event, ...] = (), weather: Weather | None = None, hill: Kitchen | None = None, lake: Kitchen | None = None) -> School:
    """Robo leaves for Hillside at 7:30, and the bus of Noodle to Lakeside comes at 8:10."""
    known = {TODAY + away * DAYS: day for away, day in enumerate(days) if day}
    return School(House(weather, {"family": events}, known, {"Hillside": hill or {}, "Lakeside": lake or {}}), "family", [NOODLE, ROBO])


def test_each_child_has_an_own_card_until_it_leaves() -> None:
    cold = Weather("Clear", 30, 60, 40, 50, 3, NOW)
    source = two(OPEN, events=(SOCCER, BOOK), weather=cold, hill=menu("Star Puffs, Leaves"), lake=menu("Moon Rings"))
    rest = ["o.WEAR.....HAT,.GLOVES", "b.........LIBRARY.BOOK", "y.4PM...........SOCCER"]
    first, second = source.offer(NOW, {}), source.offer(THEN, {})
    assert said(first) == ["v.ROBO......LEAVE.7:30", "v" * 22, "g.LUNCH.....STAR.PUFFS", *rest]
    assert said(second) == ["w.NOODLE......BUS.8:10", "w" * 22, "g.LUNCH.....MOON.RINGS", *rest]
    assert first and second and (first.title, second.title) == ("School day: Robo", "School day: Noodle")
    assert (first.about, second.about) == ("Until it is time to leave", "Until the bus comes")
    assert (first.fresh_until, second.fresh_until) == (THEN, NOW.replace(hour=8, minute=10)) and first.firm == second.firm == LAST


def test_the_second_card_comes_when_the_first_has_left_and_nothing_comes_between() -> None:
    source = two(OPEN)
    ups = Day([Clock(), Quote(), Riddle(), source], state=State(MORNING - timedelta(minutes=10)))
    ups.run(90)
    assert [(minute, str(key).split()[2:3]) for minute, key, _ in ups.went_up if "school" in str(key)] == [(0, ["Robo"]), (30, ["Noodle"])]
    assert [minute for minute, _, _ in ups.went_up if minute >= 0] == [0, 30, 70]


@pytest.mark.parametrize("start, then", [
    (37, [(0, "Robo"), (7, "reminder"), (12, "Robo"), (30, "reminder"), (35, "Noodle"), (70, "clock")]),
    (80, [(0, "Robo"), (30, "Noodle"), (50, "reminder"), (55, "Noodle"), (70, "reminder"), (75, "clock")])])
def test_the_last_ten_minutes_before_each_of_them_belong_to_its_card(start: int, then: list[tuple[float, str]]) -> None:
    source = two(OPEN, events=(Event("Piano", MORNING + timedelta(minutes=start), MORNING + DAYS / 2),))
    day = Day([Clock(), source, Reminder(source.house, "family")])
    day.run(76)
    assert [(minute, name) for minute, key, _ in day.went_up for name in ("Robo", "Noodle", "reminder", "clock") if name in str(key)] == then


def test_a_card_that_rests_or_was_covered_does_not_cost_the_second_child_its_time() -> None:
    day = Day([Clock(), two(OPEN)], {"school": Setting(rest=timedelta(hours=8))})
    day.run(25)
    day.send(message("hello", 15, at=day.now))
    day.run(16)
    assert "Noodle" in str(day.shown)
    day.run(28)
    assert day.minute == 69 and "Noodle" in str(day.shown)


def test_the_second_card_is_not_the_first_one_again(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    snow.school.departures = [ROBO, NOODLE]
    snow.run(5)
    coming = [one for one in snow.keeper.next(snow.keeper.state) if one.card and one.card.source == "school"]
    assert [(f"{one.at:%H:%M}", one.card and one.card.title, snow.keeper.again(one)) for one in coming] == [("07:30", "School day: Noodle", False)]
    snow.keeper.look("school", coming[0].card.key if coming[0].card else "")
    assert snow.words[0] == "NOODLE      BUS 8 10", "somebody wants to see it now"
    assert snow.run(1.25)[0] == "ROBO      LEAVE 7 30"


def at(hour: int, title: str) -> Event:
    return Event(title, NOW.replace(hour=hour, minute=0), NOW.replace(hour=hour + 1))


def test_what_only_the_other_child_has_goes_before_the_own_lunch() -> None:
    """With room it is there. On the own card nobody needs the own name."""
    events = at(14, "Library club"), at(15, "Robo swimming"), at(16, "Noodle: chess"), at(17, "Robo and Noodle dance")
    source = two(OPEN, events=events[1:], hill=menu("Star Puffs"), lake=menu("Moon Rings"))
    assert said(source.offer(NOW, {}))[1:] == ["g.LUNCH.....STAR.PUFFS", "y.3PM.........SWIMMING", "y.4PM....NOODLE:.CHESS", "y.5PM..ROBO.AND.NOODLE", "y................DANCE"]
    source = two(OPEN, events=events, hill=menu("Star Puffs"), lake=menu("Moon Rings"))
    both = ["y.5PM..ROBO.AND.NOODLE", "y................DANCE"]
    assert said(source.offer(NOW, {}))[1:] == ["g.LUNCH.....STAR.PUFFS", "y.2PM.....LIBRARY.CLUB", "y.3PM.........SWIMMING", *both]
    assert said(source.offer(THEN, {}))[1:] == ["g.LUNCH.....MOON.RINGS", "y.2PM.....LIBRARY.CLUB", "y.4PM............CHESS", *both]


@pytest.mark.parametrize("title, own", [("Robo’s party", "ROBO'S PARTY"), ("Robo - swim", "SWIM"), ("Robot club", "ROBOT CLUB"), ("Robo", "ROBO"), ("Robo & Pickle", "ROBO & PICKLE"), ("Robo Noodle", "ROBO NOODLE")])
def test_the_own_name_is_left_out_only_if_the_rest_says_all(title: str, own: str) -> None:
    assert said(two(OPEN, events=(at(16, title),)).offer(NOW, {}))[-1] == f"y.4PM{own.replace(' ', '.').rjust(17, '.')}"


@pytest.mark.parametrize("dish, rows", [
    ("Ribbons with Starballs", ["g.LUNCH........RIBBONS"]), ("Extra Crunchy Moon Pie", []), ("Star Puffs or Rocket Puffs", ["g.LUNCH.....STAR.PUFFS"])])
def test_a_lunch_of_two_lines_is_made_shorter_before_it_goes(dish: str, rows: list[str]) -> None:
    events = tuple(at(hour, f"Club {hour}") for hour in range(12, 16))
    assert [row for row in said(two(OPEN, events=events, hill=menu(dish)).offer(NOW, {})) if row[0] == "g"] == rows
    assert len([row for row in said(two(OPEN, events=events[:3], hill=menu(dish)).offer(NOW, {})) if row[0] == "g"]) == 2


# In the evening


def test_in_the_evening_both_have_their_time_and_their_lunch() -> None:
    source = two(OPEN, OPEN, events=(PIANO,), hill=menu("Star Puffs", day=TOMORROW), lake=menu("Moon Rings", day=TOMORROW))
    card = source.offer(EVENING, {})
    assert said(card) == [
        ".TOMORROW.IS.TUESDAY..", "v.ROBO......LEAVE.7:30", "g.LUNCH.....STAR.PUFFS", "w.NOODLE......BUS.8:10", "g.LUNCH.....MOON.RINGS", "y.3PM............PIANO"]
    assert card and card.title == "School day"
    assert told(two(OPEN, OPEN).offer(EVENING, {})) == ["TOMORROW IS TUESDAY", "v ROBO      LEAVE 7:30", "w NOODLE      BUS 8:10"]


@pytest.mark.parametrize("events, note, rows", [
    (2, "", ["g.ROBO......STAR.PUFFS", "g.NOODLE....MOON.RINGS", "y.3PM............PIANO", "b.........LIBRARY.BOOK"]),
    (2, "Early Release", ["g.ROBO......STAR.PUFFS", "g.NOODLE....MOON.RINGS", "b.........LIBRARY.BOOK", "y.3PM............PIANO"]),
    (4, "Early Release", ["b.............SWIM.BAG", "b.........LIBRARY.BOOK", "b...............PAINTS", "y.3PM............PIANO"]),
    (3, "Early Release", ["g.ROBO......STAR.PUFFS", "b.............SWIM.BAG", "b.........LIBRARY.BOOK", "y.3PM............PIANO"])])
def test_with_less_room_the_lunch_has_the_name_and_then_the_first_child_goes_first(events: int, note: str, rows: list[str]) -> None:
    whole = (all_day("Library book", 1), PIANO, all_day("Swim bag", 1), all_day("Paints", 1))
    card = said(two(OPEN, SchoolDay(True, note), events=whole[:events], hill=menu("Star Puffs", day=TOMORROW), lake=menu("Moon Rings", day=TOMORROW)).offer(EVENING, {}))
    assert sorted(card[1 + bool(note) :]) == sorted(rows)


def test_in_the_evening_what_a_child_has_keeps_its_name() -> None:
    swim = Event("Noodle swimming", PIANO.start, PIANO.end)
    for more in ((), (all_day("Robo: no school", 1),)):
        assert said(two(OPEN, OPEN, events=(swim, *more)).offer(EVENING, {}))[-1] == "y.3PM..NOODLE.SWIMMING"


def test_a_lunch_that_cannot_be_shorter_stays_with_the_other_one() -> None:
    kitchens = {TOMORROW: Menu(("Extra Crunchy Moon Pie",))}, {TOMORROW: Menu(("Ribbons with Starballs",))}
    card = said(two(OPEN, OPEN, events=(PIANO, all_day("Library book", 1)), hill=kitchens[0], lake=kitchens[1]).offer(EVENING, {}))
    assert card[1:4] == ["g.ROBO...EXTRA.CRUNCHY", "g.............MOON.PIE", "g.NOODLE.......RIBBONS"]


def test_if_there_is_room_for_one_of_them_it_is_the_first() -> None:
    clubs = tuple(all_day(f"Club {number}", 1) for number in range(4))
    assert said(two(OPEN, OPEN, events=clubs).offer(EVENING, {}))[1] == "v.ROBO......LEAVE.7:30"
    assert "ROBO" not in "".join(said(two(OPEN, OPEN, events=(*clubs, PIANO)).offer(EVENING, {})))


def test_rather_the_times_of_both_than_the_lunch_of_one() -> None:
    long = {TOMORROW: Menu(("Fluffy Cloud & Stardust, Leaves",))}
    card = said(two(OPEN, OPEN, events=(PIANO, all_day("Library book", 1)), hill=long, lake=long).offer(EVENING, {}))
    assert card[1:3] == ["v.ROBO......LEAVE.7:30", "w.NOODLE......BUS.8:10"] and len(card) == 5


# No school, an early release, a delay


def test_no_school_is_said_once_for_both() -> None:
    source = two(OFF, OPEN)
    card = source.offer(NOW, {})
    assert told(card) == ["NO SCHOOL", "TODAY!", "BACK TOMORROW"] and card and card.title == "School day" and source.offer(THEN, {}) is None
    assert told(two(OPEN, OFF).offer(EVENING, {})) == ["NO SCHOOL", "TOMORROW!"]


def test_an_early_release_has_the_time_of_each() -> None:
    source = two(EARLY, EARLY)
    assert [told(source.offer(at, {}))[1] for at in (NOW, THEN, EVENING)] == ["OUT EARLY AT 12:30", "OUT EARLY AT 11:45", "EARLY RELEASE"]
    source.departures = [Departure(one.at, one.name, one.word) for one in source.departures]
    assert [told(source.offer(at, {}))[1] for at in (NOW, THEN, EVENING)] == ["EARLY RELEASE"] * 3


def test_a_delay_takes_the_time_of_both_away() -> None:
    source = two(SchoolDay(True, "2 hour delay"), hill=menu("Star Puffs"), lake=menu("Moon Rings"))
    assert [told(source.offer(at, {}))[0] for at in (NOW, THEN)] == ["v ROBO", "w NOODLE"]
    assert [told(source.offer(at, {}))[1] for at in (NOW, THEN)] == ["2 HOUR DELAY"] * 2
    for source in (two(OPEN, events=(all_day("Snow day"),)), two(OPEN, hill=menu("Star Puffs", notice="2 hour delay")), two(OPEN, lake=menu("Moon Rings", notice="Late start"))):
        assert not [row for at in (NOW, THEN) for row in told(source.offer(at, {})) if "LEAVE" in row or "BUS" in row]


@pytest.mark.parametrize("minute, head", [(5, "ROBO      LEAVE 7 30"), (45, "NOODLE      BUS 8 10")])
def test_a_snow_day_that_somebody_says_is_for_both_and_can_be_taken_back(tmp_path: Path, minute: int, head: str) -> None:
    """In the time of the first card and in that of the second."""
    snow = Snow(tmp_path)
    snow.school.departures = [ROBO, NOODLE]
    before = snow.run(minute)
    assert before[0] == head
    snow.keeper.no_school(True)
    assert snow.words[:2] == ["NO SCHOOL", "TODAY!"]
    assert not [words for words in snow.plan.values() if any("LEAVE" in row or "BUS" in row for row in words)]
    snow.keeper.no_school(False)
    assert snow.words == before


# Only one of the two schools is closed


NO_NOODLE = [
    two(OPEN, hill=menu("Star Puffs"), lake=menu(notice="No School")), two(OPEN, hill=menu("Star Puffs"), lake=menu("No School")),
    two(OPEN, hill=menu("Star Puffs"), lake=menu("School closed")), two(None, hill=menu("Star Puffs"), lake=menu(notice="No school today")),
    *(two(OPEN, hill=menu("Star Puffs"), events=(all_day(title),)) for title in (
        "Noodle: no school", "No school for Noodle", "No School - Noodle", "No school Noodle", "Noodle’s no-school day", "Lakeside closed", "No school at Lakeside", "Birch school is closed"))]


@pytest.mark.parametrize("source", NO_NOODLE)
def test_if_only_one_school_is_closed_only_that_card_goes(source: School) -> None:
    known = bool(source.house.school)
    assert told(source.offer(NOW, {}))[0] == ("v ROBO      LEAVE 7:30" if known else "v ROBO") and "g.LUNCH.....STAR.PUFFS" in said(source.offer(NOW, {}))
    assert source.offer(THEN, {}) is None


def test_it_may_be_the_school_of_the_first_child_and_the_evening_knows_it_too() -> None:
    source = two(OPEN, OPEN, events=(all_day("Robo: no school", 0, 2),), lake={**menu("Moon Rings"), **menu("Rocket Rings", day=TOMORROW)})
    assert source.offer(NOW, {}) is None and told(source.offer(THEN, {}))[0] == "w NOODLE      BUS 8:10"
    assert said(source.offer(EVENING, {}))[1:] == ["w.NOODLE......BUS.8:10", "g.LUNCH...ROCKET.RINGS", "b......ROBO:.NO.SCHOOL"]


@pytest.mark.parametrize("title", ["Noodle: no school bus", "Noodle: no school lunch", "Noodle: no school on Friday", "Noodle: no school tomorrow", "No school for Noodle on Friday", "Noodle: no school (Friday)", "No school for Noodle Jan 9", "Noodle: late start", "Lakeside kitchen closed"])
def test_what_is_not_certain_takes_only_the_time_of_this_child_away(title: str) -> None:
    source = two(OPEN, events=(all_day(title),))
    assert told(source.offer(NOW, {}))[0] == "v ROBO      LEAVE 7:30" and told(source.offer(THEN, {}))[0] == "w NOODLE"


@pytest.mark.parametrize("source", [
    two(OPEN, lake=menu(notice="No School")), two(OPEN, hill=menu("Star Puffs"), lake=menu(notice="Kitchen closed")), two(OPEN, hill=menu("Star Puffs"), lake=menu(notice="No school lunch")),
    two(OPEN, hill=menu("No School"), lake=menu("No School")), two(OPEN, events=(all_day("No school for Robo and Noodle"),)), two(OPEN, events=(all_day("No school"),)), two(OPEN, events=(all_day("Team B: day off"),))])
def test_if_nobody_knows_whether_it_is_only_one_the_card_says_less_for_both(source: School) -> None:
    for at, line in ((NOW, "LEAVE"), (THEN, "BUS")):
        assert line not in "".join(told(source.offer(at, {}))) and "NO SCHOOL TODAY" not in " ".join(told(source.offer(at, {})))


def test_a_day_off_in_the_calendar_is_for_the_school_that_does_not_cook() -> None:
    source = two(OFF, events=(SOCCER,), lake=menu("Moon Rings"))
    assert source.offer(NOW, {}) is None and told(source.offer(THEN, {})) == ["w NOODLE", "w" * 22, "4PM           SOCCER"]


def test_a_card_that_hangs_there_follows_what_the_calendar_says_now() -> None:
    source = two(OPEN, hill=menu("Star Puffs"))
    day = Day([Clock(), source])
    day.run(35)
    source.house.calendars = {"family": (all_day("Noodle: no school"),)}
    day.run(1)
    assert "Noodle" in str(day.went_up[-2][1]) and day.shown == "clock"
    source.house.calendars, source.house.school = {"family": ()}, {TODAY: OFF}
    assert source.offer(day.now, {}) is None


# The buildings of a school


@pytest.mark.parametrize("hill, lake, lunches", [
    (["Acorn:  Star Puffs, Dots", "Birch:  Moss Box"], ["A/C Fern", "B/D/E  Rocket Rings"], ["STAR PUFFS", "ROCKET RINGS"]),
    (["Birch: Moss Box"], ["A/C Fern", "D/E  Rocket Rings"], ["", ""]),
    (["MAY MANAGERS' CHOICE:  ACORN: Comets, Dip, BIRCH: Clouds"], ["MAY MANAGERS' CHOICE:  ACORN: Comets, Dip, OAK AND BIRCH: Clouds, Dip"], ["COMETS", "CLOUDS"])])
def test_each_child_has_the_lunch_of_its_building(hill: list[str], lake: list[str], lunches: list[str]) -> None:
    source = two(OPEN, hill=menu(*hill), lake=menu(*lake))
    found = [[row.removeprefix("g LUNCH").strip() for row in told(source.offer(at, {})) if row.startswith("g")] for at in (NOW, THEN)]
    assert found == [[lunch] if lunch else [] for lunch in lunches]


def test_a_building_that_is_closed_is_the_school_of_this_child_only() -> None:
    source = two(OPEN, hill=menu("Star Puffs"), lake=menu("A/C Moon Rings", "B/D No School"))
    assert "LEAVE" in told(source.offer(NOW, {}))[0] and source.offer(THEN, {}) is None
    source = two(OPEN, hill=menu("Star Puffs"), lake=menu("A/C No School", "B/D Moon Rings"))
    assert "BUS" in told(source.offer(THEN, {}))[0], "that is the building of nobody here"


# In the plan


#: The example, with the list of departures that it has as a remark.
PLAN = "\n".join(
    line.removeprefix("# ") if re.match(r"# (?:\[\[|\w+ = )", line) else line
    for line in EXAMPLE.partition("\n[school]")[2].partition("\n[ai]")[0].splitlines() if not re.match(r"(?:leave|lunch) =|# early.*when school", line))  # fmt: skip
PLAN = EXAMPLE.partition("\n[school]")[0] + "\n[school]\nbefore = 40" + PLAN + "\n[ai]" + EXAMPLE.partition("\n[ai]")[2]


def test_the_plan_has_one_time_or_a_list_of_departures() -> None:
    plan = read(PLAN)
    assert plan.lessons == {"calendar": "family", "departures": (ROBO, NOODLE), "before": timedelta(minutes=40)} and plan.schools == ("Hillside", "Lakeside")
    assert "school" in keys(plan)
    source = School(House(school={TODAY: OPEN}, calendars={"family": ()}), **plan.lessons)
    assert source.offer(MORNING.replace(hour=6, minute=49), {}) is None and told(source.offer(MORNING.replace(hour=6, minute=50), {}))[0].startswith("v ROBO")


@pytest.mark.parametrize("old, new, reason", [
    ("before = 40", "leave = 07:30:00", "leave beside its departures"), ("bus = 08:10:00", "bus = 07:30:00", "of its own"), ('"Noodle"', '"Robo"', "of its own"),
    ("bus = 08:10:00", "", "leave or bus"), ("bus = 08:10:00", "bus = 08:10:00\nleave = 08:00:00", "leave or bus"), ("bus =", "train =", "train"), ('"Noodle"', '"-"', "letters"),
    ('"Noodle"', '"Professor Wobblebottom"', "place"), ('name = "Noodle"', "", "name of a departure"), ("early = 11:45:00", 'early = "11:45"', "tzinfo"), ("bus = 08:10:00", "bus = 8", "tzinfo|int")])
def test_a_slip_in_a_departure_is_an_error_that_names_it(old: str, new: str, reason: str) -> None:
    assert PLAN.count(old) == 1
    with pytest.raises((AttributeError, LookupError, ValueError), match=reason):
        keys(read(PLAN.replace(old, new)))


def test_nothing_of_the_night_before_and_no_word_about_another_day() -> None:
    source = two(OPEN, OPEN)
    source.house.no_school = NoSchool(MIDNIGHT - timedelta(hours=3))
    assert "LEAVE" in told(source.offer(NOW, {}))[0] and "BUS" in told(source.offer(THEN, {}))[0]
