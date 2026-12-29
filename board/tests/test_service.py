"""All of it together: a small server on this machine that answers as Home Assistant does, and the program as it runs."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from typing import Any

import pytest

from boardkeeper import service
from boardkeeper.ai import NoAnswer
from boardkeeper.ai.memory import Known
from boardkeeper.ai.studio import MESSAGE
from boardkeeper.card import Setting
from boardkeeper.house import House
from boardkeeper.keeper import OWN
from boardkeeper.old_board import OLD
from boardkeeper.plan import read
from boardkeeper.service import Service
from boardkeeper.store import AWAY
from tests.day import MORNING, ZONE, flaps
from tests.test_home_assistant import FORECAST, STATE
from tests.test_old_board import saved, shows
from tests.test_store import until
from tests.test_studio import Told as Pretends
from tests.test_studio import words as wrote

TOKEN, HOME_TOKEN = "a-made-up-token-for-tests", "another-made-up-token"
PLAN = """
zone = "America/New_York"
[home_assistant]
address = "{address}"
weather = "weather.home"
old = "sensor.old"
old_library = "sensor.library"
[calendars.family]
entity = "calendar.family"
name = "Family"
gives = ["agenda", "reminder"]
"""


class Fake(HTTPServer):
    asked: list[tuple[str, str]]
    answers: dict[str, Any]
    #: It says no with this number, whatever it knows.
    no: int | None

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


@pytest.fixture
def home() -> Iterator[Fake]:
    class Answer(BaseHTTPRequestHandler):
        server: Fake

        def do_GET(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"] or 0))
            self.server.asked.append((self.command, self.path.split("?")[0]))
            found = next((answer for path, answer in self.server.answers.items() if self.path.startswith(path)), None)
            known = found is not None and self.headers["Authorization"] == f"Bearer {HOME_TOKEN}"
            self.send_response(self.server.no or (200 if known else 401))
            self.end_headers()
            self.wfile.write(json.dumps(found if known else {}).encode())

        do_POST = do_GET

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = Fake(("127.0.0.1", 0), Answer)
    server.asked, server.no = [], None
    server.answers = {
        "/api/states/weather.home": STATE, "/api/services/weather/get_forecasts": FORECAST, "/api/calendars/calendar.family": [],
        "/api/states/sensor.old": {"attributes": shows("a")}, "/api/states/sensor.library": {"attributes": saved("kind")}}
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def made(home: Fake, tmp_path: Path, clock: Callable[[], datetime] = lambda: MORNING) -> Service:
    return Service(read(PLAN.format(address=home.address)), str(tmp_path / "board.db"), HOME_TOKEN, clock)


def failed(program: Service) -> dict[str, str]:
    """Who gave no answer. What the sources say about a house that nobody has read is only what follows from it."""
    return {who: what for who, what in program.keeper.broken().items() if what != "Unread"}


def test_what_gives_no_answer_is_a_fault_until_it_does(home: Fake, tmp_path: Path) -> None:
    program, calendar = made(home, tmp_path), home.answers.pop("/api/calendars/calendar.family")
    program.read_house()
    assert program.keeper.broken() == {"read family": "HTTPError 401"} and program.house.weather
    home.answers["/api/calendars/calendar.family"] = calendar
    program.read_house()
    assert program.keeper.broken() == {}


def test_the_log_has_the_number_of_a_no_and_nothing_of_what_is_private(home: Fake, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Also if the answer that says no has a calendar in it."""
    home.answers["/api/calendars/calendar.family"] = [CHESS]
    program, home.no = made(home, tmp_path), 503
    for who, does in (("house", program._look), ("old", program.read_old), ("library", program.read_library)):
        assert not program._try(who, does)
    said = sorted(record.getMessage().split(" in ")[0] for record in caplog.records)
    assert said == ["library: HTTPError 503", "old: HTTPError 503", "read family: HTTPError 503", "read weather: HTTPError 503"]
    assert said == sorted(f"{who}: {what.split(' in ')[0]}" for who, what in failed(program).items())  # the panel shows the same
    for private in (home.address, "127.0.0.1", str(home.server_port), "http://", "/api/", "weather.home", "calendar.family", "sensor.", "Chess", HOME_TOKEN):
        assert private not in caplog.text


