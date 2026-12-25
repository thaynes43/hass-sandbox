"""How the panel asks and tells: small answers in JSON, and only for who has the token."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import datetime, time, timedelta
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging import getLogger
from typing import Any
from urllib.parse import parse_qs, urlsplit

from boardkeeper.card import SHOWN, Card, Level, Setting
from boardkeeper.core import Held
from boardkeeper.errors import Not, named
from boardkeeper.flaps import Cells, DoesNotFit, NoFlap, cells, words
from boardkeeper.keeper import OWN, Keeper, Next, hours, setting, told_hours, told_setting
from boardkeeper.old_board import OLD, THEIRS
from boardkeeper.sources.shelf import Thing
from boardkeeper.store import Hung

#: No question is longer, in bytes. Six rows of flaps are about 500.
LONGEST = 8000
#: A message hangs no longer than this many minutes, and has a title of so many signs.
MINUTES, TITLE = 12 * 60, 80
#: Whoever says nothing for so many seconds is gone.
PATIENCE = 10

_log = getLogger(__name__)
_Told = dict[str, Any]


class _Wrong(ValueError):
    """What was asked makes no sense."""


class Api:
    """The answers. What it gives and takes is plain data, so that a test needs no network."""

    def __init__(self, keeper: Keeper) -> None:
        self.keeper = keeper
        self.asks: Mapping[str, Callable[[Mapping[str, str]], _Told]] = {
            "/v1/board": lambda about: self.board(), "/v1/sources": lambda about: self.sources(), "/v1/history": self.history,
            "/v1/shelf": lambda about: self.shelf(),
        }  # fmt: skip
        self.tells: Mapping[str, Callable[[_Told], None]] = {
            "/v1/message": self.message, "/v1/clear": lambda told: keeper.clear(), "/v1/surprise": lambda told: keeper.surprise(),
            "/v1/look": lambda told: keeper.look(_word(told, "source")), "/v1/show": lambda told: keeper.show(_word(told, "card")),
            "/v1/remove": lambda told: keeper.remove(_word(told, "card")),
            "/v1/earlier": lambda told: keeper.earlier(_word(told, "card"), _word(told, "over")),
            "/v1/quiet": lambda told: keeper.set_quiet(_hours(told, "was"), _hours(told, "is")),
            "/v1/source": lambda told: keeper.change(_word(told, "source"), _setting(told, "was"), _setting(told, "is")),
            "/v1/shelf/put": self.put, "/v1/shelf/take": lambda told: keeper.store.take(_ours(told)),
        }  # fmt: skip

    # What one can ask.

    def board(self) -> _Told:
        keeper = self.keeper
        state, now, names = keeper.state, keeper.clock(), {source.key: source.name for source in keeper.sources}
        shown, coming = state.shown, keeper.next(state)

        def card(card: Card) -> _Told:
            return {
                "card": card.key, "title": card.title, "about": card.about, "source": card.source, "name": names.get(card.source, ""),
                "person": card.level is Level.PERSON and SHOWN not in card.key,
            }  # fmt: skip

        def waits(held: Held) -> _Told:
            at = next((one.at for one in coming if one.card and one.card.key == held.card.key), None)
            return {**card(held.card), "at": _iso(at), "back": bool(held.hung)}

        def comes(one: Next) -> _Told:
            return {"at": _iso(one.at), "awake": one.awake, "back": one.back, **(card(one.card) if one.card else {"card": "", "title": ""})}

        return {
            "now": _iso(now), "awake": state.awake, "quiet": told_hours(keeper.quiet), "why": str(state.why), "cells": state.cells,
            "shown": {**card(shown.card), "since": _iso(now - shown.this_time), "until": _iso(coming[0].at if coming else None)} if shown else None,
            "interrupted": [waits(held) for held in sorted(state.interrupted, key=lambda held: held.card.level)[::-1]],
            "line": [waits(held) for held in state.line], "next": [comes(one) for one in coming], "faults": keeper.broken(),
        }  # fmt: skip

    def sources(self) -> _Told:
        keeper = self.keeper
        return {"sources": [
            {"source": source.key, "name": source.name, "fun": source.key in keeper.fun, "last": _iso(keeper.state.last.get(source.key)),
             "setting": told_setting(keeper.settings.get(source.key, Setting()))} for source in keeper.sources]}  # fmt: skip

    def history(self, about: Mapping[str, str]) -> _Told:
        """A day, midnight to midnight. *who* is this program, or the old one."""
        zone, who = self.keeper.clock().tzinfo, about.get("who", OWN)
        if who not in (OWN, OLD):
            raise _Wrong("who is new or old")
        day = datetime.combine(datetime.fromisoformat(about["day"]).date(), time(), zone)
        return {"hung": [_hung(one, day) for one in self.keeper.store.hung(who, day, day + timedelta(days=1))]}

    def shelf(self) -> _Told:
        return {"things": [{"key": thing.key, "title": thing.title, "cells": thing.cells} for thing in self.keeper.store.shelf()]}

    # What one can tell. After each of these the answer is the board as it is then.

    def message(self, told: _Told) -> None:
        minutes = told.get("minutes")
        if minutes is not None and (type(minutes) not in (int, float) or not 1 <= minutes <= MINUTES):
            raise _Wrong("minutes")
        made, title = _made(told)
        number = told.get("number", "")
        if not isinstance(number, str) or len(number) > TITLE:
            raise _Wrong("number")
        self.keeper.message(made, title, minutes, told.get("wait") is True, number)

    def put(self, told: _Told) -> None:
        made, title = _made(told)
        key, was = _ours(told), told["was"]
        self.keeper.put(Thing(key, title, made), None if was is None else Thing(key, _word(was, "title"), cells(was["cells"])))


def serve(api: Api, token: str, port: int, alive: Callable[[], bool], host: str = "") -> ThreadingHTTPServer:
    """*alive* is whether the board is still kept. Whoever watches the program asks that without a token, and hears nothing else."""

    class Handler(BaseHTTPRequestHandler):
        timeout = PATIENCE
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "boardkeeper", ""

        def do_GET(self) -> None:
            if self.headers.get("Content-Length", "0") != "0" or "Transfer-Encoding" in self.headers:
                self.close_connection = True  # what comes with it is not read, and is no next question
            about = urlsplit(self.path)
            if about.path == "/healthz":
                self._say(*((200, {"alive": True}) if alive() else (503, {"alive": False})))
            elif self._may() and (ask := self._known(api.asks, about.path)):
                self._answer(lambda: ask({name: told[-1] for name, told in parse_qs(about.query).items()}))

        def do_POST(self) -> None:
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or int(length) > LONGEST:
                self.close_connection = True  # what is left of it is not read
                return self._say(413, {"why_not": "That is too long."})
            told = self.rfile.read(int(length))
            if self._may() and (tell := self._known(api.tells, self.path)):
                self._answer(lambda: self._told(tell, told))

        @staticmethod
        def _told(tell: Callable[[_Told], None], text: bytes) -> _Told:
            told = json.loads(text or b"{}")
            json.dumps(told, ensure_ascii=False).encode()  # an error if there is half a sign in it, which nobody can keep
            if not isinstance(told, dict):
                raise _Wrong("one thing with names")
            tell(told)
            return api.board()

        def _may(self) -> bool:
            given = self.headers.get("Authorization", "").encode()
            if compare_digest(given, f"Bearer {token}".encode()):
                return True
            self._say(401, {"why_not": "Who are you?"})
            return False

        def _known[Does](self, all_of_them: Mapping[str, Does], path: str) -> Does | None:
            if path not in all_of_them:
                self._say(404, {"why_not": "There is no such thing."})
            return all_of_them.get(path)

        def _answer(self, does: Callable[[], _Told]) -> None:
            try:
                answer = 200, does()
            except Not as reason:
                answer = 409, {"why_not": str(reason)}
            except DoesNotFit:
                answer = 422, {"why_not": "That is too much for the board. Use fewer words."}
            except NoFlap as error:
                answer = 422, {"why_not": f"The board cannot show {error}. Leave it out."}
            except (LookupError, OverflowError, TypeError, ValueError) as error:
                answer = 400, {"why_not": "The board does not understand that.", "about": type(error).__name__}
            except Exception as error:  # noqa: BLE001 - whoever asks gets an answer
                _log.error("No answer to %s: %s", self.path.partition("?")[0], named(error))
                answer = 500, {"why_not": "The board does not work right now."}
            self._say(*answer)

        def _say(self, code: int, told: _Told) -> None:
            body = json.dumps(told, separators=(",", ":")).encode()
            self.send_response(code)
            for name, value in (("Content-Type", "application/json"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            """Nobody needs a line for each look."""

    return _Server((host, port), Handler)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Somebody hung up before the answer was there."""


