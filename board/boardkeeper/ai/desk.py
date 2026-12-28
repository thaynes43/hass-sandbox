"""Where people ask for something new. Nobody waits for the AI: one gets a number, and with it one looks whether it is there."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count
from logging import getLogger
from threading import Lock, Thread

from boardkeeper.ai import Piece
from boardkeeper.ai.memory import clean, same
from boardkeeper.ai.studio import REASONS, Kind, Nothing, Stopped, Studio
from boardkeeper.errors import named

#: So many are made at once, and so many old answers are kept.
AT_ONCE, OLD = 2, 20

_log = getLogger(__name__)


@dataclass(frozen=True)
class Reply:
    working: bool = False
    piece: Piece | None = None
    #: Why there is nothing, in words for people.
    why_not: str = ""


@dataclass
class _Order:
    kind: Kind
    wish: str
    reply: Reply = field(default_factory=lambda: Reply(working=True))
    stopped: bool = False
    #: Also a stopped one is made to its end, because it is paid for.
    at_work: bool = True


def _thread(work: Callable[[], None]) -> None:
    Thread(target=work, daemon=True).start()


class Desk:
    def __init__(self, studio: Studio, run: Callable[[Callable[[], None]], None] = _thread) -> None:
        #: *run* does something while the desk goes on.
        self.studio, self.run = studio, run
        self._orders: dict[str, _Order] = {}
        self._numbers = count(1)
        self._lock = Lock()

    def ask(self, kind: Kind, wish: str) -> str:
        """The number of what will be made. A second tap on the same wish is the same number."""
        with self._lock:
            working = {number: order for number, order in self._orders.items() if order.at_work}
            for number, order in working.items():
                if order.kind.name == kind.name and same(order.wish) == same(wish) and not order.stopped:
                    return number
            number, order = str(next(self._numbers)), _Order(kind, clean(wish))
            reason = "empty" if not order.wish else "busy" if len(working) >= AT_ONCE else ""
            if reason:
                order.reply, order.at_work = Reply(why_not=REASONS[reason]), False
            self._orders[number] = order
            over = [number for number, order in self._orders.items() if not order.at_work]
            for old in over[:-OLD]:
                del self._orders[old]
        if order.at_work:
            try:
                self.run(lambda: self._work(order))
            except Exception as error:  # noqa: BLE001 - it does not begin, so nobody must wait for it
                self._over(order, error)
        return number

    def look(self, number: str) -> Reply:
        """What has become of it. A number that nobody knows is of before the last start."""
        order = self._orders.get(number)
        return Reply(why_not=REASONS["down"]) if order is None else order.reply

    def stop(self, number: str) -> None:
        """Nobody waits for it any more. What is paid for is kept for the next one with the same wish."""
        with self._lock:
            if (order := self._orders.get(number)) and order.reply.working:
                order.stopped, order.reply = True, Reply(why_not=REASONS["stopped"])

    def _work(self, order: _Order) -> None:
        try:
            self._over(order, self.studio.make(order.kind, order.wish, stopped=lambda: order.stopped))
        except Exception as error:  # noqa: BLE001 - whoever waits for it hears of it
            self._over(order, error)

    def _over(self, order: _Order, end: Piece | Exception) -> None:
        with self._lock:
            order.at_work = False
            if not order.stopped:
                order.reply = Reply(piece=end) if isinstance(end, Piece) else Reply(why_not=REASONS[end.reason if isinstance(end, Nothing) else "down"])
        if isinstance(end, Piece) and order.stopped:
            self.studio.give_back(order.kind, order.wish, end)
        if isinstance(end, Exception) and not isinstance(end, Nothing | Stopped):
            _log.error("The AI: %s", named(end))