def test_a_time_without_the_old_one_is_said_to_be_one(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [MORNING]
    program = made(home, tmp_path, lambda: now[0])
    program.read_old()
    answer = home.answers.pop("/api/states/sensor.old")
    now[0] += timedelta(minutes=2)
    home.answers["/api/states/sensor.old"] = answer
    program.read_old()
    del home.answers["/api/states/sensor.old"]
    now[0] += timedelta(minutes=20)
    with pytest.raises(OSError):
        program.read_old()
    home.answers["/api/states/sensor.old"] = answer
    program.read_old()

    def old(program: Service) -> list[tuple[str, float]]:
        return [(one.why, (one.at - MORNING) / timedelta(minutes=1)) for one in program.store.hung(OLD, MORNING, MORNING + timedelta(days=1))]

    assert old(program) == [("", 0), (AWAY, 2), ("", 22)]
    with monkeypatch.context() as broken:
        broken.setattr("boardkeeper.old_board.look", lambda *about: 1 / 0)
        for _ in range(3):  # nobody can read it, so nobody knows, and that is written down once
            now[0] += timedelta(minutes=8)
            with pytest.raises(ZeroDivisionError):
                program.read_old()
    program.read_old()
    assert old(program)[3:] == [(AWAY, 22), ("", 46)]
    program.step()
    program.keeper.save()
    program.store.close()
    now[0] += timedelta(minutes=10)
    again = made(home, tmp_path, lambda: now[0])  # nobody has looked while it was away itself
    again.read_old()
    assert old(again)[5:] == [(AWAY, 46), ("", 56)]


def test_one_that_fails_stops_no_other(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("STEP", "HOUSE", "OLD", "LIBRARY"):
        monkeypatch.setattr(service, name, 0.01)
    home.answers["/api/states/sensor.old"] = {"attributes": {}}
    program = made(home, tmp_path)
    monkeypatch.setattr(program.reader, "read", lambda house, now: 1 / 0)
    running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
    running.start()
    until(lambda: {who: what.split()[0] for who, what in failed(program).items()} == {"house": "ZeroDivisionError", "old": "KeyError"})
    until(lambda: len(program.store.shelf()) == 1)
    assert program.keeper.state.shown and program.alive()
    program.stop.set()
    running.join(5)
    assert not running.is_alive()


def test_it_is_not_alive_if_nobody_keeps_the_board(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program, now = made(home, tmp_path), monotonic()
    monkeypatch.setattr(service, "monotonic", lambda: now + service.STUCK + 1)
    assert not program.alive()
    program.step()
    assert program.alive()


def test_after_a_start_it_knows_the_house_before_it_judges_what_hung_there(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Else a card of the calendar would be over at each start, only because nobody has read the calendar yet."""
    soon = MORNING + timedelta(minutes=20)
    home.answers["/api/calendars/calendar.family"] = [
        {"summary": "Chess club", "start": {"dateTime": soon.isoformat()}, "end": {"dateTime": (soon + timedelta(hours=1)).isoformat()}}]
    monkeypatch.setattr(service, "STEP", 0.01)
    for _ in range(2):
        program = made(home, tmp_path)
        running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
        running.start()
        steps = program.keeper.state
        until(lambda before=steps, keeper=program.keeper: keeper.state is not before)  # type: ignore[misc]
        program.stop.set()
        running.join(5)
    hung = made(home, tmp_path).store.hung(OWN, MORNING - timedelta(days=1), MORNING + timedelta(days=1))
    assert [one.source for one in hung] == ["reminder"]


CHESS = {"summary": "Chess club", "start": {"dateTime": (MORNING + timedelta(minutes=20)).isoformat()}, "end": {"dateTime": (MORNING + timedelta(hours=1)).isoformat()}}


@pytest.fixture
def chess(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], Service]:
    """The board after a new start in the middle of a reminder. *home* is the house."""
    for name in ("STEP", "SOON"):
        monkeypatch.setattr(service, name, 0.02)
    home.answers["/api/calendars/calendar.family"] = [CHESS]
    program = made(home, tmp_path)
    program.read_house()
    program.step()
    assert program.keeper.state.shown and program.keeper.state.shown.card.title == "Chess club"
    program.keeper.save()
    program.store.close()
    return lambda: made(home, tmp_path)


def title(program: Service) -> str:
    return program.keeper.state.shown.card.title if program.keeper.state.shown else ""


def test_after_a_power_cut_the_house_is_asked_again_soon_and_nothing_is_lost(home: Fake, chess: Callable[[], Service]) -> None:
    """Both start together, and the house needs longer."""
    answers, home.answers = home.answers, {}
    program = chess()
    running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
    running.start()
    until(lambda: title(program) == "Clock")
    assert [held.card.title for held in program.keeper.state.interrupted] == ["Chess club"] and program.keeper.broken()["source reminder"] == "Unread"
    home.answers = answers
    until(lambda: title(program) == "Chess club")
    until(lambda: program.keeper.broken() == {} and program.store.shelf())  # the saved messages too, and not only after an hour
    assert service.HOUSE == 300 and service.LIBRARY == 3600
    asked = len(home.asked)
    sleep(0.3)
    assert len(home.asked) == asked  # now it has time
    program.stop.set()
    running.join(5)


def test_a_value_that_is_gone_for_good_is_no_outage(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Else all of the house would be asked more often for ever."""
    program, missing = made(home, tmp_path), list[str]()
    assert program._look()
    monkeypatch.setattr(program.reader, "read", lambda house, now: missing)
    for missing, well in ((["Water: HTTPError 404", "weather by the hour: TimeoutError"], True), (["Water: HTTPError 503", "family: HTTPError 503"], False)):
        assert program._look() is well
        assert set(failed(program)) == {f"read {what.split(': ')[0]}" for what in missing}


def test_what_never_answers_is_not_asked_so_often_for_ever(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "SOON", 0.02)
    monkeypatch.setattr(service, "EARLY", 0.2)
    del home.answers["/api/calendars/calendar.family"]
    program = made(home, tmp_path)
    running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
    running.start()
    sleep(0.5)
    asked = home.asked.count(("GET", "/api/calendars/calendar.family"))
    sleep(0.2)
    assert 2 < asked == home.asked.count(("GET", "/api/calendars/calendar.family"))
    program.stop.set()
    running.join(5)


@pytest.mark.parametrize("act", [
    lambda keeper: keeper.message(flaps(1), "A tap", 1), lambda keeper: keeper.set_quiet(None, None), lambda keeper: keeper.change("clock", Setting(), Setting(minutes=5))])
def test_a_tap_before_the_house_is_known_takes_nothing_from_the_board(home: Fake, chess: Callable[[], Service], act: Callable[[Any], None]) -> None:
    program = chess()
    act(program.keeper)
    assert "Chess club" in [held.card.title for held in program.keeper.state.interrupted] and title(program) in ("A tap", "Clock")
    program.read_house()
    program.keeper.clock = lambda: MORNING + timedelta(minutes=1)
    program.step()
    assert title(program) == "Chess club"


def test_a_house_that_gives_no_answer_at_all_does_not_hold_up_the_board(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("FIRST", "SLOW", "STEP"):
        monkeypatch.setattr(service, name, 0.2)
    program, answer = made(home, tmp_path, lambda: datetime.now(ZONE)), Event()

    def silent(house: House, now: datetime) -> list[str]:
        answer.wait(30)
        return []

    monkeypatch.setattr(program.reader, "read", silent)
    running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
    running.start()
    until(lambda: program.keeper.state.shown)
    until(lambda: failed(program) == {"house": "no answer for a while"})
    at = program.keeper.state.at
    until(lambda: program.keeper.state.at > at)
    program.stop.set()
    running.join(5)
    assert not running.is_alive() and not answer.is_set()
    answer.set()
    kept = made(home, tmp_path).store.state()
    assert kept and kept.at == program.keeper.state.at  # what is not saved at each step is saved at the end


AI_PLAN = """
[ai]
address = "http://127.0.0.1:1"
messages = ["cats"]
[settings]
quote = { on = false }
riddle = { on = false }
drawings = { on = false }
messages = { on = false }
"ai picture" = { on = false }
[settings."ai message"]
minutes = 5
"""


@pytest.fixture
def lively(home: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Service]:
    """The program with an AI that only pretends. A minute of the board is over at each look at the clock of this machine, or almost."""
    monkeypatch.setattr(service, "STEP", 0.002)
    monkeypatch.setattr(service, "MAKE", 0.002)

    def program(ai: Pretends | None, plan: str = AI_PLAN, minute: float = 0.02) -> Service:
        start = monotonic()
        return Service(read(PLAN.format(address=home.address) + plan), str(tmp_path / "board.db"), HOME_TOKEN,
                       lambda: MORNING + timedelta(minutes=(monotonic() - start) / minute), ai=ai)  # fmt: skip

    return program


def lives(program: Service, *until_then: Callable[[], object]) -> None:
    running = Thread(target=program.run, args=(TOKEN, 0), daemon=True)
    running.start()
    for one in until_then:
        until(one)
    program.stop.set()
    running.join(5)
    assert not running.is_alive()


def test_what_the_ai_makes_hangs_there_when_its_turn_comes(lively: Callable[..., Service]) -> None:
    program = lively(Pretends(wrote("A cat can sleep")))
    lives(program, lambda: title(program) == "A cat can sleep")
    assert "ai message" not in program.keeper.broken()
    again = lively(None)  # what is paid for, and what it has cost, is known after a new start, also if there is no key any more
    assert again.studio.memory.known.requests["message itself"] >= 1 and again.studio.memory.known.dollars["itself"] > 0
    assert again.stocks[0]._made == program.stocks[0]._made and again.stocks[0]._made


def test_an_ai_that_gives_no_answer_is_a_fault_and_the_board_goes_on(lively: Callable[..., Service]) -> None:
    ai = Pretends(NoAnswer("late"))
    program = lively(ai)

    def fault() -> bool:
        there = program.keeper.broken().get("ai message") == "the AI gave no answer" and title(program) != ""
        ai.answers = [wrote("A cat can sleep")] if there else ai.answers
        return there

    lives(program, fault, lambda: title(program) == "A cat can sleep")
    assert "ai message" not in program.keeper.broken()


@pytest.mark.parametrize("plan, key", [(AI_PLAN, False), ("", True), (AI_PLAN + "on = false\n", True)])
def test_nothing_is_asked_without_a_key_or_a_wish_for_it(lively: Callable[..., Service], plan: str, key: bool) -> None:
    ai = Pretends(wrote("A cat can sleep"))
    program = lively(ai if key else None, plan)
    end = MORNING + timedelta(minutes=30)
    lives(program, lambda: program.keeper.state.at > end)
    assert not ai.asked and not any(who.startswith(("ai", "make")) for who in program.keeper.broken())


def test_without_a_key_nothing_comes_from_the_ai_also_not_what_would_cost_nothing(lively: Callable[..., Service]) -> None:
    """A card of the source "AI pictures" would tell a family that there is one."""
    program, end = lively(None, '[ai]\naddress = "a"\npictures = ["a cat"]\n[settings."ai picture"]\nminutes = 5\n', 0.005), MORNING + timedelta(hours=8)
    lives(program, lambda: program.keeper.state.at > end)
    assert "ai picture" not in program.keeper.state.last


def test_what_cannot_be_written_down_is_not_asked(lively: Callable[..., Service], monkeypatch: pytest.MonkeyPatch) -> None:
    ai = Pretends(wrote("A cat can sleep"))
    program = lively(ai)

    def full(name: str, told: object) -> None:
        raise OSError("full")

    monkeypatch.setattr(program.store, "surely", full)
    lives(program, lambda: program.keeper.broken().get("ai message"))
    assert not ai.asked and title(program) and program.keeper.broken()["ai message"] == "nobody could write down what it costs"


def test_the_program_before_this_one_may_still_be_there(lively: Callable[..., Service]) -> None:
    """Each of them reads what today has cost before it asks."""
    both = [lively(Pretends(wrote("A cat can sleep"), dollars=0.01)) for _ in range(2)]
    for number in range(6):
        both[number % 2].studio.make(MESSAGE, f"cats {number}")
    assert [program.studio.memory.known.requests["message people"] for program in both] == [5, 6]
    both[0].store.tell("ai memory", {"ideas": [["cats"]]})  # nobody can read that, so what this one knows itself still counts
    both[1].studio.make(MESSAGE, "cats and dogs")
    assert both[1].studio.memory.known.requests["message people"] == 7


def test_a_memory_that_nobody_can_read_begins_with_nothing(lively: Callable[..., Service]) -> None:
    program = lively(None)
    program.store.tell("ai memory", {"ideas": [["cats"]]})
    program.store.close()
    assert lively(None).studio.memory.known == Known()


def test_the_key_comes_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from boardkeeper import __main__ as program

    found = list[Any]()

    class Only(Service):
        def run(self, token: str, port: int) -> None:
            found.append(self.studio.ai)

    monkeypatch.setattr(program, "Service", Only)
    (tmp_path / "plan.toml").write_text(PLAN + AI_PLAN)
    for name, value in {"BOARD_TOKEN": TOKEN, "HA_TOKEN": HOME_TOKEN, "BOARD_PLAN": str(tmp_path / "plan.toml"), "BOARD_FILE": str(tmp_path / "board.db")}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AI_KEY", raising=False)
    for key in (None, " \n", "test-key\n"):
        if key is not None:
            monkeypatch.setenv("AI_KEY", key)
        program.main()
    (tmp_path / "plan.toml").write_text(PLAN)
    program.main()
    assert found[:2] == [None, None] and (found[2].address, found[2].key) == ("http://127.0.0.1:1", "test-key") and found[3] is None


def test_the_program_itself(home: Fake, tmp_path: Path) -> None:
    (tmp_path / "plan.toml").write_text(PLAN.format(address=home.address))
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as free:
        port = free.server_port
    about: Mapping[str, str] = {
        "BOARD_PLAN": str(tmp_path / "plan.toml"), "BOARD_FILE": str(tmp_path / "board.db"), "BOARD_PORT": str(port), "BOARD_TOKEN": TOKEN,
        "HA_TOKEN": HOME_TOKEN, "PATH": os.environ["PATH"]}

    def ask(path: str) -> Any:
        try:
            line = HTTPConnection("127.0.0.1", port, timeout=5)
            line.request("GET", path, headers={"Authorization": f"Bearer {TOKEN}"})
            return json.loads(line.getresponse().read())
        except OSError:
            return None

    folder = Path(__file__).resolve().parents[1]
    with subprocess.Popen([sys.executable, "-m", "boardkeeper"], cwd=folder, env=about, stderr=subprocess.PIPE, text=True) as program:
        try:
            until(lambda: (ask("/v1/board") or {}).get("shown"))
            until(lambda: ask("/v1/shelf")["things"])
            day = datetime.now().astimezone().date()
            until(lambda: any(ask(f"/v1/history?who=old&day={day + timedelta(days=more)}")["hung"] for more in (-1, 0)))
            assert ask("/healthz") == {"alive": True} and ask("/v1/board")["faults"] == {}
        finally:
            program.send_signal(signal.SIGTERM)
            said = program.communicate(timeout=20)[1]
    assert program.returncode == 0 and "The board is kept" in said and TOKEN not in said and HOME_TOKEN not in said
    assert {way for way, path in home.asked if path != "/api/services/weather/get_forecasts"} == {"GET"}
    store = made(home, tmp_path).store
    assert store.state() is not None and store.last(OWN) and (old := store.last(OLD)) and old.cells == flaps(1)


@pytest.mark.parametrize("missing", ["BOARD_TOKEN", "HA_TOKEN", "BOARD_PLAN", "BOARD_FILE"])
def test_without_what_it_needs_it_does_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    from boardkeeper.__main__ import main

    (tmp_path / "plan.toml").write_text(PLAN)
    for name, value in {"BOARD_TOKEN": TOKEN, "HA_TOKEN": HOME_TOKEN, "BOARD_PLAN": str(tmp_path / "plan.toml"), "BOARD_FILE": str(tmp_path / "board.db")}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing)
    with pytest.raises(KeyError, match=missing):
        main()
    monkeypatch.setenv("BOARD_TOKEN", "short")
    monkeypatch.setenv("HA_TOKEN", HOME_TOKEN)
    with pytest.raises(SystemExit, match="too short"):
        main()
    assert not (tmp_path / "board.db").exists()
