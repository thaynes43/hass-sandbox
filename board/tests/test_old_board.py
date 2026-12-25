"""What the old program shows, laid beside ours, and its saved messages. It is only read."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from boardkeeper.core import Why
from boardkeeper.flaps import EMPTY, words
from boardkeeper.old_board import OLD, library, look
from boardkeeper.sources.shelf import Thing
from boardkeeper.store import Store
from tests.day import MORNING, flaps

MINUTE = timedelta(minutes=1)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(str(tmp_path / "board.db"))


def shows(number: str, source: str = "weather_schedule", flap: int = 1, **more: Any) -> dict[str, Any]:
    return {"sleeping": False, "displayed_frame": {
        "frame_id": number, "source": source, "source_label": "Weather", "characters": json.dumps(flaps(flap))}, **more}  # fmt: skip


def told(store: Store) -> list[tuple[str, str, int, float]]:
    return [(one.card, one.title, one.turns, (one.at - MORNING) / MINUTE) for one in store.hung(OLD, MORNING - MINUTE, MORNING + timedelta(days=1))]


def test_each_card_is_one_line_and_what_is_drawn_anew_is_the_same_card(store: Store) -> None:
    for minute, now in enumerate([shows("a"), shows("a"), shows("a", flap=2), shows("b", flap=2), shows("a", flap=2)]):
        look(now, store, MORNING + minute * MINUTE)
    assert told(store) == [("a", "Weather", 2, 0), ("b", "Weather", 1, 3), ("a", "Weather", 1, 4)]


def test_its_night_and_an_empty_queue(store: Store) -> None:
    look(shows("a", sleeping=True), store, MORNING - MINUTE)
    look(shows("a"), store, MORNING)
    for minute in (1, 2):
        look(shows("b" * minute, sleeping=True), store, MORNING + minute * MINUTE)
    look({"sleeping": False, "displayed_frame": None}, store, MORNING + 3 * MINUTE)
    look(shows("a"), store, MORNING + 4 * MINUTE)
    assert told(store) == [("", "The board sleeps", 1, -1), ("a", "Weather", 1, 0), ("", "The board sleeps", 1, 1), ("", "Nothing", 1, 3), ("a", "Weather", 1, 4)]
    hung = store.hung(OLD, MORNING - MINUTE, MORNING + timedelta(days=1))
    assert [one.why for one in hung] == [Why.ASLEEP, "", Why.ASLEEP, Why.NOTHING, ""] and [one.cells for one in hung[:3]] == [EMPTY, flaps(1), flaps(1)]


@pytest.mark.parametrize("wrong", [
    {}, {"sleeping": False}, {"displayed_frame": None}, {"sleeping": False, "displayed_frame": {}},
    shows("a") | {"displayed_frame": {"frame_id": "a", "source": "b", "characters": "[]"}}])
def test_what_makes_no_sense_is_an_error_and_not_a_line(store: Store, wrong: dict[str, Any]) -> None:
    """The other program starts again and says nothing for a while. That is no empty board."""
    with pytest.raises((LookupError, ValueError)):
        look(wrong, store, MORNING)
    assert told(store) == []


def saved(*names: str, **more: Any) -> dict[str, Any]:
    return {"library": json.dumps([{"frame_id": name, "name": name.title(), "characters": words(name), "template": None, **more} for name in names])}


def test_the_library_can_be_read_as_often_as_one_likes(store: Store) -> None:
    store.put(Thing("ours", "Ours", words("ours")), MORNING)
    for _ in range(2):
        assert library(saved("one", "two"), store, MORNING) == 2
    assert [(thing.key, thing.title) for thing in store.shelf()] == [("old one", "One"), ("old two", "Two"), ("ours", "Ours")]
    library(saved("two", "three"), store, MORNING + MINUTE)
    assert [thing.key for thing in store.shelf()] == ["old two", "ours", "old three"]
    library(saved(), store, MORNING)
    assert [thing.key for thing in store.shelf()] == ["ours"]


def test_what_is_changed_there_is_changed_here(store: Store) -> None:
    library(saved("one"), store, MORNING)
    library({"library": json.dumps([{"frame_id": "one", "name": "Another", "characters": words("two")}])}, store, MORNING)
    assert store.shelf() == (Thing("old one", "Another", words("two")),)


def test_a_message_with_a_value_of_the_house_stays_there(store: Store) -> None:
    assert library(saved("pool", template="{{ water }}"), store, MORNING) == 0 and store.shelf() == ()


def test_a_library_that_is_not_there_takes_nothing_away(store: Store) -> None:
    library(saved("one"), store, MORNING)
    for wrong in ({}, {"library": None}, {"library": "{"}, {"library": '[{"frame_id": "two"}]'}):
        with pytest.raises((LookupError, TypeError, ValueError)):
            library(wrong, store, MORNING)
    assert [thing.key for thing in store.shelf()] == ["old one"]
