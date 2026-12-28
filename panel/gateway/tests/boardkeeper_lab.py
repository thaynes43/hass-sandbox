"""The real program that keeps the board (``board/``) with a made-up house, for tests of the gateway and the display.

Nothing here reaches a real board or a real house. Its clock goes only when a test moves it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from importlib import import_module
from pathlib import Path
from threading import Thread
from typing import Any

BOARD = Path(__file__).resolve().parents[3] / "board"
TOKEN = "a-made-up-token-for-tests"


def _parts() -> Any:
    """Its modules, without its own tests on the path for longer than needed: both programs have a package of that name."""
    sys.path.append(str(BOARD))
    try:
        return [import_module(name) for name in ("boardkeeper.api", "boardkeeper.keeper", "boardkeeper.store", "preview.demo")]
    finally:
        sys.path.remove(str(BOARD))


class Boardkeeper:
    def __init__(self, folder: Path, at: tuple[int, ...] = (2026, 1, 5, 7, 31), port: int = 0, sources: Callable[[Any], Any] = lambda all_of_them: all_of_them) -> None:
        api, keeper, store, demo = _parts()
        self._weather = demo.weather
        self.now = datetime(*at, tzinfo=demo.ZONE)  # type: ignore[arg-type, misc]
        self.house = demo.house(self.now.date())
        begin, self.now = self.now, self.now - timedelta(minutes=2)
        self.house.weather = self._weather(self.now)
        self.keeper = keeper.Keeper(
            store.Store(str(folder / "board.db")), self.house, sources(demo.sources(self.house)), settings=demo.SETTINGS, quiet=demo.SLEEP,
            clock=lambda: self.now, fun=demo.FUN,
        )
        self.api = api.Api(self.keeper, None)
        self.server = api.serve(self.api, TOKEN, port, lambda: True, "127.0.0.1")
        Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.go(begin)

    @property
    def port(self) -> int:
        return int(self.server.server_port)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def go(self, to: datetime | float) -> None:
        """To a time, or so many minutes on."""
        end = to if isinstance(to, datetime) else self.now + timedelta(minutes=to)
        while self.now < end:
            self.now += timedelta(seconds=15)
            self.house.weather = self._weather(self.now)
            self.keeper.tick()

    def go_until(self, title: str) -> None:
        for _ in range(24 * 60):
            if self.shown == title:
                return
            self.go(1)
        raise AssertionError(f"{title} never came")

    @property
    def shown(self) -> str:
        shown = self.keeper.state.shown
        return shown.card.title if shown else ""

    @property
    def line(self) -> list[str]:
        return [held.card.title for held in self.keeper.state.line]

    @property
    def interrupted(self) -> list[str]:
        return [held.card.title for held in self.keeper.state.interrupted]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
