"""The real program that keeps the Board, with a made-up day, for browser_server; imported only by PANEL_TEST_BOARDKEEPER=1.

The gateway answers the Board's requests itself here: display, gateway and program are the real ones. Its house and its people
are made up, no real board hears of it, and its clock goes only when a check moves it.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from tests.boardkeeper_lab import TOKEN, Boardkeeper  # of panel/gateway

BLANK = [[0] * 22 for _ in range(6)]


def _saved(key: str, name: str, category: str, text: str, **more: object) -> dict:
    """A saved item as AppDaemon publishes it. Here "a" is code 1 and "r" a red flap."""
    grid = [list(row) for row in BLANK]
    for place, sign in enumerate(text):
        grid[2][4 + place] = 63 if sign == "r" else 0 if sign == " " else ord(sign) - 96
    return {"frame_id": key, "characters": grid, "creator": "Ada", "created_at": 1767600000, "rating": 4, "name": name,
            "category": category, "template": None, "refresh_interval_minutes": None, **more}


class BoardFixture:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.lab = Boardkeeper(folder)
        self.env = {"PANEL_BOARD_URL": self.lab.url, "PANEL_BOARD_TOKEN": TOKEN, "PANEL_CARD_ACTIONS": "1"}

    @property
    def published(self) -> dict:
        """What AppDaemon goes on with: the library and the AI. Its own queue is there too, and no display may show it."""
        desk = {"requests": [], "ideas": [{"text": "A happy duck", "by_itself": False}], "left": 9}
        return {
            "library": json.dumps([_saved("made-up-1", "Good luck", "message", "good luck"), _saved("made-up-2", "Red line", "art", "rrrrrr")]),
            "creators": ["Ada", "Guest"], "ai_studio": json.dumps({"picture": desk, "message": {**desk, "ideas": []}}),
            "queue_sequence": [{"seq": 1, "source": "user", "zone": "pending", "est_display_in_s": 900}],
            "automations": [{"id": "weather_schedule", "name": "NeverShowOldAutomation", "enabled": True, "config": {}, "next_fire_time": 1735736400}],
        }

    def command(self, args: list[str]) -> dict:
        """``go 10`` minutes, ``go 15:31``, ``away``, ``back``, or only what is there."""
        if args[0] == "go":
            hour, _, minute = args[1].partition(":")
            self.lab.go(self.lab.now.replace(hour=int(hour), minute=int(minute), second=0) if minute else float(hour))
        elif args[0] == "away":
            self.lab.close()
        elif args[0] == "back":
            now, port = self.lab.now, self.lab.port
            self.lab = Boardkeeper(self.folder, (now.year, now.month, now.day, now.hour, now.minute), port)
        else:
            assert args == ["stats"]
        lab = self.lab
        return {"board": {"shown": lab.shown, "line": lab.line, "interrupted": lab.interrupted, "at": lab.now.isoformat(), **{
            name: lab.api.board()[name] for name in ("no_school", "quiet", "awake")}}}

    def wall(self) -> datetime:
        return self.lab.now
