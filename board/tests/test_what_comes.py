"""What people do about the list of what comes: the panel shows it, and each key of it does just what stands on it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from boardkeeper.api import Api
from boardkeeper.card import Card, Source
from boardkeeper.core import Why
from boardkeeper.errors import Not
from boardkeeper.flaps import words
from boardkeeper.house import Event, House
from boardkeeper.keeper import DUE, FRESH, Keeper
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Today
from boardkeeper.store import Store
from preview import demo

MONDAY = datetime(2026, 1, 5, 7, 0, tzinfo=demo.ZONE)
MINUTE = timedelta(minutes=1)


class Family:
    """A keeper with all sources of the made-up family. Only the test moves its clock."""

    def __init__(self, path: Path) -> None:
        self.path, self.now, self.house = path / "board.db", MONDAY, demo.house(MONDAY.date())
        self.store = Store(str(self.path))
        self.start()

    def start(self) -> None:
        self.store.close()
        self.store = Store(str(self.path))
        self.keeper = Keeper(self.store, self.house, demo.sources(self.house), demo.SETTINGS, demo.SLEEP, lambda: self.now, demo.FUN)
        self.api = Api(self.keeper, None)  # type: ignore[arg-type]
        self.run(0.25)

    def run(self, minutes: float) -> str:
        end = self.now + minutes * MINUTE
        while self.now < end:
            self.now += timedelta(seconds=15)
            self.house.weather = demo.weather(self.now)
            self.keeper.tick()
        return self.shown

    def until(self, hour: int, minute: int = 0) -> str:
        return self.run((self.now.replace(hour=hour, minute=minute, second=0) - self.now) / MINUTE)

    def coming(self, source: str) -> dict[str, Any]:
        """The first card of this one that is on the list."""
        found: list[dict[str, Any]] = []
        while not found:
            self.run(15)
            found = [one for one in self.told["next"] if one["card"] and one["source"] == source]
        return found[0]

    @property
    def shown(self) -> str:
        return self.keeper.state.shown.card.title if self.keeper.state.shown else ""

    @property
    def told(self) -> dict[str, Any]:
        return self.api.board()

    @property
    def queue(self) -> list[str]:
        return [one["title"] for one in (*self.told["interrupted"], *self.told["line"])]

    def tell(self, what: str, **told: Any) -> dict[str, Any]:
        self.api.tells[f"/v1/{what}"](told)
        return self.told


@pytest.fixture
def family(tmp_path: Path) -> Family:
    return Family(tmp_path)


def test_who_wants_to_see_one_of_those_that_come_sees_that_one(family: Family) -> None:
    """All day long, for each that is there, and not the first thing that its source has."""
    looked, later = set(), set()
    for quarter in range(29, 88):
        family.until(quarter // 4, quarter % 4 * 15)
        for one in family.told["next"]:
            if not one["card"] or one["title"] in looked:
                continue
            before = family.shown
            if not one["look"]:
                later.add(one["title"])
                with pytest.raises(Not):
                    family.tell("look", source=one["source"], card=one["card"])
                assert family.shown == before
                continue
            told = family.tell("look", source=one["source"], card=one["card"])
            assert (told["shown"]["title"], told["shown"]["source"]) == (one["title"], one["source"])
            looked.add(one["title"])
            break
    assert {"Boat", "You are my sunshine", "Robo\u2019s 7th birthday", "5 sleeps: Grandpa\u2019s birthday", "Weather", "School day"} <= looked
    assert later - looked == {"Chess club", "Water the plants"}  # in half an hour is not true yet


@pytest.mark.parametrize("source", [lambda house: Today(house, "family", "Family"), lambda house: Birthday(house, "family", "Family")])
def test_a_card_of_tomorrow_is_not_about_what_is_today(source: Callable[[House], Source]) -> None:
    def day(title: str, of: date) -> Event:
        begin = datetime.combine(of, time(), demo.ZONE)
        return Event(title, begin, begin + timedelta(days=1), all_day=True)

    today = MONDAY.date()
    one = source(House(calendars={"family": tuple(day(f"{name}'s birthday", today + timedelta(days=n)) for n, name in enumerate(("Robo", "Noodle")))}))
    if isinstance(one, Today):
        one = source(House(calendars={"family": (day("Library books", today), day("Pajama day", today + timedelta(days=1)))}))
    noon = MONDAY.replace(hour=12)
    card, tomorrow = one.offer(noon, {}), one.offer(noon + timedelta(days=1), {})
    assert card and tomorrow and card.title != tomorrow.title
    assert one.draw(card, noon, timedelta(0)) == card.cells and one.draw(tomorrow, noon, timedelta(0)) is None


def test_a_card_that_is_gone_from_the_list_is_no_other_one(family: Family) -> None:
    family.until(9)
    with pytest.raises(Not, match="not there any more"):
        family.tell("look", source="drawings", card="drawings boat of yesterday")


def test_a_look_at_what_hangs_there_makes_it_no_shorter(family: Family) -> None:
    family.until(7, 31)
    before = family.keeper.state.shown
    assert before and before.card.title == "School day: Robo"
    family.tell("look", source="school")
    assert family.keeper.state.shown == before and "School day: Robo" not in family.queue


@pytest.mark.parametrize("what", ["look", "surprise", "show"])
def test_nobody_is_told_that_it_hangs_there_while_the_board_sleeps(family: Family, what: str) -> None:
    family.until(22, 1)
    family.tell("message", words="Good morning", minutes=30, number="1")
    family.tell("message", words="Later", minutes=30, wait=True, number="2")
    state = family.keeper.state
    with pytest.raises(Not, match=r"^The board sleeps until 6:00 AM\.$"):
        family.tell(what, **{"look": {"source": "clock"}, "show": {"card": "message 2"}}.get(what, {}))
    assert family.keeper.state == state
    assert not any(one["look"] for one in family.told["next"])


def test_what_waits_for_the_morning_does_not_hang_there_yet(family: Family) -> None:
    family.until(22, 1)
    cells = family.told["cells"]
    assert family.tell("message", words="Good morning", minutes=30)["cells"] == cells
    assert family.run(8 * 60) == "Good morning" and family.told["cells"] == words("Good morning")


def test_all_that_waits_goes_at_once(family: Family) -> None:
    for number in range(60):
        family.tell("message", words=f"Number {number}", minutes=5, wait=number > 0, number=str(number))
    assert len(family.queue) == 60 and "School day: Robo" not in family.queue
    seen = family.told["queue"]
    family.tell("message", words="One more", minutes=5, wait=True)
    with pytest.raises(Not, match="Something else waits now"):
        family.tell("empty", queue=seen)
    seen = family.told["queue"]
    assert len(family.queue) == 61 and family.tell("empty", queue=seen)["interrupted"] == [] == family.queue
    assert family.shown == "Number 0"  # it does not wait
    family.tell("empty", queue=seen)  # a double tap


def test_at_night_what_goes_on_in_the_morning_waits_as_well(family: Family) -> None:
    family.until(22, 1)
    family.tell("message", words="Good morning", minutes=30, number="1")
    family.tell("message", words="Later", minutes=30, wait=True, number="2")
    seen = family.told["queue"]
    told = family.tell("empty", queue=seen)
    assert (told["shown"], told["interrupted"], told["line"], told["awake"]) == (None, [], [], False)
    assert family.run(8 * 60) == "Clock"


def test_no_school_is_said_about_the_day_on_which_somebody_was_asked(family: Family) -> None:
    family.until(23, 58)
    family.run(4)
    with pytest.raises(Not, match="another day"):
        family.tell("no_school", **{"is": True, "day": "2026-01-05"})
    assert family.told["no_school"] is False and family.house.no_school is None
    assert family.tell("no_school", **{"is": True, "day": "2026-01-06"})["no_school"] is True
    with pytest.raises(ValueError, match="isoformat"):
        family.tell("no_school", **{"is": False, "day": "tomorrow"})


def test_what_was_there_today_is_said_to_come_again(family: Family) -> None:
    def comes() -> dict[str, bool]:
        return {one["title"]: one["again"] for one in family.told["next"]}

    one = family.coming("messages")
    assert comes()[one["title"]] is False
    shown = family.tell("look", source=one["source"], card=one["card"])["shown"]
    assert shown["title"] == one["title"]
    family.tell("remove", card=shown["card"])  # who looks at it does not take its turn away
    assert comes()[one["title"]] is True
    family.start()
    assert comes()[one["title"]] is True
    family.until(21, 59)
    assert "Clock" in comes() and not comes()["Clock"] and not any(comes().values())  # tomorrow is another day


def test_a_look_ahead_is_good_until_something_is_new(family: Family, monkeypatch: pytest.MonkeyPatch) -> None:
    family.until(9, 5)
    keeper, first = family.keeper, family.keeper.next(family.keeper.state)
    family.run(4)
    assert first[0].at > family.now and keeper.next(keeper.state) is first, "nothing is new but the weather, and that only by its time"
    family.house.calendars = {**family.house.calendars}
    assert keeper.next(keeper.state) is first, "somebody has read the same again"
    family.house.calendars = {**family.house.calendars, "chores": ()}
    second = keeper.next(keeper.state)
    assert second is not first
    family.now += FRESH
    third = keeper.next(keeper.state)
    assert third is not second
    monkeypatch.setattr(keeper, "tick", lambda: None)  # the next card is late
    family.now = third[0].at
    late = keeper.next(keeper.state)
    assert late is not third
    family.now += DUE - timedelta(seconds=1)
    assert keeper.next(keeper.state) is late or late[0].at > family.now


def test_what_waits_and_cannot_come_back_in_time_is_lost(family: Family) -> None:
    """The time for Robo to leave is over at twenty to eight."""
    family.until(7, 24)
    family.tell("message", words="Hello", minutes=10, number="1")
    assert {one["title"]: (one["lost"], one["at"] is None) for one in family.told["interrupted"]}["School day: Robo"] == (False, False)
    told = family.tell("message", words="Hello again", minutes=30, number="2")
    assert {one["title"]: (one["lost"], one["at"] is None) for one in told["interrupted"]}["School day: Robo"] == (True, True)
    assert not any(one["title"] == "School day: Robo" for one in told["next"]) and family.run(12 * 60) != "School day: Robo"


def test_a_source_that_fails_has_nothing_to_look_at(family: Family, monkeypatch: pytest.MonkeyPatch) -> None:
    told = family.coming("drawings")
    card = next(one.card for one in family.keeper.next(family.keeper.state) if one.card and one.card.key == told["card"])
    assert told["look"] and family.keeper.at_once(card)

    def fails(card: Card, now: datetime, hung: timedelta) -> None:
        raise ValueError(card.title)

    source = next(source for source in family.keeper.sources if source.key == "drawings")
    monkeypatch.setattr(source, "draw", fails)
    assert not family.keeper.at_once(card)
    with pytest.raises(Not, match="This does not work now: Drawings"):
        family.keeper.look("drawings", card.key)
    assert family.keeper.state.why is not Why.CALLED
