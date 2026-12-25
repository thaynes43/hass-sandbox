"""What this part remembers: the ideas that people saved, what was made lately, and what today has cost.

All of it is saved at each change, and before a request goes out. What cannot be saved is not asked, because there would be no limit
after the next start.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from threading import RLock
from typing import Any

from boardkeeper.ai import Model

#: Dollars: the most that one request may cost, whatever happens.
REQUEST = 0.05
#: Who asks: somebody, or nobody. Each has dollars of its own for a day, so what comes by itself never takes any from a child.
PEOPLE, ITSELF = "people", "itself"
DAY: Mapping[str, float] = {PEOPLE: 1.00, ITSELF: 0.50}
#: An idea is one line of so many signs, and so many can be saved of each kind.
LONGEST, IDEAS = 120, 24
#: So much of what was made for a wish is kept, and for so many wishes.
_LATELY, _WISHES = 25, 60


@dataclass(frozen=True)
class Idea:
    #: What it is for: "message" or "picture".
    kind: str
    text: str
    #: Whether it also has its turn when nobody asks for it.
    by_itself: bool = False


@dataclass(frozen=True)
class Known:
    ideas: tuple[Idea, ...] = ()
    #: The titles of what was made for each wish, the latest last.
    lately: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: What this day has cost for each of the two, and how many requests they had of each kind.
    day: date | None = None
    dollars: Mapping[str, float] = field(default_factory=dict)
    requests: Mapping[str, int] = field(default_factory=dict)


class NoMore(Exception):
    """Enough for today."""


class Unsaved(Exception):
    """It cannot be written down now, so it was not done."""


class Bill:
    """What a request has cost so far. A question counts with the most that it can cost before it goes out, and less only if it is known."""

    def __init__(self) -> None:
        self.spent, self.asked = 0.0, 0

    def room(self, model: Model, question: int, aside: float = 0.0) -> int:
        """How many tokens an answer may have so that its worst case still fits. *question* are tokens too, *aside* are dollars for
        what comes after it."""
        return max(0, int(round((REQUEST - self.spent - aside - question * model.into) / model.out, 3)))

    def asks(self, model: Model, question: int, tokens: int) -> float:
        """A question goes out. The most that it can cost."""
        most = question * model.into + tokens * model.out
        self.spent, self.asked = self.spent + most, self.asked + 1
        return most

    def refused(self, most: float) -> None:
        """It was not taken, so it cost nothing."""
        self.spent, self.asked = self.spent - most, self.asked - 1

    def answered(self, most: float, dollars: float | None) -> None:
        """An answer for nothing is one of which nobody knows the price."""
        self.spent += dollars - most if dollars else 0.0


def clean(text: str) -> str:
    """An idea as one line, or nothing if it is none."""
    text = " ".join(text.split())
    return text if len(text) <= LONGEST and text.isprintable() else ""


def same(text: str) -> str:
    """"Random Die Hard quote" and "random die hard  quote" are one wish."""
    return " ".join(text.lower().split())


def told(known: Known) -> dict[str, Any]:
    """As it is kept."""
    return {
        "ideas": [[idea.kind, idea.text, idea.by_itself] for idea in known.ideas], "lately": [[wish, *titles] for wish, titles in known.lately.items()],
        "day": known.day and known.day.isoformat(), "dollars": dict(known.dollars), "requests": dict(known.requests),
    }  # fmt: skip


def known(told: Mapping[str, Any]) -> Known:
    return Known(
        tuple(Idea(kind, text, by_itself) for kind, text, by_itself in told["ideas"]), {wish: tuple(titles) for wish, *titles in told["lately"]},
        date.fromisoformat(told["day"]) if told["day"] else None, told["dollars"], told["requests"])  # fmt: skip


class Memory:
    def __init__(self, save: Callable[[Known], None], now: Callable[[], datetime], known: Known | None = None, dollars: Mapping[str, float] = DAY,
                 load: Callable[[], Known | None] = lambda: None) -> None:  # fmt: skip
        #: *now* is the time of the house: a new day begins at its midnight. *dollars* are the most for a day, for each who asks.
        #: *load* is what is saved now. For a moment a new program and the one before it can both be there, and each counts what the other had.
        self.save, self.now, self.known, self.dollars, self.load = save, now, known or Known(), dollars, load
        self._lock = RLock()

    # Ideas, the newest first.

    def ideas(self, kind: str) -> list[Idea]:
        return [idea for idea in self.known.ideas if idea.kind == kind]

    def keep(self, kind: str, text: str, by_itself: bool | None = None) -> bool:
        """Saves an idea, or changes whether it comes by itself. No if there is no room."""
        with self._change():
            ideas, text = list(self.known.ideas), clean(text)
            place = next((n for n, idea in enumerate(ideas) if (idea.kind, same(idea.text)) == (kind, same(text))), None)
            if not text or (place is None and len(self.ideas(kind)) >= IDEAS):
                return False
            if place is None:
                ideas.insert(0, Idea(kind, text, bool(by_itself)))
            elif by_itself is not None:
                ideas[place] = replace(ideas[place], by_itself=by_itself)
            self._keep(replace(self.known, ideas=tuple(ideas)))
            return True

    def forget(self, kind: str, text: str) -> None:
        with self._change():
            self._keep(replace(self.known, ideas=tuple(idea for idea in self.known.ideas if (idea.kind, same(idea.text)) != (kind, same(text)))))

    # What was made.

    def lately(self, wish: str) -> tuple[str, ...]:
        return self.known.lately.get(same(wish), ())

    def made(self, wish: str, title: str) -> None:
        with self._change():
            others = {key: titles for key, titles in self.known.lately.items() if key != same(wish)}
            wishes = [*others.items(), (same(wish), (*self.lately(wish), title)[-_LATELY:])]  # what nobody asks for goes first
            self._keep(replace(self.known, lately=dict(wishes[-_WISHES:])))

    # What it costs.

    def left(self, who: str, what: str, most: int) -> int:
        """How many requests for this kind of thing *who* has left today, of so many."""
        today = self._today()
        return max(0, most - today.requests.get(f"{what} {who}", 0)) if today.dollars.get(who, 0.0) + REQUEST <= self.dollars[who] + 1e-9 else 0

    @contextmanager
    def request(self, who: str, what: str, most: int) -> Iterator[Bill]:
        """A request. It counts with the most that it may cost before it goes out, and what is left over comes back. So neither two at
        once nor a stop in the middle of one gets past the limit."""
        with self._change():
            today, name = self._today(), f"{what} {who}"
            spent, count = today.dollars.get(who, 0.0), today.requests.get(name, 0)
            if not self.left(who, what, most):
                raise NoMore(f"{count} of {most} requests, ${spent:.2f} of ${self.dollars[who]:.2f}")
            self._keep(replace(today, dollars={**today.dollars, who: spent + REQUEST}, requests={**today.requests, name: count + 1}))
        bill = Bill()
        try:
            yield bill
        finally:
            with suppress(Exception), self._change():  # if it cannot be saved, it stays with the most
                if self.known.day == today.day:  # a new day begins with nothing
                    spent, count = max(0.0, self.known.dollars[who] - REQUEST + bill.spent), self.known.requests[name] - (not bill.asked)
                    self._keep(replace(self.known, dollars={**self.known.dollars, who: round(spent, 6)}, requests={**self.known.requests, name: count}))

    def _today(self) -> Known:
        """A clock that is put back over midnight does not begin the day before once more."""
        day, known = self.now().date(), self.known
        same_day = known.day is not None and timedelta(0) <= known.day - day <= timedelta(days=1)
        return known if same_day else replace(known, day=day, dollars={}, requests={})

    @contextmanager
    def _change(self) -> Iterator[None]:
        """One after the other, and from what is saved now."""
        with self._lock:
            try:
                self.known = self.load() or self.known
            except Exception as error:
                raise Unsaved from error
            yield

    def _keep(self, known: Known) -> None:
        try:
            self.save(known)
        except Exception as error:
            raise Unsaved from error
        self.known = known
