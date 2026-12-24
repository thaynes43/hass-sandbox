"""The limits in money: what one request may cost, and what all AI apps together spend in a day.

Pure Python, no AppDaemon.
"""

from __future__ import annotations

import json
import math
import os
import threading
from datetime import date
from typing import Any, Callable, Optional

from providers.ai_providers.prices import cost_of, price


class Bill:
    """What one request has cost so far, and what is left of the most it may cost."""

    def __init__(self, most: float) -> None:
        self.most = most
        self.spent = 0.0
        self.refused = False  # the AI took the chosen model or the way it is asked for a mistake

    def room(self, model: str, question_tokens: int, aside: float = 0.0) -> int:
        """How many tokens an answer may have, so that its worst case still fits. *aside* is kept for later."""
        into, out = price(model)
        # Rounded first: what was set aside for 1,000 tokens must not come back as 999.9999.
        return max(0, math.floor(round((self.most - self.spent - aside - question_tokens * into) / out, 3)))

    def add(self, answer: Optional[dict[str, Any]], model: str, question_tokens: int, output_tokens: int) -> None:
        """Count a call. One that reports no tokens, or never answered, counts as its worst case."""
        cost = cost_of(answer) if answer else None
        if cost is None:
            into, out = price(model)
            cost = question_tokens * into + output_tokens * out
        self.spent += cost


_lock = threading.Lock()  # both apps write the same file


class AiSpending:
    """Dollars spent today by all apps that name the same file.

    A request reserves the most it can cost before it starts, and gives back what it did not use.
    So neither two requests at once nor a restart in the middle of one can pass the limit. The
    file is read again each time, because the other app writes it too.
    """

    def __init__(self, path: Optional[str], log_fn: Callable[[str, str], None], today: Callable[[], date] = date.today) -> None:
        self._path = path
        self._log = log_fn
        self._today = today
        self._without_file: dict[str, Any] = {}
        if not path:
            log_fn("No ai_spending_path: this app counts only its own dollars, and forgets them at a restart", "WARNING")

    def today(self) -> float:
        """Dollars spent or reserved today. Infinite when nobody can tell."""
        try:
            return self._read()
        except OSError:
            return math.inf

    def _read(self) -> float:
        if not self._path:
            data: Any = self._without_file
        else:
            try:
                with open(self._path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except FileNotFoundError:
                return 0.0
            except ValueError:
                return math.inf
        if data == {}:
            return 0.0
        dollars = data.get("dollars") if isinstance(data, dict) else None
        if type(dollars) not in (int, float) or not dollars >= 0 or not isinstance(data.get("date"), str):
            return math.inf
        return float(dollars) if data["date"] == self._today().isoformat() else 0.0

    def hold(self, dollars: float, most: float) -> str:
        """Reserve *dollars* and return the day, or "" when that would pass *most* for today.

        OSError when it cannot be saved, because then there would be no limit.
        """
        with _lock:
            spent = self._read()
            if spent == math.inf:
                # Nobody knows what was spent, so today is over. The file holds nothing else worth keeping.
                self._log(f"{self._path} is damaged. AI stops for today and starts again tomorrow", "ERROR")
                self._write(most)
                return ""
            if spent + dollars > most + 1e-9:
                return ""
            self._write(spent + dollars)
            return self._today().isoformat()

    def settle(self, day: str, held: float, spent: float) -> None:
        """Replace what was reserved on *day* by what it came to."""
        with _lock:
            today = self.today()
            if today == math.inf or day != self._today().isoformat():  # a new day starts from nothing
                return
            try:
                self._write(max(0.0, today - held + spent))
            except OSError as exc:
                self._log(f"Cannot save {self._path}, so today counts ${held:.2f} instead of ${spent:.4f}: {exc!r}", "ERROR")

    def _write(self, dollars: float) -> None:
        data = {"date": self._today().isoformat(), "dollars": round(dollars, 6)}
        if not self._path:
            self._without_file.clear()
            self._without_file.update(data)
            return
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        temporary = f"{self._path}.tmp"
        with open(temporary, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(temporary, self._path)
