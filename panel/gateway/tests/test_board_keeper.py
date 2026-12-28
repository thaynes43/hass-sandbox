"""The line to the program that keeps the board, against the real one, and what every display is told of it."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import board_keeper
from panel_gateway.board_keeper import EVERY, STALE, Keeper, Not
from panel_gateway.board_told import Board, Card, glance, read_board, read_kinds, status
from panel_gateway.clock import MonotonicClock
from tests.boardkeeper_lab import TOKEN, Boardkeeper
from tests.fakes import FakeClock, settle
from tests.harness import async_test


@pytest.fixture
def board(tmp_path: Path) -> Iterator[Boardkeeper]:
    lab = Boardkeeper(tmp_path)
    yield lab
    lab.close()


def line(board: Boardkeeper, clock: Any = None, **how: Any) -> Keeper:
    return Keeper(how.get("url", board.url), lambda: how.get("token", TOKEN), clock or MonotonicClock(), how.get("changed", lambda: None), wall=lambda: board.now)


def told(board: Boardkeeper) -> dict[str, Any]:
    return status(asyncio.run(line(board).look()), board.now)


def rows(said: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["name"], row["note"]) for row in said["plan"]["rows"]]


def keys(said: dict[str, Any]) -> dict[str, bool]:
    """Each key by what stands on it, and whether it has something to do."""
    return {text: does is not None for text, _, does in (*said["plan"]["keys"], *said["plan"]["all"])}


# What it tells.


def test_a_display_hears_what_hangs_there_why_until_when_and_what_comes(board: Boardkeeper) -> None:
    said = told(board)
    assert (said["source"], said["plan"]["why"], said["now"]) == ("School day", "Right on time", "School day, until 8:00 AM. Then Weather")
    assert said["expires"] == int(datetime(2026, 1, 5, 8, tzinfo=board.now.tzinfo).timestamp()) and said["sleeping"] is False
    # The weather was interrupted. The clock comes again and again, and is there once.
    assert rows(said) == [("Weather", "Continues at 8:00 AM"), ("Robo’s 7th birthday", "8:19 AM"), ("Clock", "8:49 AM"), ("Quote of the day", "8:59 AM")]
    board.go(4 * 60)
    # Where the board has a longer text, its kind says enough.
    assert "?" not in json.dumps(rows(told(board)))


def test_a_key_without_anything_to_do_keeps_its_place(board: Boardkeeper) -> None:
    before = told(board)
    assert keys(before) == {
        "Skip this one": True, "No school today": True, "Show it now": False, "Sooner": False, "Later": False, "Remove": False, "Clear the queue": True}
    board.go(80)
    after = told(board)
    assert after["source"] == "Clock" and [list(keys(said)) for said in (before, after)] == [list(keys(before))] * 2
    assert not keys(after)["Skip this one"] and not keys(after)["Clear the queue"]


def test_each_row_has_what_can_be_done_with_it(board: Boardkeeper) -> None:
    for text in ("One", "Two", "Three"):
        board.api.message({"words": text, "minutes": 30, "wait": True, "number": text})
    plan = told(board)["plan"]
    does = {row["name"]: [part and part.split()[0] for part in row["does"]] for row in plan["rows"]}
    assert plan["tip"] == "Tap a card to change it"
    # Something that comes by itself can be looked at. It is not there yet, so nobody can take it out.
    assert does["Robo’s 7th birthday"] == ["look", None, None, None]
    assert does["Weather"] == ["show", None, None, "remove"]
    assert (does["One"], does["Two"], does["Three"]) == (
        ["show", None, "earlier", "remove"], ["show", "earlier", "earlier", "remove"], ["show", "earlier", None, "remove"])


def test_at_night_a_display_says_when_the_board_wakes_and_what_is_there_then(board: Boardkeeper) -> None:
    board.go(15 * 60)
    asleep = told(board)
    assert (asleep["source"], asleep["now"], asleep["wake"], asleep["sleeping"]) == ("The board sleeps", "Asleep until 6:00 AM", "6:00 AM", True)
    assert rows(asleep)[0] == ("Clock", "Tue 6:00 AM") and not keys(asleep)["Skip this one"] and not keys(asleep)["Clear the queue"]
    # Nothing goes up at night, so nothing asks for a finger.
    assert asleep["plan"]["tip"] == "" and all("id" not in row for row in asleep["plan"]["rows"])
    board.api.message({"words": "Good morning", "minutes": 30, "number": "1"})
    night, row = told(board), told(board)["plan"]["rows"][0]
    # It hangs there from the morning on. Until then nobody can see it, but one can take it back, also with all the others.
    assert (row["name"], row["note"]) == ("Good morning", "Waits · Tue 6:00 AM") and keys(night)["Clear the queue"]
    assert [part and part.split()[0] for part in row["does"]] == [None, None, None, "remove"]
    board.keeper.set_quiet(board.keeper.quiet, None)
    assert told(board)["source"] == "Good morning"


def test_a_message_that_goes_on_in_the_morning_says_so(board: Boardkeeper) -> None:
    board.go(board.now.replace(hour=21, minute=50))
    board.api.message({"words": "Good night", "minutes": 30, "number": "1"})
    board.go(15)
    assert rows(told(board))[0] == ("Good night", "Continues Tue at 6:00 AM")


def test_a_very_long_queue_says_how_many_more_there_are(board: Boardkeeper) -> None:
    for number in range(45):
        board.api.message({"words": f"Number {number}", "minutes": 30, "wait": True, "number": str(number)})
    names = [name for name, _ in rows(told(board))]
    assert len(names) == 41 and names[-1].startswith("And ") and names[-1].endswith(" more")
    shown = sum(name.startswith("Number ") for name in names)
    assert int(names[-1].split()[1]) >= 45 - shown > 0


def test_a_display_that_only_looks_reads_no_message_and_no_event_before_its_time(board: Boardkeeper) -> None:
    board.api.message({"words": "A secret", "minutes": 30, "number": "1"})
    board.api.message({"words": "Another secret", "minutes": 30, "wait": True, "number": "2"})
    now = asyncio.run(line(board).look())
    said = glance(now, board.now)
    assert (said["source"], said["expires"], said["sleeping"]) == ("A message", status(now, board.now)["expires"], False)
    assert said["plan"].keys() == {"why", "keys", "rows", "all"} and said["plan"]["why"] == "" and said["plan"]["keys"] == said["plan"]["all"] == []
    assert all(row.keys() == {"name", "note"} for row in said["plan"]["rows"])
    assert rows(said) == [
        ("A message", "Waits · 8:01 AM"), ("Weather", "Continues at 8:31 AM"), ("Family: birthday", "8:50 AM"), ("Clock", "9:20 AM")]
    # The time of this one is over at eight. Only who can call it up reads of it.
    assert rows(status(now, board.now))[-1] == ("School day", "Does not come back by itself")
    # A card that somebody has called up is no message of his.
    weather = next(one.card for one in now.interrupted if one.card.name == "Weather")
    board.keeper.show(weather.key)
    said = glance(asyncio.run(line(board).look()), board.now)
    assert said["source"] == "Weather" and rows(said)[0] == ("A message", "Waits · 7:50 AM")
    kinds = {kind.name for kind in asyncio.run(line(board).kinds())} | {"A message", "The board sleeps", "Nothing"}
    for minute in range(0, 24 * 60, 20):
        if minute:
            board.go(20)
        now = asyncio.run(line(board).look())
        said = glance(now, board.now)
        text = json.dumps(said).lower()
        assert {name for name, _ in rows(said)} <= kinds and said["source"] in kinds
        assert not any(word in text for word in ("secret", "robo", "grandpa", "zoo", "chess", "plants", "club")), "a title"


def test_nobody_is_told_the_keys_of_the_other_program(board: Boardkeeper) -> None:
    text = json.dumps(told(board))
    for private in ("school 2026-01-05 until", "today family", "birthday family", "weather 2026", "calendar"):
        assert private not in text.lower()


def test_a_card_has_a_name_that_fits() -> None:
    def called(name: str, title: str) -> str:
        return Card("key", "source", name, title, False).called

    assert called("", "HAVE A GREAT DAY") == "HAVE A GREAT DAY"
    assert called("Drawings", "Whale") == "Drawings: Whale"
    assert called("School day", "School day") == "School day" and called("Family", "Family: what comes") == "Family: what comes"
    assert called("Family: birthday", "Robo’s 7th birthday") == "Robo’s 7th birthday"
    assert called("Sleeps", "2 sleeps: Trip to the zoo!") == "2 sleeps: Trip to the zoo!"
    assert called("Riddle", "What follows you all day and leaves at night?") == "Riddle"
    long = called("Family: today", "A very long made-up title of something that takes the whole day")
    assert len(long) == 44 and long.endswith("…")


def test_an_answer_that_is_not_whole_is_none(board: Boardkeeper) -> None:
    whole = json.loads(json.dumps(board.api.board()))
    assert isinstance(read_board(whole), Board)
    for name in ("now", "awake", "quiet", "no_school", "why", "cells", "shown", "interrupted", "line", "queue", "next"):
        for odd in (..., 7, "", [1], {"card": 1}):
            broken = {key: value for key, value in whole.items() if key != name} if odd is ... else {**whole, name: odd}
            if name in ("shown", "why") and odd == "":
                continue  # nothing hangs there, or nobody says why
            with pytest.raises((ValueError, LookupError, TypeError)):
                read_board(broken)
    for name in ("card", "source", "name", "title", "person"):
        with pytest.raises((ValueError, LookupError, TypeError)):
            read_board({**whole, "shown": {**whole["shown"], name: None}})
    kinds = json.loads(json.dumps(board.api.sources()))
    assert len(read_kinds(kinds)) == 13
    for name, wrong in (("on", 1), ("minutes", "7"), ("rest", None), ("hours", ["7:00", "08:00"]), ("hours", ["07:00"])):
        row = kinds["sources"][0]
        with pytest.raises((ValueError, LookupError, TypeError)):
            read_kinds({"sources": [{**row, "setting": {**row["setting"], name: wrong}}]})


# The line.


@asynccontextmanager
async def answers(*parts: bytes | None) -> AsyncIterator[tuple[str, list[bytes]]]:
    """A program that says to each question what a test wants, or nothing at all (None)."""
    asked: list[bytes] = []
    waiting = list(parts)

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        size = [int(row.split(b":")[1]) for row in head.lower().split(b"\r\n") if row.startswith(b"content-length")]
        asked.append(head + (await reader.readexactly(size[0]) if size else b""))
        if (part := waiting.pop(0)) is None:
            await asyncio.sleep(1)
        else:
            writer.write(part)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", asked
    finally:
        server.close()


def http(code: int, body: Any, **more: str) -> bytes:
    text = body if isinstance(body, bytes) else json.dumps(body).encode()
    head = {"Content-Length": str(len(text)), **{name.replace("_", "-"): value for name, value in more.items()}}
    return f"HTTP/1.1 {code} Made up\r\n".encode() + b"".join(f"{name}: {value}\r\n".encode() for name, value in head.items()) + b"\r\n" + text


async def code_of(asking: Any) -> str:
    with pytest.raises((ValueError, Not)) as error:
        await asking
    return f"{type(error.value).__name__}: {error.value}"


@async_test
async def test_the_token_goes_to_the_program_and_without_it_nothing_happens(board: Boardkeeper) -> None:
    keeper = line(board, token="another-made-up-token-of-tests")
    assert await code_of(keeper.look()) == await code_of(keeper.kinds()) == "Away: unavailable"
    assert await code_of(keeper.tell("/v1/clear")) == "Not: The board does not know this panel."
    assert board.shown == "School day"


@async_test
async def test_an_odd_answer_is_no_answer(board: Boardkeeper, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board_keeper, "PATIENCE", 0.2)
    odd = (
        None, b"", b"HTTP/2 200 OK\r\n\r\n{}", b"nonsense\r\n\r\n", b"HTTP/1.1 200 OK\r\n\r\n{}", http(200, b"[]"), http(200, b"{"), http(200, {}),
        http(200, b"{}", Content_Length="9999999"), http(200, b"{}", Content_Length="-2"), http(200, b"[" * 100_000), http(500, {}), http(302, {}),
    )
    async with answers(*odd) as (url, asked):
        keeper = line(board, url=url)
        for _ in odd:
            assert await code_of(keeper.look()) == "Away: unavailable"
        assert len(asked) == len(odd) and all(TOKEN.encode() in head for head in asked)
    async with answers(*odd) as (url, asked):
        keeper = line(board, url=url)
        for _ in odd:  # it may have done it
            assert await code_of(keeper.tell("/v1/clear")) == "ValueError: unconfirmed"
        assert len(asked) == len(odd), "a change was sent twice"
    # Nobody is there, so nothing was sent.
    assert await code_of(line(board, url=url).tell("/v1/clear")) == "Away: unavailable"


@async_test
async def test_the_log_says_what_is_wrong_and_nothing_of_what_was_told(board: Boardkeeper, caplog: pytest.LogCaptureFixture) -> None:
    odd = {
        http(401, {}): "OSError('HTTP 401')", http(500, {"why_not": "Made-up words"}): "OSError('HTTP 500')",
        http(200, b'{"why": "Made-up words \xff"}'): "UnicodeDecodeError", http(200, {"cells": "Made-up words"}): "KeyError",
    }
    for answer, kind in odd.items():
        caplog.clear()
        async with answers(answer) as (url, _):
            assert await code_of(line(board, url=url).look()) == "Away: unavailable"
        assert [record.getMessage() for record in caplog.records] == [f"The board program does not answer: {kind}"]


@async_test
async def test_a_refusal_has_the_words_of_the_board(board: Boardkeeper) -> None:
    keeper = line(board)
    assert await code_of(keeper.tell("/v1/look", source="riddle x")) == "Not: That is not there any more."
    assert await code_of(keeper.tell("/v1/message", words="ß" * 200)) == "Not: That is too much for the board. Use fewer words."
    assert await code_of(keeper.tell("/v1/message", minutes=3)) == await code_of(keeper.tell("/v1/nothing")) == "ValueError: rejected"
    async with answers(http(409, {"why_not": "x" * 201}), http(409, {})) as (url, _):
        odd = line(board, url=url)
        assert await code_of(odd.tell("/v1/clear")) == await code_of(odd.tell("/v1/clear")) == "ValueError: rejected"


@async_test
async def test_an_older_answer_never_replaces_a_newer_one(board: Boardkeeper) -> None:
    keeper = line(board)
    before = json.loads(json.dumps(board.api.board()))
    late: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    real, held = keeper._exchange, [late]

    async def slow(way: str, path: str, told: Any = None) -> dict[str, Any]:
        return await held.pop() if held and way == "GET" else await real(way, path, told)

    keeper._exchange = slow  # type: ignore[method-assign]
    looking = asyncio.ensure_future(keeper.look())
    await asyncio.sleep(0)
    after = await keeper.tell("/v1/message", words="Hello", minutes=5)
    late.set_result(before)
    assert await looking == keeper.board == after and after.shown and after.shown.title == "Hello"


@async_test
async def test_it_asks_only_while_somebody_has_home_open_and_right_after_a_change() -> None:
    clock, asked = FakeClock(), list[float]()
    start = datetime(2026, 1, 5, 7, 31).astimezone()
    keeper = Keeper("http://board.test", lambda: TOKEN, clock, lambda: None, wall=lambda: start + timedelta(seconds=clock.now()))
    empty = {"now": start.isoformat(), "queue": "a" * 24, "awake": True, "quiet": None, "no_school": None, "why": "", "cells": [[0] * 22] * 6, "shown": None, "interrupted": [], "line": [], "next": []}

    async def exchange(way: str, path: str, told: Any = None) -> dict[str, Any]:
        asked.append(clock.now())
        ahead = [{"at": (start + timedelta(seconds=26)).isoformat(), "awake": True, "back": False, "again": False, "look": False, "card": "", "title": ""}] if clock.now() < 26 else []
        return {**empty, "next": ahead}

    keeper._exchange = exchange  # type: ignore[method-assign]
    await keeper.start()
    await clock.advance(60)
    assert asked == []
    keeper.set_open(True)
    await clock.advance(0)
    await clock.advance(50)
    assert asked == [60, 70, 80, 90, 100, 110]
    keeper.set_open(False)
    await clock.advance(100)
    assert len(asked) == 6
    await keeper.stop()
    clock, asked = FakeClock(), []
    keeper._clock = clock
    await keeper.start()
    keeper.set_open(True)
    await settle()
    await clock.advance(40)
    assert asked == [0, 10, 20, 27, 37], "it does not look right after the next card has gone up"
    await keeper.stop()


@async_test
async def test_a_board_that_is_late_or_away_is_not_asked_every_second(board: Boardkeeper) -> None:
    clock, asked = FakeClock(), list[float]()
    keeper = Keeper(board.url, lambda: TOKEN, clock, lambda: None, wall=lambda: board.now + timedelta(seconds=clock.now()))
    await keeper.look()
    assert keeper.board and keeper.board.until
    left = (keeper.board.until - board.now).total_seconds()

    async def nobody(way: str, path: str, told: Any = None) -> dict[str, Any]:
        asked.append(clock.now() - left)
        raise ValueError("unavailable")

    keeper._exchange = nobody  # type: ignore[method-assign]
    keeper.set_open(True)
    await keeper.start()
    await clock.advance(left + 60)
    late = [at for at in asked if at > 0]
    assert late[0] == 1 and len(late) <= 9, late
    await keeper.stop()


@async_test
async def test_after_a_while_without_an_answer_nobody_says_what_hangs_there(board: Boardkeeper, caplog: pytest.LogCaptureFixture) -> None:
    clock, changes = FakeClock(), list[str]()
    keeper = line(board, clock, changed=lambda: changes.append("changed"))
    caplog.set_level(logging.INFO, "panel_gateway")

    def shows(flaps: str | None = None) -> tuple[Any, ...]:
        model: dict[str, Any] = {"board_001": {"state": None, "boardStatus": {"source": "Weather"}, "boardFrame": "old"}}
        keeper.overlay(model, "board_001", flaps)
        row = model["board_001"]
        assert row["state"] == "ok"
        return row["boardStatus"].get("source"), [one["name"] for one in row["boardStatus"]["plan"]["rows"]][:1], "boardFrame" in row

    assert shows() == (None, ["Unavailable"], False)
    await keeper.look()
    assert shows() == ("School day", ["Weather"], True) and changes == ["changed"]
    await keeper.look()
    assert changes == ["changed"], "every display was told the same again"
    board.close()
    for _ in range(3):
        await clock.advance(EVERY)
        assert await code_of(keeper.look()) == "Away: unavailable"
    assert shows() == ("School day", ["Weather"], True)
    await clock.advance(STALE - 3 * EVERY)
    assert await code_of(keeper.look()) == "Away: unavailable"
    assert shows() == (None, ["Unavailable"], False) and changes == ["changed"] * 2
    # What somebody reads from the board itself is true all the same.
    assert shows("x" * 132) == (None, ["Unavailable"], True)
    (told,) = [record.getMessage() for record in caplog.records]  # once, however often it is asked meanwhile
    assert told.startswith("The board program does not answer: ConnectionRefusedError(") and TOKEN not in told


def test_what_is_no_board_stays_as_it_is(board: Boardkeeper) -> None:
    model: dict[str, Any] = {"other": {"state": "on"}}
    keeper = line(board)
    keeper.overlay(model, "board_001", None)
    keeper.overlay(model, None, None)
    assert model == {"other": {"state": "on"}}
