from __future__ import annotations

import itertools
import json
import re
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pytest

from boardkeeper.card import Level
from preview.__main__ import demo, page
from preview.day import Moment, changes_an_hour


@pytest.fixture(scope="module")
def day() -> list[Moment]:
    return demo()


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
        "Nothing else wants the board", "It is its turn", "It is the time for it", "Somebody sent it", "It starts soon",
        "Somebody wanted to see it now", "It was interrupted and goes on", "The board sleeps"}
    assert any(moment["back"] for moment in moments) and any(moment["line"] for moment in moments)


def test_the_board_is_calm(day: list[Moment]) -> None:
    assert 1 <= changes_an_hour(day) <= 12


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
                assert any(title == name and abs(at - up) <= timedelta(minutes=1) for up, name in ups), (moment.at, at, title)
                checked += 1
    assert checked > 20


def test_a_page_cannot_be_broken_by_what_somebody_writes(day: list[Moment]) -> None:
    bad = "</script><script>alert(1)</script>"
    one = Moment(day[0].at, day[0].cells, True, "x", bad, "", "", Level.PERSON, (), (), ())
    assert bad not in page([one]) and told([one])[0]["title"] == bad
