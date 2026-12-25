"""Our own drawings."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from boardkeeper.content import drawings
from boardkeeper.flaps import ROWS, picture
from boardkeeper.sources.drawings import Drawings
from tests.day import MORNING


def test_every_drawing_is_a_picture_with_a_name_of_its_own() -> None:
    names = [name.lower() for drawing in drawings() for name in (drawing.name, *drawing.words)]
    assert len(drawings()) == 51 and len({*names}) == len(names)
    assert len({picture(drawing.rows) for drawing in drawings()}) == 51
    for drawing in drawings():
        assert len(drawing.rows) == ROWS and all(1 <= month <= 12 for month in drawing.months), drawing.name


@pytest.mark.parametrize("month", [1, 10, 12])
def test_a_drawing_comes_in_its_months_only_and_each_one_before_the_first_comes_again(month: int) -> None:
    now, seen, names = MORNING.replace(month=month), dict[str, datetime](), list[str]()
    fits = {one.name for one in drawings() if not one.months or month in one.months}
    for _ in range(len(fits)):
        card = Drawings().offer(now, seen)
        assert card
        names.append(card.title)
        seen[card.key], now = now, now + timedelta(minutes=30)
    assert len(names) == len({*names}) and {*names} == fits and len(fits) < 51
