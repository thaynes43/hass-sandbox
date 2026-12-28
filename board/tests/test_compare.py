"""A day of both programs side by side. What is said of it must be true, because somebody decides with it."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest

from boardkeeper.card import BETWEEN
from boardkeeper.compare import compare
from boardkeeper.core import Why
from boardkeeper.flaps import EMPTY, Cells, picture, table, words
from boardkeeper.keeper import OWN
from boardkeeper.old_board import OLD
from boardkeeper.store import AWAY, Hung, Past, Store
from tests.day import MORNING, ZONE
from tests.test_said import old as old_event

HOUR = timedelta(hours=1)
Card = tuple[str, str | Cells, str]
CLOCK_OLD, CLOCK = ("calendar_clock", "Monday\n7:00 AM", ""), ("clock", "Monday\n7:00 AM", Why.CLOCK)
RAIN_OLD, RAIN = ("weather_schedule", "Rain 50°F", ""), ("weather", "Rain from 2PM", Why.ITS_TIME)
NOBODY_KNOWS = "Nobody knows what hung on the old one"
ASLEEP, NOTHING, GONE = ("", "", Why.ASLEEP), ("", "", Why.NOTHING), ("", "", AWAY)


def was(title: str, when: str = "4:00 PM MON", left: str = "30 MIN") -> Card:
    """An event in the old program."""
    return "calendar_summary_family", old_event(title, when, left).cells, ""


def remind(title: str, at: str = "4:00 PM") -> Card:
    return "reminder family", f"{title}\nat {at}", Why.REMINDER


def agenda(*lines: str) -> Card:
    return "agenda family", table([line.upper() for line in lines]), Why.TURN


def day(*cards: tuple[float, Card]) -> list[Hung]:
    """Cards with the hour after seven in the morning at which each of them went up."""
    found = list[Hung]()
    for number, (hour, (source, text, why)) in enumerate(cards):
        title, _, at = (text if isinstance(text, str) else "").partition("\nat ")
        cells = words(text.replace(BETWEEN, "\n")) if isinstance(text, str) and text else text or EMPTY
        found.append(Hung(MORNING + hour * HOUR, source and f"{source} {number}", source, title or source.title(), f"At {at}" if at else "", why, cells))
    return found


def report(old: list[Hung], new: list[Hung], hours: float = 12) -> list[str]:
    return compare(old, new, MORNING, MORNING + hours * HOUR, ZONE).splitlines()


def noticed(old: list[Hung], new: list[Hung], hours: float = 12) -> list[str]:
    told = report(old, new, hours)
    assert told[:3] == [f"Monday, 05 January 2026, 07:00 to {MORNING + hours * HOUR:%H:%M}", "", "What a family would notice"]
    return [line.removeprefix("- ") for line in told[3 : told.index("", 3)]]


def test_two_days_that_say_the_same_have_no_difference() -> None:
    old = day((0, CLOCK_OLD), (1, RAIN_OLD), (1.5, CLOCK_OLD), (8.5, was("Chess club")), (8.6, CLOCK_OLD))
    new = day((0, CLOCK), (0.5, RAIN), (1, CLOCK), (8.6, remind("Chess club")), (8.7, CLOCK))
    assert noticed(old, new) == ["Nothing."]


def test_an_event_that_only_one_of_them_told_is_named_with_its_day_and_its_times() -> None:
    clock, gone = day((0, CLOCK), (1, CLOCK)), day((0, CLOCK_OLD), (2, was("Chess club")), (2.5, was("Dentist Robo", "9:00 AM TUE")), (3, was("Chess club")), (4, CLOCK_OLD))
    assert noticed(gone, clock) == [
        "Only the old one told of this: CHESS CLUB, today at 16:00. It hung there at 09:00, 10:00", "Only the old one told of this: DENTIST ROBO, tomorrow at 09:00. It hung there at 09:30"]
    new = day((0, CLOCK), (1, agenda("today", " 4PM  Chess club", "wednesday", " 5:30PM Piano", " Zoo", " +2 more")), (2, CLOCK))
    assert noticed(day((0, CLOCK_OLD)), new) == [
        "Only this one told of this: CHESS CLUB, today at 16:00. It hung there at 08:00",
        "Only this one told of what comes after tomorrow: PIANO, Wednesday 07 January at 17:30; ZOO, Wednesday 07 January"]


@pytest.mark.parametrize("one, other", [("Soccer practice", "Piano practice"), ("Dentist Robo", "Dentist Zoe"), ("Pick up Robo", "Pick up Zoe")])
def test_a_title_that_is_half_the_same_is_another_event(one: str, other: str) -> None:
    old, new = day((0, CLOCK_OLD), (8.5, was(one)), (8.6, CLOCK_OLD)), day((0, CLOCK), (8.5, remind(other)), (8.6, CLOCK))
    assert [line[:16] for line in noticed(old, new)] == ["Only the old one", "Only this one to"]
    assert len(noticed(day((0, CLOCK_OLD), (8.5, was(one)), (8.6, was(other)), (8.7, CLOCK_OLD)), day((0, CLOCK)))) == 2


@pytest.mark.parametrize("one, other", [
    ("Zoo with grandma and\nall of the cousins", "Clean the filters of.."), ("Dentist Robo", "Robo soccer practice with the blue team"),
    ("Robo soccer practice", "Pickle soccer practice with the blue team")])
def test_two_events_at_the_same_hour_are_two(one: str, other: str) -> None:
    """Also if they have small words in common, or a child."""
    old, new = day((0, CLOCK_OLD), (8.5, was(one)), (8.6, CLOCK_OLD)), day((0, CLOCK), (8.5, remind(other)), (8.6, CLOCK))
    assert [line[:16] for line in noticed(old, new)] == ["Only the old one", "Only this one to"]


def test_one_of_several_titles_is_no_other_event() -> None:
    old, new = day((0, CLOCK_OLD), (8.5, was("Rock climbing")), (8.6, CLOCK_OLD)), day((0, CLOCK), (8.5, remind("Chess club · Rock and roll")), (8.6, CLOCK))
    assert [line.partition(", ")[0] for line in noticed(old, new)] == [
        "Only the old one told of this: ROCK CLIMBING", "Only this one told of this: CHESS CLUB", "Only this one told of this: ROCK AND ROLL"]


def test_an_event_that_a_quote_has_words_of_is_missing_all_the_same() -> None:
    old = day((0, CLOCK_OLD), (3, was("Swim")), (3.5, CLOCK_OLD))
    assert len(noticed(old, day((0, CLOCK), (1, ("quote", "Swim, or do not", Why.TURN)), (2, CLOCK)))) == 1


def test_who_only_had_it_in_a_list_in_the_morning_has_not_reminded_of_it() -> None:
    old = day((0, CLOCK_OLD), (8.5, was("Chess club")), (8.6, CLOCK_OLD))
    new = day((0, agenda("today", " 4PM Chess club")), (0.5, CLOCK))
    assert noticed(old, new) == ["Only the old one told of this in the last half hour before it: CHESS CLUB, today at 16:00. It hung there at 15:30"]
    early = day((0, CLOCK_OLD), (3, was("Chess club", left="6 HRS")), (3.5, CLOCK_OLD))
    assert noticed(early, day((0, CLOCK), (8.5, remind("Chess club")), (8.6, CLOCK))) == [
        "Only this one told of this in the last half hour before it: CHESS CLUB, today at 16:00. It hung there at 15:30"]
    assert noticed(early, new) == ["Nothing."]  # none of them did


@pytest.mark.parametrize("start, end, fits", [(8.2, 8.45, False), (8.2, 8.55, True), (8.95, 9.2, True), (9.05, 9.3, False)])
def test_any_that_hung_there_in_the_last_half_hour_will_do(start: float, end: float, fits: bool) -> None:
    """The old one says the same more than once, and the nearest one is not always the one that fits."""
    old = day((0, CLOCK_OLD), (start, was("Chess club")), (end, CLOCK_OLD), (10, was("Chess club")), (10.1, CLOCK_OLD))
    assert (noticed(old, day((0, CLOCK), (8.5, remind("Chess club")), (8.6, CLOCK))) == ["Nothing."]) is fits


def test_a_reminder_that_nobody_can_judge_is_not_judged() -> None:
    """Its last half hour began before both were there, or it is not over yet."""
    old, new = day((0, was("Chess club", "7:20 AM MON")), (0.2, CLOCK_OLD)), day((0, CLOCK), (0.42, agenda("today", " 7:20AM Chess club")), (0.5, CLOCK))
    assert noticed(old, new) == ["Nothing."]
    old, new = day((0, CLOCK_OLD), (8.5, was("Chess club"))), day((0, CLOCK), (1, agenda("today", " 4PM Chess club")), (2, CLOCK))
    assert noticed(old, new, 8.7) == ["Nothing."] and len(noticed(old, new, 9)) == 1


def test_another_hour_is_the_worst_fault_of_all() -> None:
    old = day((0, CLOCK_OLD), (8.5, was("Chess club")), (8.6, CLOCK_OLD))
    assert noticed(old, day((0, CLOCK), (9.5, remind("Chess club", "5:00 PM")), (9.6, CLOCK))) == ["Another hour: CHESS CLUB, today at 16:00 in the old one, and 17:00 in this one"]
    both = day((0, CLOCK), (8.5, remind("Chess club")), (8.6, CLOCK), (9.5, remind("Chess club", "5:00 PM")), (9.6, CLOCK))
    second = "told of this: CHESS CLUB, today at 17:00. It hung there at 16:30"  # it is there twice, and the old one had the first
    assert noticed(old, both) == [f"Only this one {second}"]
    other = day((0, CLOCK_OLD), (8.5, was("Chess club")), (8.6, CLOCK_OLD), (9.5, was("Chess club", "5:00 PM MON")), (9.6, CLOCK_OLD))
    assert noticed(other, day((0, CLOCK), (8.5, remind("Chess club")), (8.6, CLOCK))) == [f"Only the old one {second}"]
    assert noticed(other, both) == ["Nothing."]
    nights = day((0, CLOCK), (1, ("sleeps family", "Zoo", Why.TURN)), (2, CLOCK))
    nights[1] = replace(nights[1], title="1 sleep: Zoo")
    assert noticed(day((0, CLOCK_OLD), (3, was("Zoo", "9:00 AM TUE", "23 HRS")), (3.5, CLOCK_OLD)), nights) == ["Nothing."]  # it does not say an hour
    listed = [*nights, *day((3, agenda("tomorrow", " 9AM Zoo")), (4, CLOCK))]
    assert noticed(day((0, CLOCK_OLD), (3, was("Zoo", "9:00 AM TUE", "23 HRS")), (3.5, CLOCK_OLD)), listed) == ["Nothing."]


def test_a_birthday_is_told_by_the_letters_as_well() -> None:
    old = day((0, CLOCK_OLD), (1, was("Robo's 5th birthday", "12:00 AM MON", "TODAY")), (2, CLOCK_OLD))
    new = [replace(one, title="Robo's 5th birthday") if one.source.startswith("birthday") else one for one in day((0, CLOCK), (1, ("birthday family", "R O B O\nis 5 today!", Why.ITS_TIME)), (2, CLOCK))]
    assert noticed(old, new) == ["Nothing."]


def test_how_many_more_there_are_and_a_board_with_nothing_of_its_own_are_no_difference() -> None:
    more = "calendar_summary_family", table(["", "", "       +3 MORE", "   EVENTS UPCOMING"]), ""
    old = day((0, CLOCK_OLD), (1, more), (1.1, ("external", "Monday\n7:00 AM", "")), (1.2, CLOCK_OLD))
    assert noticed(old, day((0, CLOCK))) == ["Nothing."] and not any("Somebody" in line for line in report(old, day((0, CLOCK))))


def test_the_weather_of_both_is_there_to_be_read() -> None:
    old, new = day((0, CLOCK_OLD), (1, RAIN_OLD), (1.5, CLOCK_OLD)), day((0, CLOCK), (0.8, ("weather", "Sunny 75°F", Why.ITS_TIME)), (2, CLOCK), (4, RAIN), (4.5, CLOCK))
    told = report(old, new)
    assert noticed(old, new) == ["Only this one had weather at this time: 11:00, 30 min, Weather: RAIN FROM 2PM (Right on time)"]
    place = told.index("The weather of both")
    assert told[place : place + 5] == ["The weather of both", "07:48  this one     SUNNY 75°F", "08:00  the old one  RAIN 50°F", "11:00  this one     RAIN FROM 2PM", ""]
    assert "None." in report(day((0, CLOCK_OLD)), day((0, CLOCK)))


def test_a_quote_or_a_saved_message_that_only_one_had_is_no_difference() -> None:
    old = day((0, ("messages_from_library", "Be kind", "")), (1, ("art_generated_by_ai", "", "")), (1.5, CLOCK_OLD))
    new = day((0, CLOCK), (1, ("quote", "It is a good day", Why.TURN)), (2, CLOCK), (3, ("ai message", "Cats sleep", Why.TURN)), (4, ("ai picture", "", Why.TURN)), (5, CLOCK))
    assert noticed(old, new) == ["Nothing."] and {"AI messages", "AI pictures"} <= {line[:34].strip() for line in report(old, new)}


def test_the_school_card_is_named_once() -> None:
    school = ("school", "Monday\nleave 7:30", Why.ITS_TIME)
    evening = ("school", "Tomorrow is Tuesday\npiano", Why.ITS_TIME)
    assert noticed(day((0, CLOCK_OLD)), day((0, school), (0.1, CLOCK), (0.2, school), (0.5, CLOCK), (11, evening))) == [
        "Only this one has the school card: 07:00, MONDAY / LEAVE 7:30", "Only this one has the school card: 18:00, TOMORROW IS TUESDAY / PIANO"]


def test_an_event_on_the_school_card_is_told_as_well() -> None:
    card = "school", picture(["MONDAY     LEAVE 7:30 ", *["." * 22] * 4, "y 4PM      CHESS CLUB "]), Why.ITS_TIME
    old = day((0, CLOCK_OLD), (1, was("Chess club", left="8 HRS")), (1.5, CLOCK_OLD))
    assert [line[:29] for line in noticed(old, day((0, card), (0.5, CLOCK)))] == ["Only this one has the school "]


def test_what_somebody_sent_is_told_because_this_one_cannot_know_it() -> None:
    old = day((0, CLOCK_OLD), (3, ("somebody", "Dinner", "")), (3.5, CLOCK_OLD))
    assert noticed(old, day((0, CLOCK))) == ["Somebody sent this to the old one, and this one cannot know it: 10:00, 30 min, Somebody sent it: DINNER"]
    assert noticed(day((0, CLOCK_OLD)), day((0, CLOCK), (1, ("person", "Dinner", Why.SENT)), (2, CLOCK))) == ["Nothing."]


def test_the_same_for_a_long_time_but_a_clock_is_never_the_same() -> None:
    old = day((0, CLOCK_OLD), (3, ("art_from_library", "", "")), (5, CLOCK_OLD))
    assert noticed(old, day((0, CLOCK), (1, ("riddle", "Why?", Why.TURN)), (2.9, CLOCK))) == [
        "The same for a long time on the old one: 10:00, 2 h 00, Pictures: Art_From_Library"]
    twice = day((0, CLOCK_OLD), (3, ("art_from_library", "", "")), (4.5, ("art_from_library", "", "")), (6, CLOCK_OLD))
    assert noticed(twice, day((0, CLOCK))) == ["The same for a long time on the old one: 10:00, 3 h 00, Pictures: Art_From_Library"]
    turned = [replace(one, turns=9) if one.source.startswith("art") else one for one in old]
    assert noticed(turned, day((0, CLOCK))) == ["Nothing."]


def test_an_empty_board_another_night_and_a_time_that_nobody_knows() -> None:
    assert noticed(day((0, ASLEEP), (1, CLOCK_OLD)), day((0, ASLEEP), (1.2, CLOCK), (2, NOTHING), (3, CLOCK), (4, NOTHING), (4.2, CLOCK))) == ["An empty board on this one: 09:00, 1 h 00"]
    assert noticed(day((0, ASLEEP), (1, CLOCK_OLD)), day((0, ASLEEP), (2, CLOCK))) == [
        "They do not sleep at the same time: the old one 07:00 to 08:00 and this one 07:00 to 09:00"]
    assert noticed(day((0, ASLEEP), (1, CLOCK_OLD)), day((0, CLOCK))) == ["They do not sleep at the same time: the old one 07:00 to 08:00 and this one never"]
    assert noticed(day((0, CLOCK_OLD), (2, GONE), (2.2, CLOCK_OLD)), day((0, CLOCK))) == [f"{NOBODY_KNOWS}: 09:00, 12 min"]


def test_what_only_one_told_in_a_time_that_nobody_knows_is_named_with_this_doubt() -> None:
    """But not that only one of them reminded of it or had weather then."""
    old = day((0, was("Chess club")), (0.5, CLOCK_OLD), (7, GONE), (9.5, CLOCK_OLD))
    new = day((0, CLOCK), (7, agenda("tomorrow", " 4PM Dentist")), (7.5, RAIN), (8, CLOCK), (8.5, remind("Chess club")), (8.6, CLOCK))
    doubt = "but nobody knows what the old one showed then"
    assert noticed(old, new) == [f"Only this one told of this: DENTIST, tomorrow at 16:00. It hung there at 14:00, {doubt}", f"{NOBODY_KNOWS}: 14:00, 2 h 30"]
    twice = [*new[:5], *day((9.5, agenda("tomorrow", " 4PM Dentist", "wednesday", " Zoo")), (9.6, CLOCK))]
    assert noticed(old, twice)[0] == "Only this one told of this: DENTIST, tomorrow at 16:00. It hung there at 14:00, 16:30"
    assert noticed(old, [*new[:1], *day((7, agenda("wednesday", " Zoo", " 4PM Dentist"))), *new[2:]])[0] == (
        f"Only this one told of what comes after tomorrow: ZOO, Wednesday 07 January, {doubt}; DENTIST, Wednesday 07 January at 16:00, {doubt}")
    before = [*new[:1], *day((6.9, agenda("tomorrow", " 4PM Dentist"))), *new[2:]]
    assert noticed(old, before) == ["Only this one told of this: DENTIST, tomorrow at 16:00. It hung there at 13:54", f"{NOBODY_KNOWS}: 14:00, 2 h 30"]
    after = [*new[:1], *new[4:], *day((9.5, agenda("tomorrow", " 4PM Dentist")), (9.6, CLOCK))]
    assert noticed(old, after) == ["Only this one told of this: DENTIST, tomorrow at 16:00. It hung there at 16:30", f"{NOBODY_KNOWS}: 14:00, 2 h 30"]


def test_a_long_title_is_one_event_and_not_one_for_each_row() -> None:
    """Of the whole day, as Today and the calendar show it."""
    title = "Clean the filters of the pool and the hot tub (monthly)"
    both = [replace(one, title=f"{title} · Zoo") if one.source.startswith("today") else one for one in day(
        (0, CLOCK), (1, ("today family", "Today\n\nClean the filters\nof the pool and the\nhot tub (monthly)\nZoo", Why.ITS_TIME)), (2, CLOCK),
        (3, agenda("today", " Clean the filters of", "  the pool and the..", " 4PM Chess club")), (4, CLOCK))]  # fmt: skip
    old = day((0, CLOCK_OLD), (1, was("Clean the filters of\nthe pool and the hot", "12:00 AM MON", "TODAY")), (1.5, was("Chess club")), (1.7, CLOCK_OLD), (8.6, was("Chess club")), (9.1, CLOCK_OLD))
    zoo = "Only this one told of this: ZOO, today. It hung there at 08:00"
    assert noticed(old, both, 8) == [zoo]
    quiet = day((0, CLOCK_OLD), (1.5, was("Chess club")), (1.7, CLOCK_OLD))
    assert noticed(quiet, both, 8) == [f"Only this one told of this: {title.upper()}, today. It hung there at 08:00, 10:00", zoo]
    first = [replace(both[at], at=MORNING + hour * HOUR) for at, hour in ((0, 0), (3, 1), (2, 2), (1, 3), (4, 4))]
    assert noticed(quiet, first, 8) == [f"Only this one told of this: {title.upper()}, today. It hung there at 08:00, 10:00", zoo.replace("08:00", "10:00")]


def test_only_the_time_counts_in_which_both_were_there() -> None:
    old, new = day((-5, was("Chess club")), (-4, CLOCK_OLD), (3, CLOCK_OLD)), day((2, CLOCK))
    told = compare(old, new, MORNING, MORNING + 5 * HOUR, ZONE).splitlines()
    assert told[:4] == ["Monday, 05 January 2026, 09:00 to 12:00", "", "What a family would notice", "- Nothing."]
    assert [line.split()[1:] for line in told if line.startswith("Clock")] == [["3", "h", "00", "3", "h", "00"]] and not any("Calendar" in line for line in told)
    for one, other in ((old, []), ([], new), (old, day((6, CLOCK)))):
        assert compare(one, other, MORNING, MORNING + 5 * HOUR, ZONE) == "Monday, 05 January 2026: there is nothing of both to lay side by side."


def test_what_was_over_before_midnight_belongs_to_the_day_before() -> None:
    midnight = MORNING + 17 * HOUR
    old, new = day((16.9, was("Chess club", "11:58 PM MON", "20 MIN")), (17.2, CLOCK_OLD)), day((16.9, CLOCK), (17.2, CLOCK))
    assert "- Nothing." in compare(old, new, midnight, midnight + HOUR, ZONE).splitlines()
    late = day((16.9, CLOCK_OLD), (17.2, was("Chess club", "11:58 PM MON", "14 MIN AGO")), (17.3, CLOCK_OLD))
    assert "- Nothing." in compare(late, new, midnight, midnight + HOUR, ZONE).splitlines()
    old = day((16.9, was("Chess club", "9:00 AM TUE", "9 HRS")), (17.2, CLOCK_OLD))  # hung there when the day began, so it was told the day before
    assert "- Nothing." in compare(old, new, midnight, midnight + HOUR, ZONE).splitlines()
    assert "- Nothing." in compare(old, [*new, *day((17.5, agenda("today", " 9AM Chess club")))], midnight, midnight + HOUR, ZONE).splitlines()


def test_the_hour_that_comes_twice_is_two_hours() -> None:
    start = datetime(2026, 11, 1, 0, tzinfo=ZONE)
    at = [start + timedelta(hours=1), datetime(2026, 11, 1, 1, 30, tzinfo=ZONE, fold=1), datetime(2026, 11, 1, 3, tzinfo=ZONE)]
    new = [Hung(start, "clock", "clock", "Clock", "", "", words("Clock")), *(Hung(one, f"quote {n}", "quote", "Quote", "", "", words(f"Quote {n}")) for n, one in enumerate(at))]
    told = compare([replace(new[0], card="old")], new, start, start + timedelta(days=1), ZONE).splitlines()
    assert [line.split() for line in told if line.startswith("Clock")] == [["Clock", "25", "h", "00", "1", "h", "00"]]
    assert [line[:5] for line in told if line[2:3] == ":" and "Quote:" in line] == ["01:00", "01:30", "03:00"]


def test_how_the_time_was_spent_and_the_day_side_by_side() -> None:
    drawn = picture(["r" * 22] * 6)
    old = [*day((0, CLOCK_OLD), (1, RAIN_OLD)), Hung(MORNING + 2 * HOUR, "a", "art_from_library", "Heart", "", "", drawn, 3), *day((3, CLOCK_OLD))]
    told = report(old, day((0, CLOCK), (1, RAIN), (1.5, CLOCK), (1.6, ASLEEP)), 4)
    assert told[told.index("How the time was spent               the old one      this one") :] == [
        "How the time was spent               the old one      this one",
        "The board sleeps                           0 min        2 h 24",
        "Clock                                     2 h 00        1 h 06",
        "Weather                                   1 h 00        30 min",
        "Pictures                                  1 h 00         0 min",
        "Cards that went up                             4             3",
        "How often the flaps turned                     6             3",
        "The most cards in an hour                      1             2",
        "",
        f"       {'The old one':<52}This one",
        f"07:00  {'Clock: MONDAY / 7:00 AM':<52}Clock: MONDAY / 7:00 AM",
        f"08:00  {'Weather: RAIN 50°F':<52}Weather: RAIN FROM 2PM",
        f"08:30  {'|':<52}Clock: MONDAY / 7:00 AM",
        f"08:36  {'|':<52}The board sleeps",
        f"09:00  {'Pictures: Heart':<52}|",
        f"10:00  {'Clock: MONDAY / 7:00 AM':<52}|",
    ]


def test_two_in_a_minute_are_the_last_one_and_a_long_text_is_cut() -> None:
    long = ("quote", "It is a good day to\ngo for a walk and to\nlook at all the trees", Why.TURN)
    told = report(day((0, CLOCK_OLD)), day((0, CLOCK), (1, RAIN), (1.01, long)), 2)
    assert told[-1] == f"08:00  {'|':<52}Quote: IT IS A GOOD DAY TO / GO FOR A WALK AND ..." and len(told[-1]) == 59 + 50


def test_the_file_of_a_program_that_runs_is_only_read(tmp_path: Path) -> None:
    path, plan = tmp_path / "board.db", tmp_path / "plan.toml"
    store = Store(str(path))
    for who, card in ((OLD, CLOCK_OLD), (OWN, CLOCK)):
        store.wrote(who, day((0, card))[0])
    store.flush()
    past = Past(str(path))
    assert past.hung(OWN, MORNING, MORNING + HOUR) == store.hung(OWN, MORNING, MORNING + HOUR) == day((0, CLOCK))
    with pytest.raises(Exception, match="readonly"):
        past._db.execute("delete from hung")
    with pytest.raises(Exception, match="unable to open"):
        Past(str(tmp_path / "gone.db"))
    plan.write_text((Path(__file__).parents[1] / "example.toml").read_text())

    def said(*days: str) -> str:
        done = subprocess.run([sys.executable, "-m", "boardkeeper.compare", *days], check=True, capture_output=True, text=True, timeout=20,
                              env={"BOARD_PLAN": str(plan), "BOARD_FILE": str(path)}, cwd=Path(__file__).parents[1])  # fmt: skip
        assert done.stderr == ""
        return done.stdout

    told = said("2026-01-05", "2026-01-07", "2999-01-01")
    assert "Monday, 05 January 2026, 07:00 to 00:00" in told and "Wednesday, 07 January 2026, 00:00 to 00:00" in told
    assert "\n07:00  Clock: MONDAY / 7:00 AM " in told  # the file has another zone
    assert "Tuesday, 01 January 2999: there is nothing of both" in told  # it has not been yet
    assert f"{datetime.now(ZONE):%A, %d %B %Y}, 00:00 to" in said() or datetime.now(ZONE).time() < time(0, 1)  # today
    store.close()
