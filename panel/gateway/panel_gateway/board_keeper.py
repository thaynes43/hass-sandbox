"""The line to the program that keeps the board (``board/`` in this repository), when the gateway has its address (OP1513).

Without ``PANEL_BOARD_URL`` nothing in here runs, and the Board is the one of the AppDaemon controller. With it
this program is the only one that the Board asks and tells. The controller's own list never shows then, because two
lists of what comes would contradict each other.

It is asked while a display has Home open, and after everything that somebody does. ``overlay`` puts what it says
in Home's item of the board: for every display what kind of card hangs there and what kinds come, and with ``open`` for one that
may act all of it with the keys (``board_told``). What people do is in ``board_orders``.

A failure is told in the log by its kind, never with what was asked.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from panel_gateway.board_told import (
    Board,
    Hours,
    Kind,
    glance,
    read_board,
    read_kinds,
    status,
)
from panel_gateway.calendar_feed import HOME_ZONE
from panel_gateway.clock import Clock

log = logging.getLogger("panel_gateway")

#: In seconds: between two looks, after how long without an answer nobody knows what hangs there, and how long one answer may take.
EVERY, STALE, PATIENCE = 10.0, 35.0, 4.0
#: It may be so many seconds late with the next card before it is asked as seldom as ever.
LATE = 2.0
MAX_BYTES = 262_144
#: Under this key are the hours in which the board sleeps, beside those of the sources.
QUIET = "quiet"
_BAD = (ValueError, LookupError, TypeError)


class Not(Exception):
    """The board says why it does not do it, in words for people."""


class Away(ValueError):
    """The program does not answer, or not in a way that anybody understands. Nothing was sent to it."""

    def __init__(self) -> None:
        super().__init__("unavailable")


class Keeper:
    def __init__(
        self, url: str, secret: Callable[[], str], clock: Clock, changed: Callable[[], None], *, wall: Callable[[], datetime] | None = None,
    ) -> None:
        at = urlsplit(url)
        self._host, self._port, self._authority = at.hostname or "", at.port or 80, at.netloc
        self._secret, self._clock = secret, clock
        self.wall = wall or (lambda: datetime.now(HOME_ZONE))
        #: Called when a display would see something else.
        self._changed = changed
        #: As it was at the last answer.
        self.board: Board | None = None
        #: The last hours of each source and of the night, for a form to begin with after somebody has turned them off.
        self.hours: dict[str, Hours] = {}
        self._told = self._words(None)
        self._answered = -STALE
        self._asked = self._floor = 0
        self._open = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._silent = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def set_open(self, home: bool) -> None:
        """Nobody asks while nobody looks."""
        if home:
            self._open.set()
        else:
            self._open.clear()

    async def _run(self) -> None:
        while True:
            await self._open.wait()
            with contextlib.suppress(ValueError):
                await self.look()
            pause = EVERY
            if self.board and self.board.until and (left := (self.board.until - self.wall()).total_seconds()) > -LATE:
                pause = min(EVERY, max(1.0, left + 1))  # right after the next card has gone up
            await self._clock.sleep(pause)

    # What it says.

    async def look(self) -> Board:
        """The board as it is now, or ``unavailable``."""
        self._asked = mark = self._asked + 1
        try:
            board = read_board(await self._exchange("GET", "/v1/board"))
        except (*_BAD, Not) as error:
            self._no_answer(error)
            raise Away from None
        if mark > self._floor or self.board is None:  # not if a later one was faster, or somebody has done something meanwhile
            self._floor = mark
            self._take(board)
        return self.board or board

    async def kinds(self) -> list[Kind]:
        try:
            kinds = read_kinds(await self._exchange("GET", "/v1/sources"))
        except (*_BAD, Not):
            raise Away from None
        self.hours.update({kind.key: kind.setting["hours"] for kind in kinds if kind.setting["hours"]})
        return kinds

    async def tell(self, path: str, **told: Any) -> Board:
        """Once, and never again by itself. ``Not`` has the words of the board, ``unavailable`` was never sent, and of ``unconfirmed`` nobody
        knows."""
        answer = await self._exchange("POST", path, told)
        self._floor = self._asked  # whoever looked until now may have seen the board from before
        try:
            board = read_board(answer)
        except _BAD:
            raise ValueError("unconfirmed") from None
        self._take(board)
        return board

    def _take(self, board: Board) -> None:
        if self._silent:
            log.info("The board program answers again")
        self._silent, self._answered, self.board = False, self._clock.now(), board
        if board.quiet:
            self.hours[QUIET] = board.quiet
        self._tell_displays(board)

    def _no_answer(self, error: Exception) -> None:
        if not self._silent:
            why = error.__cause__ or error  # only a fault of the line is told whole: what cannot be read may be in the words of the others
            log.warning("The board program does not answer: %s", repr(why) if isinstance(why, OSError) else type(why).__name__)
        self._silent = True
        if not self._knows:
            self._tell_displays(None)

    @property
    def _knows(self) -> bool:
        return self._clock.now() - self._answered < STALE

    def _tell_displays(self, board: Board | None) -> None:
        told = self._words(board)
        if told != self._told:
            self._told = told
            self._changed()

    def _words(self, board: Board | None) -> tuple[str | None, dict[str, Any], dict[str, Any]]:
        """The flaps, and what is said of them to every display and to one that may act."""
        now = self.wall()
        return board.frame if board else None, glance(board, now), status(board, now)

    def overlay(self, model: dict[str, Any], item: str | None, flaps: str | None) -> None:
        """What Home's item of the board says to every display. ``flaps`` are those that somebody has read from the board itself."""
        row = model.get(item) if item is not None else None
        if row is None:
            return
        frame, said, _ = self._told if self._knows else self._words(None)
        # What AppDaemon says of its controller is not of this board.
        row["state"], row["boardStatus"] = "ok", said
        row.pop("boardFrame", None)
        if flaps or frame:
            row["boardFrame"] = flaps or frame

    def open(self, model: dict[str, Any], item: str | None) -> None:
        """The titles and the keys, for a display that may act."""
        if item is not None and item in model and self._knows:
            model[item]["boardStatus"] = self._told[2]

    # The line itself.

    async def _exchange(self, way: str, path: str, told: Mapping[str, Any] | None = None) -> dict[str, Any]:
        body = b"" if told is None else json.dumps(told, separators=(",", ":")).encode()
        more = "" if told is None else f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        head = (
            f"{way} {path} HTTP/1.1\r\nHost: {self._authority}\r\nAuthorization: Bearer {self._secret()}\r\n"
            f"Accept: application/json\r\n{more}Connection: close\r\n\r\n"
        )
        sent = False
        try:
            async with asyncio.timeout(PATIENCE):
                reader, writer = await asyncio.open_connection(self._host, self._port, limit=16_384)
                try:
                    sent = told is not None
                    writer.write(head.encode("ascii") + body)
                    await writer.drain()
                    code, answer = await _reply(reader)
                finally:
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()
        except (OSError, ValueError, RecursionError, asyncio.IncompleteReadError) as error:  # a timeout is an OSError too
            raise (ValueError("unconfirmed") if sent else Away()) from error
        if code == 200:
            return answer
        why = answer.get("why_not")
        if code == 401:  # it does nothing for whoever has another token
            raise Not("The board does not know this panel.") from OSError("HTTP 401")
        if code in (409, 422) and isinstance(why, str) and 0 < len(why) <= 200 and why.isprintable():
            raise Not(why)
        if 400 <= code < 500:
            raise ValueError("rejected")
        raise ValueError("unconfirmed" if sent else "unavailable") from OSError(f"HTTP {code}")  # nobody knows how far it came


async def _reply(reader: asyncio.StreamReader) -> tuple[int, dict[str, Any]]:
    status_line = re.match(r"HTTP/1\.[01] ([1-5][0-9]{2}) ", (await reader.readline()).decode("latin-1"))
    length = -1
    for _ in range(64):
        line = (await reader.readline()).decode("latin-1")
        if line in ("\r\n", "\n", ""):
            break
        name, _, value = line.partition(":")
        if name.lower() == "content-length" and re.fullmatch(r"[0-9]{1,7}", value.strip()):
            length = int(value)
    if status_line is None or not 0 <= length <= MAX_BYTES:
        raise ValueError("answer")
    told = json.loads(await reader.readexactly(length))
    if not isinstance(told, dict):
        raise ValueError("answer")  # noqa: TRY004 - one of the ways in which there is no answer
    return int(status_line[1]), told
