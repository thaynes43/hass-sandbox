from __future__ import annotations

import itertools
import json
import re
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, time, timedelta
from functools import partial
from typing import Any

import pytest

from boardkeeper.card import Level
from boardkeeper.core import send
from preview.__main__ import demo, page
from preview.day import Moment, changes_an_hour, play
from tests.day import MORNING, Told, clock, message


@pytest.fixture(scope="module")
def day() -> list[Moment]:
    return demo()


def hard_day() -> list[Moment]:
    """The weather is over before its minutes are, and the night ends a picture that was interrupted."""
    sources = [clock(), Told("weather", Level.ITS_TIME, 60, (0, 90)), Told("picture", Level.TURN, 30, (170, 900))]
    acts = [(MORNING + timedelta(minutes=at), key, partial(send, card=message(key, minutes)))
            for at, key, minutes in ((30, "hello", 35), (190, "dinner", 5), (193, "good night", 30))]  # fmt: skip
    return play(MORNING, MORNING + timedelta(hours=16), (time(10, 20), time(22)), sources, {}, acts, lambda now: None)


def near(one: datetime, other: datetime) -> bool:
    """What comes is calculated in whole minutes."""
    return abs(one - other) <= timedelta(minutes=1)


def told(day: list[Moment]) -> list[Mapping[str, Any]]:
    data = re.search(r'type="application/json">(.*?)</script>', page(day), re.DOTALL)
    assert data
    moments = json.loads(data[1])["moments"]
    assert isinstance(moments, list)
    return moments


def test_the_same_day_gives_the_same_page(day: list[Moment]) -> None:
    assert page(day) == page(demo())


def test_the_page_tells_the_whole_day(day: list[Moment]) -> None:
    moments = told(day)
    assert len(moments) == len(day) and all(len(moment["cells"]) == 132 for moment in moments)
    assert {moment["why"] for moment in moments} >= {
        "Nothing else wants the board", "Its turn", "Right on time", "Somebody sent it", "It starts soon",
        "Somebody wanted to see it now", "It was interrupted and goes on", "The board sleeps"}
    assert any(moment["back"] for moment in moments) and any(moment["line"] for moment in moments)


def test_the_board_is_calm(day: list[Moment]) -> None:
    assert 1 <= changes_an_hour(day) <= 12


def test_no_card_comes_so_often_that_it_is_stale(day: list[Moment]) -> None:
    """By itself the same picture goes up twice a day at most. What was interrupted comes back once, and what a person sent each time."""
    ups = [now for before, now in itertools.pairwise(day) if now.awake and now.key != before.key and now.level is not Level.CLOCK and not now.act]
    new, back = ([up for up in ups if (up.why == "It was interrupted and goes on") is again] for again in (False, True))
    assert max(Counter(up.cells for up in new).values()) <= 2 and max(Counter(up.key for up in back if up.level is not Level.PERSON).values()) == 1
    assert max(Counter(up.title for up in new if up.at.date() == day[0].at.date()).values()) <= 4


def test_a_sleeping_board_turns_no_flap(day: list[Moment]) -> None:
    asleep = [moment for moment in day if not moment.awake]
    assert asleep and all(day[place - 1].cells == moment.cells for place, moment in enumerate(day) if not moment.awake and place)


def test_nobody_waits_longer_than_was_said(day: list[Moment]) -> None:
    """What the page says will come next is what then came, until somebody does something."""
    acts = [moment.at for moment in day if moment.act] + [day[-1].at]
    ups = [(now.at, now.title) for before, now in itertools.pairwise(day) if now.awake and (now.key, now.awake) != (before.key, before.awake)]
    checked = 0
    for moment in day:
        until = min(act for act in acts if act >= day[-1].at or act > moment.at)
        for at, title in moment.coming or ():
            if at < until and title != "The board sleeps":
                assert any(title == name and near(at, up) for up, name in ups), (moment.at, at, title)
                checked += 1
    assert checked > 20


@pytest.mark.parametrize("which", [demo, hard_day])
def test_what_was_said_to_come_back_came_back_and_nothing_else_did(which: Callable[[], list[Moment]]) -> None:
    day = which()
    ups = [now for before, now in itertools.pairwise(day) if now.awake and (now.key, now.awake) != (before.key, before.awake)]
    acts = [moment.at for moment in day if moment.act] + [day[-1].at]
    said = 0
    for moment in day:
        until = min(act for act in acts if act >= day[-1].at or act > moment.at)
        for at, title in moment.back or ():
            if at < until:
                assert any(title == up.title and near(at, up.at) and up.why == "It was interrupted and goes on" for up in ups), (moment.at, at, title)
                said += 1
    returned = [now for before, now in itertools.pairwise(day)
                if before.awake and before.key != now.key and now.why == "It was interrupted and goes on"]  # fmt: skip
    assert returned and said
    for up in returned:
        plan = next(moment for moment in reversed(day) if moment.at < up.at and moment.back is not None)
        assert any(title == up.title and near(at, up.at) for at, title in plan.back or ()), (up.at, up.title)


def test_the_minutes_of_a_card_know_its_end_and_the_night_brings_nothing_back() -> None:
    day = hard_day()
    back = next(moment for moment in day if moment.key == "weather" and moment.at > MORNING + timedelta(minutes=40))
    assert (back.at, back.left) == (MORNING + timedelta(minutes=65), 25)
    assert next(moment for moment in day if moment.at > back.at and moment.key != "weather").at == MORNING + timedelta(minutes=90)
    dinner, night = [moment for moment in day if moment.act][1:]
    assert dinner.back == ((MORNING + timedelta(minutes=195), "Picture"),)
    assert night.back == ()


def test_a_page_cannot_be_broken_by_what_somebody_writes(day: list[Moment]) -> None:
    bad = "</script><script>alert(1)</script>"
    one = Moment(day[0].at, day[0].cells, True, "x", bad, "", "", Level.PERSON, None, (), (), ())
    assert bad not in page([one]) and told([one])[0]["title"] == bad
