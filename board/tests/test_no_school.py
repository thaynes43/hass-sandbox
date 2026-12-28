"""Snow in the early morning: no calendar and no menu knows of it, so somebody says that there is no school today."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from boardkeeper.ai.desk import Desk
from boardkeeper.api import Api
from boardkeeper.card import Level, Setting, Source
from boardkeeper.errors import Not
from boardkeeper.flaps import Cells, words
from boardkeeper.house import Event, House, Menu, SchoolDay
from boardkeeper.keeper import Hours, Keeper
from boardkeeper.sources.school import Departure, School
from boardkeeper.store import Store
from tests.day import MORNING, Told, clock
from tests.test_studio import studio

MONDAY, DAYS, MINUTE = MORNING.date(), timedelta(days=1), timedelta(minutes=1)
EVENING, OPEN, OFF = MORNING.replace(hour=19), SchoolDay(True), SchoolDay(False)
NO_SCHOOL = ["NO SCHOOL", "TODAY!", "BACK TOMORROW"]


class Snow:
    """A house with a school card until half past seven, and a clock that only the test moves."""

    def __init__(self, path: Path, *days: SchoolDay, now: datetime = MORNING, more: Sequence[Told] = (), quiet: Hours | None = (time(22), time(6)),
                 school: Setting | None = None) -> None:  # fmt: skip
        self.path, self.now, self.more, self.quiet, self.settings = str(path / "board.db"), now, more, quiet, {"school": school or Setting()}
        self.days = {MONDAY + away * DAYS: day for away, day in enumerate(days or (OPEN, OPEN))}
        self.start()

    def start(self) -> None:
        self.house = House(calendars={"family": ()}, school=self.days)
        self.school = School(self.house, "family", [Departure(time(7, 30))])
        sources: list[Source] = [clock(), Told("quote", every=60), self.school, *self.more]
        self.keeper = Keeper(Store(self.path), self.house, sources, self.settings, self.quiet, lambda: self.now)
        self.keeper.tick()

    def cook(self) -> None:
        """There is a lunch on each day."""
        self.house.menus = {"ours": dict.fromkeys(self.days, Menu(("Star Puffs",)))}
        self.school.departures = [Departure(time(7, 30), lunch={"Lunch": "ours"})]

    def restart(self) -> None:
        self.keeper.save()
        self.keeper.store.close()
        self.start()

    def run(self, minutes: float) -> list[str]:
        """So many minutes go by. Which words hang there then?"""
        end = self.now + minutes * MINUTE
        while self.now < end:
            self.now += timedelta(seconds=15)
            self.keeper.tick()
        return self.words

    @property
    def words(self) -> list[str]:
        shown = self.keeper.state.shown
        return read(shown.card.cells) if shown else []

    @property
    def plan(self) -> dict[str, list[str]]:
        """What comes next, and when."""
        return {f"{one.at:%H:%M}": read(one.card.cells) if one.card else [] for one in self.keeper.next(self.keeper.state)}


def read(cells: Cells) -> list[str]:
    return [line for line in ("".join(_letters(row)).strip() for row in cells) if line]


def _letters(row: tuple[int, ...]) -> list[str]:
    return [chr(64 + flap) if 1 <= flap <= 26 else str((flap - 26) % 10) if 27 <= flap <= 36 else "!" if flap == 37 else " " for flap in row]


def leaves(told: list[str]) -> bool:
    return any("LEAVE" in line for line in told)

def test_the_time_to_leave_is_gone_at_once(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    assert leaves(snow.run(5)) and snow.keeper.no_school_today() is False
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL and snow.keeper.no_school_today() is True
    assert snow.run(24.75) == NO_SCHOOL and not leaves(snow.run(60))


def test_it_goes_up_at_once_also_before_and_after_the_time_of_the_card(tmp_path: Path) -> None:
    early = Snow(tmp_path, now=MORNING - 50 * MINUTE)
    early.keeper.no_school(True)
    assert early.words == NO_SCHOOL and early.run(29) == NO_SCHOOL and early.run(2) != NO_SCHOOL
    assert early.run(20) == NO_SCHOOL  # and in the last half hour again, as on each day off
    (tmp_path / "late").mkdir()
    late = Snow(tmp_path / "late", now=MORNING + 90 * MINUTE)
    late.keeper.no_school(True)
    assert late.words == NO_SCHOOL and late.run(29) == NO_SCHOOL and late.run(2) != NO_SCHOOL and late.run(60) != NO_SCHOOL


def test_who_says_it_while_the_board_sleeps_sees_it_when_it_wakes(tmp_path: Path) -> None:
    snow = Snow(tmp_path, now=MORNING - 300 * MINUTE)
    snow.keeper.no_school(True)
    assert not snow.keeper.state.awake
    assert snow.run(241) == NO_SCHOOL and snow.run(28) == NO_SCHOOL and snow.run(2) != NO_SCHOOL and snow.run(30) == NO_SCHOOL


def test_it_counts_more_than_calendar_menu_and_note(tmp_path: Path) -> None:
    snow = Snow(tmp_path, SchoolDay(True, "Early release"), OPEN)
    snow.house.menus = {"ours": {MONDAY: Menu(("Star Puffs",))}}
    snow.house.calendars = {"family": (Event("Soccer", MORNING.replace(hour=16), MORNING.replace(hour=17)),)}
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL
    snow.house.school = {**snow.house.school, MONDAY: SchoolDay(True, "Regular day")}  # read again
    assert snow.run(1) == NO_SCHOOL
    snow.house.unread = frozenset({"school", "menus", "family"})  # a new start, and nobody answers
    assert snow.run(1) == NO_SCHOOL[:2]


def test_at_midnight_it_is_over_also_after_a_restart(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    snow.keeper.no_school(True)
    snow.restart()
    assert snow.words == NO_SCHOOL and snow.keeper.no_school_today() is True
    snow.now = MORNING.replace(hour=23, minute=59)
    assert snow.keeper.no_school_today() is True
    snow.run(2)
    assert snow.keeper.no_school_today() is False
    snow.now = MORNING + DAYS
    assert leaves(snow.run(1))
    snow.restart()
    assert leaves(snow.words) and snow.keeper.no_school_today() is False


@pytest.mark.parametrize("days", [(OPEN, OPEN), (OPEN, OFF, OPEN), (OPEN, OFF), (OFF, OFF)])
def test_the_card_for_tomorrow_stays_as_it_is(tmp_path: Path, days: tuple[SchoolDay, ...]) -> None:
    snow = Snow(tmp_path, *days, now=EVENING - 90 * MINUTE)
    before = snow.school.offer(EVENING, {})
    snow.keeper.no_school(True)
    snow.run(60)
    assert snow.school.offer(EVENING, {}) == before


def test_the_card_for_tomorrow_goes_on_after_it(tmp_path: Path) -> None:
    snow = Snow(tmp_path, now=EVENING - 90 * MINUTE)
    snow.cook()
    assert snow.run(65)[0] == "TOMORROW IS TUESDAY"
    snow.keeper.no_school(True)
    assert snow.run(29) == NO_SCHOOL and snow.run(2)[0] == "TOMORROW IS TUESDAY" and snow.run(23)[0] == "TOMORROW IS TUESDAY"


@pytest.mark.parametrize("on", [True, False])
def test_the_word_counts_also_if_the_program_dies_right_after_it(tmp_path: Path, on: bool) -> None:
    """Then the word is kept, and what hung there before it is kept too."""
    snow = Snow(tmp_path)
    snow.run(5)
    if not on:
        snow.keeper.no_school(True)
        snow.run(5)
    before = snow.keeper.state
    snow.keeper.no_school(on)
    snow.keeper.state = before
    snow.restart()
    assert snow.words == NO_SCHOOL if on else leaves(snow.words)
    assert not leaves(snow.run(26 if on else 21))  # it is just past the time to leave


def test_a_second_word_takes_it_back(tmp_path: Path) -> None:
    """And the time to leave is there again, although it had hung there before."""
    snow = Snow(tmp_path)
    snow.run(5)
    snow.keeper.no_school(True)
    assert snow.run(1) == NO_SCHOOL
    snow.keeper.no_school(False)
    assert leaves(snow.words) and snow.keeper.no_school_today() is False
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL
    snow.keeper.no_school(False)
    snow.restart()
    assert leaves(snow.words) and leaves(snow.run(23)) and not leaves(snow.run(2))


def test_two_quick_taps_are_one(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    snow.keeper.no_school(True)
    said, hung = snow.house.no_school, snow.keeper.state.shown
    snow.now += timedelta(seconds=1)
    snow.keeper.no_school(True)
    assert snow.house.no_school is said and hung and snow.keeper.state.shown and snow.keeper.state.shown.card.key == hung.card.key
    snow.keeper.no_school(False)
    snow.keeper.no_school(False)
    assert leaves(snow.words)


@pytest.mark.parametrize("level", [Level.ITS_TIME, Level.REMINDER])
def test_who_taps_sees_it_at_once_whatever_hangs_there(tmp_path: Path, level: Level) -> None:
    """Also after a few seconds, and although the other is over sooner. A reminder goes on after a minute."""
    snow = Snow(tmp_path, now=MORNING + 60 * MINUTE, more=[Told("weather", level, 5, between=(60, 80))])
    assert snow.run(0.5) == ["B" * 22] * 6
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL and snow.run(0.75) == NO_SCHOOL and (snow.run(1) == NO_SCHOOL) is (level is Level.ITS_TIME)
    assert snow.run(10) == NO_SCHOOL


def test_what_somebody_has_sent_goes_on_after_it(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    snow.keeper.message(words("Snow! Snow! Snow!"), "Snow", 3)
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL and snow.run(29.5) == NO_SCHOOL and snow.run(1) == ["SNOW! SNOW! SNOW!"]


@pytest.mark.parametrize("school", [Setting(rest=timedelta(hours=20)), Setting(on=False), Setting(hours=(time(19), time(20)))])
@pytest.mark.parametrize("asleep", [False, True])
def test_the_settings_of_the_card_do_not_hold_back_what_a_person_says(tmp_path: Path, school: Setting, asleep: bool) -> None:
    snow = Snow(tmp_path, now=MORNING - 90 * MINUTE if asleep else MORNING - MINUTE, school=school)
    snow.run(1 if asleep else 5)
    snow.keeper.no_school(True)
    assert snow.run(30 if asleep else 0) == NO_SCHOOL and snow.run(28) == NO_SCHOOL


def test_a_tap_by_mistake_costs_nobody_the_time_to_leave(tmp_path: Path) -> None:
    snow = Snow(tmp_path, more=[Told("weather", Level.ITS_TIME, 25, between=(-30, 25))], school=Setting(rest=timedelta(hours=1)), now=MORNING - 10 * MINUTE)
    assert not leaves(snow.run(18)) and leaves(snow.run(8))
    snow.keeper.no_school(True)
    snow.run(0.5)
    snow.keeper.no_school(False)
    assert leaves(snow.words) and leaves(snow.run(13)) and not leaves(snow.run(1))


def test_taken_back_later_in_the_day_nothing_more_is_said(tmp_path: Path) -> None:
    """The card for tomorrow has nothing to do with it."""
    snow = Snow(tmp_path, now=EVENING - 90 * MINUTE)
    snow.cook()
    assert snow.run(65)[0] == "TOMORROW IS TUESDAY"
    assert snow.run(31)[0] != "TOMORROW IS TUESDAY"
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL
    snow.keeper.no_school(False)
    assert snow.words not in (NO_SCHOOL, []) and snow.words[0] != "TOMORROW IS TUESDAY"


def test_what_comes_next_is_right_at_once(tmp_path: Path) -> None:
    """Also if somebody has just looked at the plan, and nothing on the board changes with the tap, because it sleeps."""
    snow = Snow(tmp_path, now=MORNING - 90 * MINUTE)
    assert leaves(snow.plan["07:00"]) and NO_SCHOOL not in snow.plan.values()
    snow.keeper.no_school(True)
    assert snow.plan["06:00"] == snow.plan["07:00"] == NO_SCHOOL and not any(map(leaves, snow.plan.values()))
    snow.run(65)  # it has had its half hour, so nothing changes on the board now either
    assert snow.plan["07:00"] == NO_SCHOOL
    snow.keeper.no_school(False)
    assert leaves(snow.plan["07:00"]) and NO_SCHOOL not in snow.plan.values()


def test_what_is_not_true_any_more_waits_nowhere(tmp_path: Path) -> None:
    """The list on the panel does not say that the time to leave goes on later."""
    snow = Snow(tmp_path, OPEN, OPEN, OPEN)
    snow.run(5)
    for on in (True, False, True):
        snow.keeper.no_school(on)
        assert not snow.keeper.state.interrupted
    snow.keeper.no_school(False)
    snow.keeper.message(words("Snow! Snow! Snow!"), "Snow", 3)
    snow.keeper.no_school(True)  # the time to leave was interrupted, and only the message goes on
    assert [held.card.title for held in snow.keeper.state.interrupted] == ["Snow"]
    snow.run(16 * 60)
    snow.now = MORNING - 90 * MINUTE + DAYS
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL and not snow.keeper.state.awake
    snow.keeper.no_school(False)
    assert snow.words == [] and not snow.keeper.state.interrupted


def test_a_board_that_is_awake_at_midnight_says_nothing_wrong_after_it(tmp_path: Path) -> None:
    snow = Snow(tmp_path, OPEN, OPEN, OPEN, now=MORNING.replace(hour=23, minute=40), quiet=None)
    snow.cook()
    snow.keeper.no_school(True)
    assert snow.words == NO_SCHOOL and "00:00" in snow.plan and snow.run(19.75) == NO_SCHOOL
    after = snow.run(0.25)
    assert f"{snow.now:%H:%M}" == "00:00" and not any("SCHOOL" in line or "TOMORROW" in line for line in after)
    assert snow.keeper.no_school_today() is False
    snow.keeper.no_school(False)
    assert snow.run(5) != NO_SCHOOL
    snow.keeper.no_school(True)  # and this is about Tuesday
    assert snow.words == NO_SCHOOL and snow.run(29.5) == NO_SCHOOL and snow.run(1) != NO_SCHOOL
    snow.now = MORNING + DAYS
    assert snow.run(1) == NO_SCHOOL and not leaves(snow.run(60))


def test_what_nobody_has_read_yet_is_no_error(tmp_path: Path) -> None:
    """Somebody takes it back right after a new start. The time to leave comes when the calendar is there."""
    snow = Snow(tmp_path)
    snow.keeper.no_school(True)
    snow.house.unread = frozenset({"school"})
    snow.keeper.no_school(False)
    assert snow.words not in (NO_SCHOOL, []) and not leaves(snow.words)
    snow.house.unread = frozenset()
    assert leaves(snow.run(1))


def test_the_day_is_that_of_the_house(tmp_path: Path) -> None:
    """In Greenwich it is Tuesday already."""
    snow = Snow(tmp_path, now=MORNING.replace(hour=20))
    snow.keeper.no_school(True)
    snow.restart()
    assert snow.keeper.no_school_today() is True and snow.house.no_school and snow.house.no_school.at.date() == date(2026, 1, 5)
    assert snow.words == NO_SCHOOL and snow.run(1) == NO_SCHOOL


def test_a_board_without_a_school_card_says_so(tmp_path: Path) -> None:
    keeper = Keeper(Store(str(tmp_path / "board.db")), House(), [clock()], {}, None, lambda: MORNING)
    assert keeper.no_school_today() is None
    with pytest.raises(Not, match="knows no school"):
        keeper.no_school(True)


def test_the_panel_can_say_it(tmp_path: Path) -> None:
    snow = Snow(tmp_path)
    api = Api(snow.keeper, Desk(studio()[0]))
    say = api.tells["/v1/no_school"]
    assert api.board()["no_school"] is False
    say({"is": True})
    assert api.board()["no_school"] is True and api.board()["shown"]["about"] == "Somebody said so"
    for wrong in ("yes", 1, None):
        with pytest.raises(ValueError, match="is"):
            say({"is": wrong})
    say({"is": False})
    assert api.board()["no_school"] is False


def test_what_nobody_can_read_is_forgotten(tmp_path: Path) -> None:
    store = Store(str(tmp_path / "board.db"))
    store.tell("no school", {"at": "yesterday"})
    store.close()
    snow = Snow(tmp_path)
    assert snow.keeper.no_school_today() is False and leaves(snow.words) and "setting no school" in snow.keeper.broken()


def test_a_card_whose_word_nobody_can_read_goes(tmp_path: Path) -> None:
    """At noon it does not turn into the time to leave."""
    snow = Snow(tmp_path, now=MORNING.replace(hour=12))
    snow.keeper.no_school(True)
    snow.keeper.store.tell("no school", {"at": "yesterday"})
    snow.restart()
    assert snow.words not in (NO_SCHOOL, []) and not leaves(snow.words)
