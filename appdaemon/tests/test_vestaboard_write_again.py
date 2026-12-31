"""What the controller does when the board cannot be reached. The board, the clock and every frame are made up."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from conftest import start_app
from test_vestaboard_controller_app import _make_app

from providers.vestaboard.character_encoding import decode_grid, text_to_grid
from providers.vestaboard.vestaboard_client import VestaboardClient
from vestaboard_apps.vestaboard_controller import vestaboard_controller_app as module
from vestaboard_apps.vestaboard_controller.board_io import RETRY_S

START = 1_800_000_000.0
TICK = 15


class Wall:
    """The real controller with a board that can be away, and a clock that only ``wait`` moves."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now, self.away, self.sleeps, self.gate = START, "", False, None
        self.tries: list[tuple[int, str]] = []
        self.shown = ""
        self.lines: list[tuple[str, str]] = []
        monkeypatch.setattr(time, "time", lambda: self.now)
        monkeypatch.setattr(module, "VestaboardClient", lambda **_: self)
        self.app = app = _make_app()
        start_app(app)
        app.create_task = asyncio.ensure_future
        app.log = lambda text, level="INFO": self.lines.append((level, text))
        app.get_state = AsyncMock(return_value="1")
        app._read_board_state = AsyncMock()
        app._board_io.is_sleeping = lambda: self.sleeps
        self.told: list[dict[str, Any]] = []
        app.set_state = lambda _entity, state, attributes: self.told.append(attributes)

    async def __aenter__(self) -> Wall:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def write_frame(self, characters: list[list[int]]) -> bool:
        text = " ".join(decode_grid(characters).split())
        self.tries.append((round(self.now - START), text))
        self.last_error, gate = self.away, self.gate
        if gate:
            await gate.wait()
        if not self.last_error:
            self.shown = text
        return not self.last_error

    def published(self) -> tuple[bool | None, str | None]:
        return self.told[-1]["last_write_ok"], self.told[-1]["displayed_write"]

    async def push(self, text: str, **more: Any) -> None:
        self.app._handle_push_frame({"frame": text_to_grid(text), "source": "user", "ttl_minutes": 30, "own_time": True, **more})
        await self.settle()

    async def wait(self, seconds: int) -> None:
        for _ in range(seconds // TICK):
            self.now += TICK
            await self.app._tick()
            await self.settle()

    @staticmethod
    async def settle() -> None:
        for _ in range(10):
            await asyncio.sleep(0)

    def log(self, part: str) -> list[str]:
        """The lines that somebody reads."""
        return [text.split("\n")[0] for level, text in self.lines if level != "DEBUG" and part in text]


@pytest.fixture
def wall(monkeypatch: pytest.MonkeyPatch) -> Wall:
    return Wall(monkeypatch)


def test_a_frame_that_failed_is_on_the_board_with_the_next_tick(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        await wall.push("HELLO")
        assert (wall.shown, wall.published()) == ("", (False, "trying"))
        wall.away = ""
        await wall.wait(TICK)
        assert (wall.shown, wall.published()) == ("HELLO", (True, "written"))
        await wall.wait(20 * 60)
        assert wall.tries == [(0, "HELLO"), (TICK, "HELLO")], "it hangs there, so nothing is written again"

    asyncio.run(story())
    assert wall.log("Board write") == [
        "Board write failed (source='user'): Cannot connect to host. What should hang there is tried again until it does.",
        "Board write successful (source='user') after 1 failed in 15 s:",
    ]


def test_a_long_outage_is_tried_ever_less_often_and_told_once(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "HTTP 503"
        await wall.push("HELLO", ttl_minutes=120)
        await wall.wait(60 * 60)
        times = [at for at, _ in wall.tries]
        assert times[:5] == [0, 15, 30, 60, 120], "each distance is that of the list, at the next tick"
        assert {after - before for before, after in zip(times[4:], times[5:])} == {RETRY_S[-1]}
        assert {text for _, text in wall.tries} == {"HELLO"}
        wall.away = ""
        await wall.wait(RETRY_S[-1])
        assert wall.shown == "HELLO"

    asyncio.run(story())
    failed, back = wall.log("Board write")
    assert "HTTP 503" in failed and f"after {len(wall.tries) - 1} failed in" in back


def test_only_what_should_hang_there_now_is_written(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        await wall.push("OLDER")
        await wall.wait(60)
        await wall.push("NEWER")
        before = len(wall.tries)
        await wall.wait(TICK)
        assert wall.tries[before:] == [(75, "NEWER")], "another frame begins with the shortest distance"
        wall.away = ""
        await wall.wait(10 * 60)
        assert wall.shown == "NEWER"
        assert "OLDER" not in [text for _, text in wall.tries[before - 1:]]
        # One that worked by itself leaves nothing to do.
        wall.away = "Cannot connect to host"
        await wall.push("THIRD")
        wall.away = ""
        await wall.push("FOURTH")
        await wall.wait(10 * 60)
        assert [text for _, text in wall.tries[-2:]] == ["THIRD", "FOURTH"]

    asyncio.run(story())
    assert len(wall.log("Board write failed")) == 2, "one line for each outage"


def test_a_frame_whose_time_ended_is_not_tried_again(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        await wall.push("SHORT", ttl_minutes=1, should_expire=True)
        await wall.wait(20 * 60)
        assert wall.tries == [(0, "SHORT"), (15, "SHORT"), (30, "SHORT")]

    asyncio.run(story())


def test_a_board_that_sleeps_is_left_alone_and_has_it_when_it_wakes(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        wall.app._router._get_state = MagicMock(return_value="1")
        await wall.push("HELLO", ttl_minutes=None, template="HELLO {sensor.made_up}", refresh_interval_minutes=60)
        await wall.wait(TICK)
        tries, read = len(wall.tries), wall.app.get_state.await_count
        wall.sleeps, wall.away = True, ""
        await wall.wait(6 * 60 * 60)
        assert (len(wall.tries), wall.shown, wall.app.get_state.await_count) == (tries, "", read)
        wall.sleeps = False
        await wall.wait(TICK)
        assert (len(wall.tries), wall.shown) == (tries + 1, "HELLO 1")
        await wall.wait(10 * 60)
        assert len(wall.tries) == tries + 1

    asyncio.run(story())


def test_the_sensor_says_whether_the_frame_hangs_there_and_only_when_that_changes(wall: Wall) -> None:
    async def story() -> None:
        async def says(step: Any) -> list[tuple[str | None, str]]:
            before = len(wall.told)
            await step
            return [(told["displayed_write"], told["displayed_source"]) for told in wall.told[before:]]

        wall.app._handle_clear_board()
        await wall.settle()
        assert wall.published() == (True, None)
        assert await says(wall.push("FIRST")) == [("trying", "user"), ("written", "user")]
        assert await says(wall.wait(20 * 60)) == []
        wall.away = "Cannot connect to host 192.0.2.1:7000"
        assert await says(wall.push("SECOND")) == [("trying", "user"), ("trying", "user")], "the second for last_write_ok"
        tries = len(wall.tries)
        assert await says(wall.wait(20 * 60)) == [] and len(wall.tries) > tries + 5, "no try is told by itself"
        assert "Cannot connect" not in str(wall.told) and "192.0.2.1" not in str(wall.told)
        # A board that sleeps is no board that does not answer.
        wall.sleeps = True
        assert await says(wall.wait(TICK)) == [("asleep", "user")]
        assert await says(wall.push("THIRD")) == [("asleep", "user")]
        assert await says(wall.wait(60 * 60)) == []
        wall.sleeps, wall.away = False, ""
        told = await says(wall.wait(TICK))
        assert wall.shown == "THIRD" and set(told) == {("written", "user")}
        # What hangs there when it falls asleep goes on hanging there.
        wall.sleeps = True
        assert await says(wall.wait(TICK)) == [("written", "user")]

    asyncio.run(story())


def test_a_live_frame_has_the_values_of_now(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        wall.app._router._get_state = MagicMock(return_value="1")
        await wall.push("SHED", template="SHED {sensor.made_up}", refresh_interval_minutes=60)
        wall.app.get_state = AsyncMock(return_value="2")
        await wall.wait(TICK)
        wall.app.get_state, wall.away = AsyncMock(return_value="3"), ""
        await wall.wait(TICK)
        assert [text for _, text in wall.tries] == ["SHED 1", "SHED 2", "SHED 3"]

    asyncio.run(story())


def test_a_slow_write_does_not_put_the_older_frame_over_the_newer_one(wall: Wall) -> None:
    async def story() -> None:
        wall.gate = slow = asyncio.Event()
        await wall.push("OLDER")
        wall.gate = None
        await wall.push("NEWER")
        for _ in range(3):  # the ticks go on meanwhile, and add no write to those that wait
            await asyncio.wait_for(wall.wait(TICK), 1)
        slow.set()
        await wall.settle()
        assert ([text for _, text in wall.tries], wall.shown) == (["OLDER", "NEWER"], "NEWER")
        # The slow one fails, and the one behind it works. The sensor ends with what is so.
        wall.gate, wall.away = asyncio.Event(), "Cannot connect to host"
        await wall.push("THIRD")
        slow, wall.gate, wall.away = wall.gate, None, ""
        await wall.push("FOURTH")
        slow.set()
        await wall.settle()
        assert (wall.shown, wall.published()) == ("FOURTH", (True, "written"))

    asyncio.run(story())


def test_a_board_that_was_cleared_while_it_was_away_is_empty_when_it_is_back(wall: Wall) -> None:
    async def story() -> None:
        await wall.push("HELLO")
        wall.away = "Cannot connect to host"
        wall.app._handle_clear_board()
        await wall.settle()
        assert wall.shown == "HELLO"
        wall.away = ""
        await wall.wait(TICK)
        assert (wall.shown, len(wall.tries)) == ("", 3)
        await wall.wait(10 * 60)
        assert len(wall.tries) == 3

    asyncio.run(story())


def test_of_the_frames_that_wait_behind_a_slow_write_only_the_newest_is_written(wall: Wall) -> None:
    async def story() -> None:
        wall.gate = slow = asyncio.Event()
        for text in ("ONE", "TWO", "THREE", "FOUR"):
            await wall.push(text)
        wall.gate = None
        slow.set()
        await wall.settle()
        assert ([text for _, text in wall.tries], wall.shown) == (["ONE", "FOUR"], "FOUR")
        assert wall.published() == (True, "written")

    asyncio.run(story())


def test_a_frame_that_took_over_during_a_write_that_fails_begins_with_the_shortest_distance(wall: Wall) -> None:
    async def story() -> None:
        wall.gate, wall.away = asyncio.Event(), "Cannot connect to host"
        for text in ("ONE", "TWO", "THREE"):
            await wall.push(text)
        wall.gate.set()
        await wall.settle()
        assert [text for _, text in wall.tries] == ["ONE", "THREE"], "THREE failed once, not once for each that waited"
        await wall.wait(60)
        assert wall.tries[2:] == [(15, "THREE"), (30, "THREE"), (60, "THREE")]

    asyncio.run(story())
    (line,) = wall.log("Board write")
    assert "Cannot connect" in line


def test_a_write_that_waited_does_not_go_out_in_the_sleep_window(wall: Wall) -> None:
    async def story() -> None:
        wall.gate = slow = asyncio.Event()
        await wall.push("ONE")
        await wall.push("TWO")
        wall.sleeps, wall.gate = True, None
        await wall.wait(TICK)
        slow.set()
        await wall.settle()
        assert [text for _, text in wall.tries] == ["ONE"]
        wall.sleeps = False
        await wall.wait(TICK)
        assert wall.shown == "TWO"

    asyncio.run(story())


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_board_that_was_cleared_and_then_slept_is_empty_when_it_wakes(wall: Wall, when: str) -> None:
    async def story() -> None:
        await wall.push("HELLO")
        wall.away, wall.sleeps = "Cannot connect to host", when == "during"
        wall.app._handle_clear_board()
        await wall.settle()
        tries = len(wall.tries)
        wall.sleeps, wall.away = True, ""
        await wall.wait(60 * 60)
        assert (len(wall.tries), wall.shown) == (tries, "HELLO")
        wall.sleeps = False
        await wall.wait(TICK)
        assert (len(wall.tries), wall.shown) == (tries + 1, "")
        await wall.wait(10 * 60)
        assert len(wall.tries) == tries + 1

    asyncio.run(story())


@pytest.mark.parametrize("away", ["", "Cannot connect to host"])
def test_a_clear_is_kept_when_a_write_from_before_the_sleep_window_ends_after_it(wall: Wall, away: str) -> None:
    async def story() -> None:
        wall.gate, wall.away = asyncio.Event(), away
        await wall.push("HELLO")
        wall.sleeps = True
        wall.app._handle_clear_board()
        await wall.settle()
        wall.gate.set()
        await wall.settle()
        assert wall.shown == ("" if away else "HELLO")
        wall.sleeps, wall.away, wall.shown = False, "", "HELLO"
        await wall.wait(10 * 60)
        assert ([text for _, text in wall.tries], wall.shown) == (["HELLO", ""], "")

    asyncio.run(story())


def test_a_frame_that_follows_a_failed_clear_is_written_once(wall: Wall) -> None:
    async def story() -> None:
        wall.away = "Cannot connect to host"
        wall.app._handle_clear_board()
        await wall.settle()
        wall.away = ""
        await wall.push("HELLO", ttl_minutes=5)
        await wall.wait(20 * 60)
        assert ([text for _, text in wall.tries], wall.shown) == (["", "HELLO"], "HELLO"), "nor is the board cleared later"

    asyncio.run(story())


def test_a_write_that_arrives_while_the_turn_passes_to_the_next_one_waits_too(wall: Wall) -> None:
    async def story() -> None:
        wall.gate = first = asyncio.Event()
        await wall.push("ONE")
        await wall.push("TWO")
        wall.gate = second = asyncio.Event()
        first.set()
        while wall.app._board_lock.locked():
            await asyncio.sleep(0)
        assert [text for _, text in wall.tries] == ["ONE"], "TWO has not begun, and the lock is free"
        late = wall.app._write_to_board(text_to_grid("TWO"), source="user")
        late.send(None)  # it begins in this very moment
        await wall.settle()
        second.set()
        await wall.settle()
        with pytest.raises(StopIteration):
            late.send(None)
        assert ([text for _, text in wall.tries], wall.shown) == (["ONE", "TWO"], "TWO")

    asyncio.run(story())


def test_a_frame_that_is_removed_while_its_write_waits_is_not_written(wall: Wall) -> None:
    async def story() -> None:
        wall.gate = slow = asyncio.Event()
        await wall.push("ONE")
        await wall.push("TWO")
        wall.app._queue.clear()
        wall.gate = None
        slow.set()
        await wall.settle()
        assert ([text for _, text in wall.tries], wall.shown) == (["ONE"], "ONE")

    asyncio.run(story())


def test_a_write_that_comes_late_brings_the_frame_of_now(wall: Wall) -> None:
    async def story() -> None:
        old = text_to_grid("OLD")
        await wall.push("NEW")
        await wall.app._write_to_board(old, source="calendar_clock")
        assert wall.shown == "NEW"

    asyncio.run(story())


def test_waking_up_writes_once_also_when_that_takes_longer_than_a_tick(wall: Wall) -> None:
    async def story() -> None:
        wall.sleeps = True
        await wall.push("HELLO")
        await wall.wait(TICK)
        wall.sleeps, wall.gate = False, asyncio.Event()
        ticks = []
        for _ in range(3):
            wall.now += TICK
            ticks.append(asyncio.ensure_future(wall.app._tick()))
            await wall.settle()
        wall.gate.set()
        await asyncio.gather(*ticks)
        assert ([text for _, text in wall.tries], wall.shown) == (["HELLO"], "HELLO")

    asyncio.run(story())


@pytest.mark.parametrize("status, error, reason", [
    (200, None, ""), (503, None, "HTTP 503"), (0, aiohttp.ClientError("away"), "away"), (0, TimeoutError(), "TimeoutError()"),
])
def test_the_client_says_why_it_failed_and_does_not_wait_for_ever(status: int, error: Exception | None, reason: str) -> None:
    class Answer:
        async def __aenter__(self) -> SimpleNamespace:
            if error:
                raise error
            return SimpleNamespace(status=status)

        async def __aexit__(self, *_: object) -> None:
            return None

    async def story() -> None:
        client = VestaboardClient(ip="192.0.2.1", api_key="test-key", session=SimpleNamespace(post=lambda *_, **__: Answer()))
        assert (await client.write_frame([[0] * 22] * 6), client.last_error) == (not reason, reason)
        async with VestaboardClient(ip="192.0.2.1", api_key="test-key") as own:
            assert own._active_session.timeout.total <= 30

    asyncio.run(story())
