"""What the panel asks and tells, over a real connection on this machine."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import time, timedelta
from http.client import HTTPConnection
from pathlib import Path
from socket import SO_LINGER, SOL_SOCKET, create_connection
from struct import pack
from threading import Event, Thread
from typing import Any

import pytest

from boardkeeper.ai.desk import Desk
from boardkeeper.ai.memory import IDEAS
from boardkeeper.ai.memory import LONGEST as LONGEST_IDEA
from boardkeeper.ai.studio import REASONS, Studio
from boardkeeper.api import LONGEST, Api, serve
from boardkeeper.card import Level, Setting, Source
from boardkeeper.flaps import words
from boardkeeper.old_board import OLD
from boardkeeper.sources.drawings import Drawings
from boardkeeper.store import Hung
from tests.day import MORNING, Told, clock, flaps
from tests.test_keeper import Home
from tests.test_store import until
from tests.test_studio import studio
from tests.test_studio import words as wrote

TOKEN = "a-made-up-token-for-tests"


class Panel:
    def __init__(self, home: Home, make: Studio | None = None) -> None:
        self.home, self.lives, self.make = home, True, make or studio()[0]
        self.server = serve(Api(home.keeper, Desk(self.make)), TOKEN, 0, lambda: self.lives, "127.0.0.1")
        Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def raw(self, way: str, path: str, body: bytes = b"", token: str | None = TOKEN, **more: str) -> tuple[int, Any]:
        line = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        line.request(way, path, body or None, ({"Authorization": f"Bearer {token}"} if token is not None else {}) | {k.replace("_", "-"): v for k, v in more.items()})
        with line.getresponse() as answer:
            told = answer.status, json.loads(answer.read())
        line.close()
        return told

    def ask(self, path: str) -> Any:
        code, told = self.raw("GET", path)
        assert code == 200, told
        return told

    def tell(self, path: str, **told: Any) -> tuple[int, Any]:
        return self.raw("POST", path, json.dumps(told).encode())


@pytest.fixture
def panel(tmp_path: Path) -> Iterator[Panel]:
    sources: list[Source] = [clock(), Told("quote", every=60), Told("reminder", Level.REMINDER, 5, between=(30, 60)), Drawings()]
    home = Home(tmp_path, sources, fun=("drawings",), settings={"drawings": Setting(on=False)}, quiet=(time(22), time(6)))
    home.run(1)
    panel = Panel(home)
    yield panel
    panel.server.shutdown()
    panel.server.server_close()


def test_without_the_token_there_is_no_answer_and_nothing_happens(panel: Panel) -> None:
    for token in (None, "", "another", f"{TOKEN} "):
        assert panel.raw("GET", "/v1/board", token=token) == (401, {"why_not": "Who are you?"})
        assert panel.raw("POST", "/v1/message", b'{"words": "Hello"}', token=token)[0] == 401
    assert panel.home.shown == "Clock"


def test_whoever_watches_it_hears_only_that_it_lives(panel: Panel) -> None:
    assert panel.raw("GET", "/healthz", token=None) == (200, {"alive": True})
    panel.lives = False
    assert panel.raw("GET", "/healthz", token=None) == (503, {"alive": False})


def test_the_board_says_what_hangs_there_and_why_and_what_comes(panel: Panel) -> None:
    told = panel.ask("/v1/board")
    assert (told["why"], told["awake"], told["quiet"], told["faults"], told["cells"]) == ("Nothing else wants the board", True, ["22:00", "06:00"], {}, [list(row) for row in flaps(1)])
    assert told["now"] == "2026-01-05T07:01:00-05:00" and told["shown"] == {
        "card": "clock", "title": "Clock", "about": "for a test", "source": "clock", "name": "A source", "person": False,
        "since": "2026-01-05T07:00:15-05:00", "until": "2026-01-05T07:11:00-05:00"}
    assert [(one["title"], one["at"][11:16], one["awake"], one["back"]) for one in told["next"]] == [
        ("Quote", "07:11", True, False), ("Reminder", "07:30", True, False), ("Quote", "07:35", True, True), ("Clock", "07:46", True, False)]


def test_a_message_goes_up_and_another_one_waits(panel: Panel) -> None:
    code, told = panel.tell("/v1/message", words="Dinner  is\nready", frame="y", minutes=20, number="1")
    assert code == 200 and told["shown"]["title"] == "Dinner is ready" and told["shown"]["person"] and told["why"] == "Somebody sent it"
    assert told["cells"] == [list(row) for row in words("Dinner is\nready", "y")] and told["shown"]["until"][11:16] == "07:21"
    told = panel.tell("/v1/message", title="A picture", cells=flaps(63), minutes=5, wait=True, number="2")[1]
    assert told["shown"]["title"] == "Dinner is ready" and [(one["title"], one["at"][11:16], one["back"]) for one in told["line"]] == [("A picture", "07:21", False)]
    told = panel.tell("/v1/show", card=told["line"][0]["card"])[1]
    assert told["shown"]["title"] == "A picture" and [(one["title"], one["at"][11:16], one["back"]) for one in told["interrupted"]] == [("Dinner is ready", "07:06", False)]
    told = panel.tell("/v1/remove", card=told["shown"]["card"])[1]
    assert told["shown"]["title"] == "Dinner is ready" and told["interrupted"] == []


def test_what_was_interrupted_is_told_in_the_order_in_which_it_comes_back(panel: Panel) -> None:
    panel.home.run(11)
    for number in ("a", "b"):
        panel.tell("/v1/message", words=number, minutes=5, number=number)
        panel.home.run(2)
    told = panel.tell("/v1/look", source="quote")[1]
    assert [one["title"] for one in told["interrupted"]] == ["b", "a", "Quote"] and [one["at"][11:16] for one in told["interrupted"]] == ["07:17", "07:20", "07:23"]
    panel.home.run(1.5)
    told = panel.ask("/v1/board")
    assert (told["shown"]["title"], told["shown"]["since"][11:], told["why"]) == ("b", "07:17:00-05:00", "It was interrupted and goes on")


def test_a_reminder_that_was_interrupted_comes_back_first(panel: Panel) -> None:
    assert panel.home.run(30) == "Reminder"
    panel.tell("/v1/look", source="quote")
    told = panel.tell("/v1/message", words="Hello", minutes=5)[1]
    assert [one["title"] for one in told["interrupted"]][:2] == ["Reminder", "Quote"] and told["next"][0]["title"] == "Reminder"


def test_the_other_things_people_do(panel: Panel) -> None:
    for number in ("a", "b", "c"):
        panel.tell("/v1/message", words=number, minutes=5, wait=number != "a", number=number)
    told = panel.tell("/v1/earlier", card="message c", over="message b")[1]
    assert [one["title"] for one in told["line"]] == ["c", "b"]
    assert panel.tell("/v1/look", source="quote")[1]["shown"]["person"] is False
    assert panel.tell("/v1/clear")[1]["shown"]["title"] == "An empty board"
    assert panel.tell("/v1/surprise")[1]["shown"]["source"] == "drawings"


def test_what_cannot_be_done_has_a_reason_for_people(panel: Panel) -> None:
    assert panel.tell("/v1/look", source="reminder") == (409, {"why_not": "There is nothing to show now: A source"})
    assert panel.tell("/v1/message", words="word " * 60) == (422, {"why_not": "That is too much for the board. Use fewer words."})
    assert panel.tell("/v1/message", words="Party \U0001f389") == (422, {"why_not": "The board cannot show \U0001f389. Leave it out."})


GOOD: dict[str, Any] = {"words": "Hello"}
HALF: dict[str, Any] = {"cells": flaps(1), "title": "Half"}


@pytest.mark.parametrize("path, told", [
    ("message", {}), ("message", {"words": ""}), ("message", {"words": "  \n "}), ("message", {"words": 5}), ("message", {**GOOD, "minutes": 0}),
    ("message", {**GOOD, "minutes": "5"}), ("message", {**GOOD, "minutes": 10_000}), ("message", {**GOOD, "minutes": True}), ("message", {**GOOD, "frame": "purple"}),
    ("message", {**GOOD, "frame": ["y"]}), ("message", {**GOOD, "number": 5}), ("message", {**GOOD, "number": "5" * 90}), ("message", {"cells": flaps(1)}),
    ("message", {**HALF, "cells": [[1] * 22] * 5}), ("message", {**HALF, "cells": flaps(45)}), ("message", {**HALF, "cells": [[1.0] * 22] * 6}), ("message", {**HALF, "cells": 5}),
    ("show", {}), ("remove", {"card": None}), ("earlier", {"card": "a"}), ("look", {"source": 5}), ("quiet", {"was": None}), ("quiet", {"was": ["22:00", "06:00"], "is": "never"}),
    ("quiet", {"was": ["22:00", "06:00"], "is": ["25:00", "06:00"]}), ("source", {"source": "quote", "was": {}, "is": {}}), ("shelf/put", {"key": "a"}), ("shelf/take", {})])
def test_what_makes_no_sense_changes_nothing(panel: Panel, path: str, told: dict[str, Any]) -> None:
    before = panel.home.keeper.state
    code, answer = panel.tell(f"/v1/{path}", **told)
    assert code == 400 and answer["why_not"] == "The board does not understand that." and panel.home.keeper.state is before


def test_what_is_no_question_at_all(panel: Panel) -> None:
    for body in (b"[]", b"{", b'"a"', b"\xff\xfe"):
        assert panel.raw("POST", "/v1/message", body)[0] == 400
    assert panel.raw("POST", "/v1/message", b" " * (LONGEST + 1))[0] == 413
    assert panel.raw("POST", "/v1/message", b"{}", Content_Length="-5")[0] == 413
    assert panel.raw("GET", "/v1/message")[0] == panel.raw("POST", "/v1/board")[0] == panel.raw("GET", "/")[0] == 404
    assert panel.raw("GET", "/v1/history")[0] == panel.raw("GET", "/v1/history?day=x")[0] == panel.raw("GET", "/v1/history?day=2026-01-05&who=me")[0] == 400 == panel.raw("GET", "/v1/history?day=9999-12-31")[0]


def test_the_settings_of_a_source(panel: Panel) -> None:
    told = {one["source"]: one for one in panel.ask("/v1/sources")["sources"]}
    assert list(told) == ["clock", "quote", "reminder", "drawings"] and told["drawings"] == {
        "source": "drawings", "name": "Drawings", "fun": True, "last": None, "setting": {"on": False, "minutes": None, "rest": 0, "hours": None}}
    was, now_is = told["quote"]["setting"], {"on": True, "minutes": 5, "rest": 90, "hours": ["08:00", "20:00"]}
    assert panel.tell("/v1/source", source="quote", was=was, **{"is": now_is})[0] == 200
    assert panel.tell("/v1/source", source="quote", was=was, **{"is": now_is}) == (409, {"why_not": "Somebody else has just changed it. Look again."})
    assert panel.ask("/v1/sources")["sources"][1]["setting"] == now_is


def test_the_quiet_hours(panel: Panel) -> None:
    told = panel.tell("/v1/quiet", was=["22:00", "06:00"], **{"is": ["07:00", "08:00"]})[1]
    assert (told["quiet"], told["awake"], told["why"]) == (["07:00", "08:00"], False, "The board sleeps")
    told = panel.tell("/v1/quiet", was=["07:00", "08:00"], **{"is": None})[1]
    assert (told["quiet"], told["awake"]) == (None, True)


def test_the_shelf(panel: Panel) -> None:
    assert panel.tell("/v1/shelf/put", key="a", words="Be kind", was=None)[0] == 200
    assert panel.ask("/v1/shelf") == {"things": [{"key": "a", "title": "Be kind", "cells": [list(row) for row in words("Be kind")], "by_itself": True}]}
    theirs = 409, {"why_not": "This one is kept by the other program. Change it there."}
    assert panel.tell("/v1/shelf/take", key="old 1") == theirs == panel.tell("/v1/shelf/put", key="old 1", words="Be kind", was=None)
    seen = panel.ask("/v1/shelf")["things"][0]
    assert panel.tell("/v1/shelf/put", key="a", words="Be brave", was=seen)[0] == 200
    assert panel.tell("/v1/shelf/put", key="a", words="Be brave", was=seen)[0] == 200  # a double tap
    faster = panel.tell("/v1/shelf/put", key="a", words="Be quick", was=seen)
    assert faster[0] == 409 and "Somebody else" in faster[1]["why_not"] and panel.ask("/v1/shelf")["things"][0]["title"] == "Be brave"
    assert panel.tell("/v1/shelf/put", key="a", words="Be quick", was=None)[0] == 409
    seen = panel.ask("/v1/shelf")["things"][0]
    assert panel.tell("/v1/shelf/put", key="a", words="Be brave", was=seen, by_itself=False)[0] == 200
    assert not panel.ask("/v1/shelf")["things"][0]["by_itself"]
    assert panel.tell("/v1/shelf/put", key="a", words="Be quick", was=seen)[0] == 409  # somebody has changed only that
    assert panel.tell("/v1/shelf/put", key="a", words="Be quick", was=panel.ask("/v1/shelf")["things"][0], by_itself=False)[0] == 200
    assert panel.tell("/v1/shelf/put", key="b", words="Hi", was=None, by_itself="no")[0] == 400
    panel.tell("/v1/shelf/take", key="a")
    assert panel.ask("/v1/shelf") == {"things": []}
    assert panel.tell("/v1/shelf/put", key="a", words="Be quick", was={"title": "Be brave", "cells": words("Be brave")})[0] == 409  # it is gone


def test_half_a_sign_is_refused_and_all_that_comes_after_it_is_kept(panel: Panel) -> None:
    """A title that somebody has cut in the middle of an emoji."""
    half, cells = "Hi \ud83d", words("Hi")
    for way, told in (
        ("message", {"cells": cells, "title": half}), ("message", {"words": "Hi", "number": half}), ("shelf/put", {"key": "b", "cells": cells, "title": half, "was": None}),
        ("shelf/put", {"key": half, "words": "Hi", "was": None}), ("shelf/take", {"key": half}), ("look", {"source": half})):  # fmt: skip
        assert panel.tell(f"/v1/{way}", **told)[0] == 400
    assert panel.tell("/v1/message", cells=cells, title="Hi \U0001f600")[0] == 200
    panel.tell("/v1/shelf/put", key="a", words="Be kind", was=None)
    panel.home.start()
    assert panel.home.shown == "Hi \U0001f600" and [thing.key for thing in panel.home.store.shelf()] == ["a"] and panel.home.keeper.broken() == {}


def test_what_comes_with_a_question_is_no_next_question(panel: Panel) -> None:
    inner = "GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n"
    for more in (f"Content-Length: {len(inner)}\r\n\r\n{inner}", f"Transfer-Encoding: chunked\r\n\r\n{len(inner):x}\r\n{inner}\r\n0\r\n\r\n"):
        with create_connection(("127.0.0.1", panel.server.server_port), 5) as line:
            line.sendall(f"GET /healthz HTTP/1.1\r\nHost: x\r\n{more}".encode())
            told = b""
            while part := line.recv(4096):
                told += part
        assert told.count(b"HTTP/1.1") == 1 and b"200" in told and json.loads(told.split(b"\r\n\r\n", 1)[1]) == {"alive": True}


def test_a_day_of_the_past_of_this_program_and_of_the_old_one(panel: Panel) -> None:
    panel.home.store.wrote(OLD, Hung(MORNING, "17", "weather_schedule", "Weather", "", "", flaps(2)))
    panel.home.store.wrote(OLD, Hung(MORNING + timedelta(days=1), "18", "weather_schedule", "Weather", "", "", flaps(2)))
    own, old = (panel.ask(f"/v1/history?day=2026-01-05{who}")["hung"] for who in ("", "&who=old"))
    assert [(one["title"], one["at"], one["why"], one["turns"]) for one in own] == [("Clock", "2026-01-05T07:00:15-05:00", "Nothing else wants the board", 1)]
    assert [(one["card"], one["at"]) for one in old] == [("17", "2026-01-05T07:00:00-05:00")]
    assert len(panel.ask("/v1/history?day=2026-01-06&who=old")["hung"]) == 2  # the one of the day before still hung there


def test_one_who_hangs_up_is_nobody_to_worry_about(panel: Panel, capfd: pytest.CaptureFixture[str]) -> None:
    for sent in (b"", b"GET /v1/bo", b"POST /v1/message HTTP/1.1\r\nContent-Length: 50\r\n\r\n{"):
        with create_connection(("127.0.0.1", panel.server.server_port)) as line:
            line.setsockopt(SOL_SOCKET, SO_LINGER, pack("ii", 1, 0))  # so that the other side gets an error
            line.sendall(sent)
    assert panel.ask("/v1/board") and capfd.readouterr().err == ""


def test_an_error_is_no_silence(panel: Panel, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def fails(state: object) -> None:
        raise RuntimeError("Dinner with somebody")

    monkeypatch.setattr(panel.home.keeper, "next", fails)
    assert panel.raw("GET", "/v1/board?with=secret") == (500, {"why_not": "The board does not work right now."})
    assert "No answer to /v1/board: RuntimeError in test_api.py, line " in caplog.text and "secret" not in caplog.text and "Dinner" not in caplog.text


# The AI


@pytest.fixture
def asks(tmp_path: Path) -> Iterator[tuple[Panel, Any]]:
    """A panel at a board with an AI that only pretends."""
    make, ai, _, _ = studio(wrote("A cat can sleep\nall day", "A dog can not", border="red"))
    panel = Panel(Home(tmp_path), make)
    yield panel, ai
    panel.server.shutdown()
    panel.server.server_close()


def test_a_wish_gets_a_number_at_once_and_with_it_the_piece(asks: tuple[Panel, Any]) -> None:
    panel, ai = asks
    go = Event()
    ai.during = lambda: go.wait(10)
    code, told = panel.tell("/v1/ai/make", kind="message", wish="cats")
    assert code == 200 and "shown" in told and panel.tell("/v1/ai/make", kind="message", wish="CATS")[1]["number"] == told["number"]
    where = f"/v1/ai/made?number={told['number']}"
    assert panel.ask(where) == {"working": True, "piece": None, "why_not": ""}
    go.set()
    until(lambda: not panel.ask(where)["working"])
    piece = panel.ask(where)["piece"]
    assert (piece["words"], piece["frame"], piece["title"]) == ("A cat can sleep\nall day", "r", "A cat can sleep all day") and len(ai.asked) == 1
    assert panel.home.shown == ""  # it is an answer, and nothing on the board
    assert panel.tell("/v1/message", words=piece["words"], frame=piece["frame"], minutes=5)[1]["cells"] == piece["cells"]


def test_a_quote_has_who_said_it(asks: tuple[Panel, Any]) -> None:
    panel, ai = asks
    ai.answers = [wrote("Be kind", source="Robo, a film")]
    where = f"/v1/ai/made?number={panel.tell('/v1/ai/make', kind='message', wish='a quote')[1]['number']}"
    until(lambda: not panel.ask(where)["working"])
    assert panel.ask(where)["piece"]["by"] == "Robo, a film"


def test_who_stops_it_hears_no_more_of_it(asks: tuple[Panel, Any]) -> None:
    panel, ai = asks
    go = Event()
    ai.during = lambda: go.wait(10)
    number = panel.tell("/v1/ai/make", kind="message", wish="cats")[1]["number"]
    assert panel.tell("/v1/ai/stop", number=number)[0] == 200
    go.set()
    assert panel.ask(f"/v1/ai/made?number={number}") == {"working": False, "piece": None, "why_not": "Stopped."}


def test_ideas_and_what_is_left_for_today(asks: tuple[Panel, Any]) -> None:
    panel, _ = asks
    assert panel.ask("/v1/ai") == {"on": True, "kinds": [{"kind": "message", "left": 60, "ideas": []}, {"kind": "picture", "left": 30, "ideas": []}]}
    told = panel.tell("/v1/ai/keep", kind="message", idea=" Random  film quote")[1]
    assert told["kinds"][0]["ideas"] == [{"idea": "Random film quote", "by_itself": False}] and "shown" in told
    told = panel.tell("/v1/ai/keep", kind="message", idea="random film quote", by_itself=True)[1]
    assert told["kinds"][0]["ideas"] == [{"idea": "Random film quote", "by_itself": True}] == panel.ask("/v1/ai")["kinds"][0]["ideas"]
    assert panel.tell("/v1/ai/forget", kind="message", idea="Random film quote")[1]["kinds"][0]["ideas"] == []
    for number in range(IDEAS):
        panel.tell("/v1/ai/keep", kind="picture", idea=f"idea {number}")
    assert panel.tell("/v1/ai/keep", kind="picture", idea="one more") == (409, {"why_not": "There are 24 ideas already. Take one away first."})
    assert panel.tell("/v1/ai/keep", kind="picture", idea="x" * (LONGEST_IDEA + 1)) == (409, {"why_not": "An idea is one line of at most 120 letters."})


def test_an_idea_that_cannot_be_saved_is_an_answer_and_no_fault(asks: tuple[Panel, Any]) -> None:
    panel, _ = asks

    def full(known: object) -> None:
        raise OSError("full")

    panel.make.memory.save = full
    for path in ("keep", "forget"):
        assert panel.tell(f"/v1/ai/{path}", kind="message", idea="cats") == (409, {"why_not": "The board cannot save anything right now. Try again later."})


@pytest.mark.parametrize("path, about", [
    ("make", {"kind": "film", "wish": "cats"}), ("make", {"kind": ["message"], "wish": "cats"}), ("make", {"kind": "message", "wish": 5}), ("make", {"kind": "message"}),
    ("keep", {"kind": "message", "idea": "cats", "by_itself": 1}), ("keep", {"idea": "cats"}), ("forget", {"kind": "message"}), ("stop", {})])
def test_what_makes_no_sense_is_no_wish(asks: tuple[Panel, Any], path: str, about: dict[str, Any]) -> None:
    panel, ai = asks
    assert panel.tell(f"/v1/ai/{path}", **about)[0] == 400 and not ai.asked and panel.ask("/v1/ai")["kinds"][0]["ideas"] == []


def test_without_a_key_it_says_so_and_a_drawing_of_our_own_comes_all_the_same(tmp_path: Path) -> None:
    make = studio()[0]
    make.ai = None
    panel = Panel(Home(tmp_path), make)
    assert panel.ask("/v1/ai")["on"] is False and [kind["left"] for kind in panel.ask("/v1/ai")["kinds"]] == [0, 0]
    for wish, piece, why_not in (("quantum physics", False, REASONS["off"]), ("a cat", True, "")):
        where = f"/v1/ai/made?number={panel.tell('/v1/ai/make', kind='picture', wish=wish)[1]['number']}"
        until(lambda where=where: not panel.ask(where)["working"])  # type: ignore[misc]
        assert (panel.ask(where)["piece"] is not None, panel.ask(where)["why_not"]) == (piece, why_not)
    assert panel.ask("/v1/ai/made?number=77")["why_not"] == REASONS["down"]
    panel.server.shutdown()
    panel.server.server_close()
