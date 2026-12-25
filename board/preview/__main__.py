"""``python -m preview day.html`` writes the made-up day as one page."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from boardkeeper.flaps import COLOURS, SIGNS
from preview.day import Moment, play
from preview.demo import SETTINGS, SLEEP, ZONE, acts, house, sources, weather

#: A Thursday. The same day gives the same page.
DAY = date(2026, 3, 12)
START = datetime(DAY.year, DAY.month, DAY.day, 6, tzinfo=ZONE)
LENGTH = timedelta(hours=25)

_SIGNS = {number: sign for sign, number in {**SIGNS, **COLOURS}.items()}


def demo() -> list[Moment]:
    home = house(DAY)
    own = sources(home)

    def world(now: datetime) -> None:
        if now.minute % 15 == 0:
            home.weather = weather(now)
        home.forget(now)

    return play(START, START + LENGTH, SLEEP, own, SETTINGS, acts(DAY, own), world)


def page(moments: list[Moment]) -> str:
    def minute(at: datetime) -> float:
        return (at - START) / timedelta(minutes=1)

    told = [{
        "at": minute(one.at), "cells": "".join(_SIGNS[flap] for row in one.cells for flap in row), "awake": one.awake, "key": one.key,
        "title": one.title, "about": one.about, "why": one.why, "level": one.level, "left": one.left, "line": one.line, "act": one.act,
        **{name: list and [(minute(at), title) for at, title in list] for name, list in (("coming", one.coming), ("back", one.back))},
    } for one in moments]  # fmt: skip
    about = f"{DAY:%A}, {DAY:%B} {DAY.day}. A made-up day of a made-up family, played by the program itself."
    data = json.dumps({"start": 60 * START.hour, "minutes": minute(START + LENGTH), "about": about, "moments": told})
    return Path(__file__).with_name("page.html").read_text().replace("DATA", data.replace("<", "\\u003c"), 1)


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(page(demo()))