def _made(told: _Told) -> tuple[Cells, str]:
    """Words, or flaps with a title."""
    text, frame = told.get("words"), told.get("frame", "")
    if text is None:
        made, title = cells(told["cells"]), " ".join(_word(told, "title").split())
        if any(type(flap) is not int for row in made for flap in row):
            raise _Wrong("cells")
    else:
        made, title = words(_word(told, "words"), frame), " ".join(text.split())
    return made, title[:TITLE]


def _word(told: Mapping[str, Any], name: str) -> str:
    word = told[name]
    if not isinstance(word, str) or not word.strip() or len(word) > 1000:
        raise _Wrong(name)
    return word


def _ours(told: _Told) -> str:
    """The key of a thing on the shelf that people here may change."""
    key = _word(told, "key")
    if key.startswith(THEIRS):
        raise Not("This one is kept by the other program. Change it there.")
    return key


def _hours(told: _Told, name: str) -> tuple[time, time] | None:
    return hours(told[name])


def _setting(told: _Told, name: str) -> Setting:
    return setting(told[name])


def _hung(one: Hung, day: datetime) -> _Told:
    return {
        "at": _iso(one.at.astimezone(day.tzinfo)), "card": one.card, "source": one.source, "title": one.title, "about": one.about, "why": one.why,
        "cells": one.cells, "turns": one.turns,
    }  # fmt: skip


def _iso(at: datetime | None) -> str | None:
    return None if at is None else at.isoformat(timespec="seconds")
