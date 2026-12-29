"""The program as it runs: it keeps the board, reads the house, and answers the panel. Each of these goes on if another one fails.

It writes down what it wants to hang there. It has no way to tell a real board.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import partial
from logging import getLogger
from threading import Event, Thread
from time import monotonic
from typing import Any

from boardkeeper import old_board
from boardkeeper.ai import AI
from boardkeeper.ai.desk import Desk
from boardkeeper.ai.memory import Known, Memory, known, told
from boardkeeper.ai.stock import BEFORE, Stock
from boardkeeper.ai.studio import Studio
from boardkeeper.api import Api, serve
from boardkeeper.errors import named
from boardkeeper.home_assistant import HomeAssistant
from boardkeeper.house import House
from boardkeeper.keeper import Keeper
from boardkeeper.plan import Plan
from boardkeeper.store import Store

#: In seconds: between two steps, two looks at the house, and two at what the other program shows and has saved.
STEP, HOUSE, OLD, LIBRARY = 5.0, 300.0, 30.0, 3600.0
#: How often it looks whether something from the AI has its turn soon.
MAKE = 20.0
#: So long the first step waits for the first look at the house.
FIRST = 30.0
#: After a power cut everything starts at once, and the house needs some minutes. For so long after the start, what gave no answer is asked
#: again soon.
EARLY, SOON = 900.0, 10.0
#: Later it is asked again after so long. Who gives an answer again is then heard within five minutes, also if each question before waited in
#: vain. A new start of the program would bring nothing: each question is a new connection anyway.
AGAIN = 120.0
#: If no step was taken for so long, something is wrong and the program should be started again.
STUCK = 120.0
#: If somebody who reads has waited for so long, the board says so and goes on with what it knows.
SLOW, SILENT = 120.0, "no answer for a while"

#: Under this name the store has the ideas, and what today has cost.
_MEMORY = "ai memory"

_log = getLogger(__name__)


class Service:
    def __init__(self, plan: Plan, path: str, home_token: str, clock: Callable[[], datetime] | None = None, reader: HomeAssistant | None = None,
                 ai: AI | None = None) -> None:  # fmt: skip
        #: *ai* is None if there is no key for it. Then nothing is asked, and all else goes on.
        self.plan, self.store = plan, Store(path)
        self.clock = clock or (lambda: datetime.now(plan.zone))
        self.reader = reader or plan.reader(home_token)
        self.house = House(unread=self.reader.reads())
        self.studio = Studio(ai, Memory(
            lambda known: self.store.surely(_MEMORY, told(known)), self.clock, _known(self.store.fact(_MEMORY)), load=lambda: _known(self.store.on_disk(_MEMORY))))
        self.desk, sources = Desk(self.studio), plan.sources(self.house, self.store, self.studio)
        self.stocks = [source for source in sources if isinstance(source, Stock)]
        self.keeper = Keeper(self.store, self.house, sources, plan.settings, plan.quiet, self.clock, plan.fun)
        #: When somebody has seen the old board last. Before a start nobody has.
        self._saw_old = self.keeper.state.at
        self.stop, self._looked = Event(), Event()
        self._started = self._stepped = monotonic()
        self._began: dict[str, float] = {}

    # What goes on, each for itself.

    def step(self) -> None:
        for who, began in list(self._began.items()):
            if monotonic() - began > SLOW:
                self.keeper.fault(who, SILENT)
        self.keeper.tick()
        self._stepped = monotonic()

    def read_house(self) -> set[str]:
        """What gives no answer keeps what was known. Too old weather is thrown away by the house itself. It says what gave none."""
        missing = dict(what.split(": ", 1) for what in self.reader.read(self.house, self.clock()))
        for name in {*missing, *(who.removeprefix("read ") for who in self.keeper.broken() if who.startswith("read "))}:
            self.keeper.fault(f"read {name}", missing.get(name, ""))
        return {*missing}

    def _look(self) -> bool:
        """No if the weather, the school or a calendar gave no answer, or was not read since the start. A single value that is gone for good is
        no reason to ask for all of it more often. If the whole house is away, the others are missing too."""
        try:
            missing = self.read_house()
        finally:
            self._looked.set()
        return not (self.house.unread or missing & self.reader.reads())

    def read_old(self) -> None:
        told, now = self.reader.about(self.plan.old), self.clock()
        self.store.missed(old_board.OLD, self._saw_old, now)
        old_board.look(told, self.store, now)
        self._saw_old = now

    def read_library(self) -> None:
        old_board.library(self.reader.about(self.plan.old_library), self.store, self.clock())

    def make(self, stock: Stock) -> None:
        """Something from the AI just before its turn. This takes up to a minute, and nobody waits for it."""
        state, now = self.keeper.state, self.clock()
        if stock.wants(state, now, lambda one: self.keeper.soon(one, BEFORE)):
            try:
                stock.make(now, state.seen)
            finally:
                self.keeper.fault(stock.key, {"down": "the AI gave no answer", "unsaved": "nobody could write down what it costs"}.get(stock.reason, ""))

    def alive(self) -> bool:
        return monotonic() - self._stepped < STUCK

    def run(self, token: str, port: int) -> None:
        """Until somebody sets `stop`."""
        tasks: list[tuple[str, Callable[[], bool | None], float]] = [("house", self._look, HOUSE)]
        tasks += [("old", self.read_old, OLD)] if self.plan.old else []
        tasks += [("library", self.read_library, LIBRARY)] if self.plan.old_library else []
        tasks += [(f"make {stock.key}", partial(self.make, stock), MAKE) for stock in self.stocks if self.studio.ai]
        server = serve(Api(self.keeper, self.desk), token, port, self.alive)
        workers = [Thread(target=self._again, args=task, daemon=True) for task in tasks] + [Thread(target=server.serve_forever, daemon=True)]
        for worker in workers:
            worker.start()
        _log.info("The board is kept. Nothing is written to a real one.")
        try:
            # First the house, because until then nobody knows whether what hung there before the start is still true.
            until = monotonic() + FIRST
            while not (self._looked.is_set() or self.stop.is_set()) and monotonic() < until:
                self._looked.wait(0.1)
            self._again("step", self.step, STEP)
        finally:
            self._try("save", self.keeper.save)
            server.shutdown()
            server.server_close()
            self.store.close()

    def _again(self, who: str, does: Callable[[], bool | None], seconds: float) -> None:
        while not self.stop.is_set():
            well = self._try(who, does)
            self.stop.wait(seconds if well else min(seconds, SOON if monotonic() - self._started < EARLY else AGAIN))

    def _try(self, who: str, does: Callable[[], bool | None]) -> bool:
        """No if it failed, or says so itself."""
        self._began[who], well = monotonic(), False
        try:
            well = does() is not False
            fault = ""
        except Exception as error:  # noqa: BLE001 - the others go on, and this one tries it again
            fault = named(error)
        del self._began[who]
        self.keeper.fault(who, fault)
        return well


def _known(kept: Any) -> Known | None:
    try:
        return known(kept) if kept else None
    except (LookupError, TypeError, ValueError) as error:  # an older program may have kept it in another way
        _log.warning("The AI has forgotten its ideas: %s", named(error))
        return None
