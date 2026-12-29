"""Home Assistant gives no answer for a while, and nobody is there to help. The clock is made up, so an outage of hours takes no time."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from email.message import Message
from io import BytesIO
from logging import INFO
from pathlib import Path
from threading import Event
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from boardkeeper import home_assistant, service
from boardkeeper.plan import read
from boardkeeper.service import Service
from tests.day import MORNING
from tests.test_home_assistant import FORECAST, STATE
from tests.test_old_board import saved, shows
from tests.test_service import CHESS, HOME_TOKEN, PLAN

ADDRESS = "http://house.invalid:8123"
MINUTE, HOUR = 60.0, 3600.0
ANSWERS = {
    "/api/states/weather.home": STATE, "/api/services/weather/get_forecasts": FORECAST, "/api/calendars/calendar.family": [CHESS],
    "/api/states/sensor.old": {"attributes": shows("a")}, "/api/states/sensor.library": {"attributes": saved("kind")}}  # fmt: skip
#: How it fails, and after how many seconds. All of them say more than anybody should read in a log.
FAILS: dict[str, tuple[Callable[[], Exception], float]] = {
    "503": (lambda: HTTPError(f"{ADDRESS}/api/calendars/calendar.family", 503, "Chess club", Message(), BytesIO(b"Chess club")), 8.1),
    "refused": (lambda: URLError(ConnectionRefusedError(111, f"refused by {ADDRESS}")), 0.01),
    "timeout": (lambda: TimeoutError(f"{ADDRESS} timed out"), 10.0),
}
TASKS: dict[str, tuple[Callable[[Service], Callable[[], bool | None]], float]] = {
    "house": (lambda program: program._look, service.HOUSE), "old": (lambda program: program.read_old, service.OLD),
    "library": (lambda program: program.read_library, service.LIBRARY)}  # fmt: skip


class World(Event):
    """One of those that read, alone with a made-up clock. It is the `stop` of the program too, because that is where it waits."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str, *outages: tuple[float, float], steps: bool = False) -> None:
        super().__init__()
        self.now, self.outages, self.steps, self.asked, self.lost = 0.0, outages, steps, list[float](), False
        #: For each outage that was noticed how long after its end all was read again.
        self.back = list[float]()
        self.error, self.takes = FAILS[fails]
        monkeypatch.setattr(service, "monotonic", lambda: self.now)
        monkeypatch.setattr(home_assistant, "ask", self.ask)
        self.program = Service(read(PLAN.format(address=ADDRESS)), str(tmp_path / "board.db"), HOME_TOKEN, lambda: MORNING + timedelta(seconds=self.now))
        self.program.stop = self

    def ask(self, address: str, key: str, body: object, seconds: float) -> Any:
        self.asked.append(self.now)
        if any(begins <= self.now < ends for begins, ends in self.outages):
            self.goes_on(self.takes)
            raise self.error()
        self.goes_on(0.003)
        return next(answer for path, answer in ANSWERS.items() if address.removeprefix(ADDRESS).startswith(path))

    def goes_on(self, seconds: float) -> None:
        """The board is kept meanwhile. If it is not alive the program is started again, and that must not happen."""
        until = self.now + seconds
        while self.steps and self.now + service.STEP < until:
            self.now += service.STEP
            self.program.step()
            assert self.program.alive()
        self.now = until

    def wait(self, timeout: float | None = None) -> bool:
        lost = any(who in TASKS or who.startswith("read ") for who in self.program.keeper.broken())
        if self.lost and not lost:
            self.back.append(self.now - max(ends for _, ends in self.outages if ends <= self.now))
        self.lost, over = lost, self.now - self.outages[-1][1]
        assert timeout and (not lost or over < 2 * HOUR), "it never came back"
        if over > 0 and not lost:
            self.set()
            return True
        self.goes_on(timeout)
        return self.is_set()

    def run(self, who: str) -> None:
        does, seconds = TASKS[who]
        self.program._again(who, does(self.program), seconds)


@pytest.mark.parametrize("who", TASKS)
@pytest.mark.parametrize("fails", FAILS)
def test_it_reads_again_within_five_minutes_by_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, who: str, fails: str) -> None:
    """Whenever the outage ends: just before a question, in the middle of one, or just after the last one."""
    outages = [(at := number * (3 * HOUR + 7 * MINUTE), at + 47 * MINUTE + 4 * number) for number in range(1, 101)]
    world = World(tmp_path, monkeypatch, fails, *outages)
    world.run(who)
    assert len(world.back) > 60 and max(world.back) < 5 * MINUTE  # who asks once in an hour does not notice each of them


@pytest.mark.parametrize("fails", FAILS)
def test_two_hours_without_an_answer_cost_nothing_and_start_nothing_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, fails: str) -> None:  # fmt: skip
    caplog.set_level(INFO)
    world = World(tmp_path, monkeypatch, fails, (30 * MINUTE, 150 * MINUTE), steps=True)
    calendars = list[object]()

    def ask(*about: Any) -> Any:
        if world.lost:
            calendars.append(world.program.house.calendars)
        return world.ask(*about)

    monkeypatch.setattr(home_assistant, "ask", ask)
    world.run("house")
    program = world.program
    assert world.back and world.back[0] < 5 * MINUTE and program.house.weather
    assert calendars and all(known == calendars[0] and known for known in calendars)  # what it knew is still known
    assert program.keeper.state.shown and program.keeper.state.at > MORNING + timedelta(minutes=149)  # and the board went on all the time
    in_vain = [at for at in world.asked if 30 * MINUTE <= at < 150 * MINUTE]
    assert 2 * HOUR / service.HOUSE < len(in_vain) <= 2 * (2 * HOUR / service.AGAIN + 1)  # the weather and one calendar, and no storm
    about = [record.getMessage() for record in caplog.records if record.getMessage().startswith("read ")]
    lost, back = set(about[:2]), set(about[2:])
    reason = {"503": "HTTPError 503", "refused": "URLError", "timeout": "TimeoutError"}[fails]
    assert len(about) == 4 and lost == {f"read weather: {reason}", f"read family: {reason}"} and back == {"read weather: works again", "read family: works again"}
    assert not any(private in caplog.text for private in ("house.invalid", "8123", "http", "/api/", "calendar.family", "Chess", HOME_TOKEN))
