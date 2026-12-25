"""From a wish to something that can hang on the board.

The cheapest first: a drawing of our own that is just what somebody asked for, then what is left of an earlier answer, and only then
a request that costs something. Each answer brings several pieces, so "another one" is mostly there at once.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from logging import getLogger
from threading import Lock
from time import monotonic
from typing import Any
from weakref import WeakValueDictionary

from boardkeeper.ai import AI, LOOKS, SPARE, WRITES, Model, NoAnswer, Piece, Question, Refused, pictures, words
from boardkeeper.ai.memory import ITSELF, PEOPLE, Bill, Memory, NoMore, Unsaved, same

_log = getLogger(__name__)

#: The whole of a request in seconds. A round needs at least so much of it, and so much stays for what comes after the answer.
SECONDS, _ROUND, _AFTER = 70.0, 20.0, 8.0
#: What one look at the pictures takes: the image with the question, and the answer. In tokens.
_LOOK_AT, _LOOK = 3000, 1000
#: Whoever asks for this wants no picture of a surprise. The AI may choose.
_ANYTHING = {"a surprise", "ai surprise", "surprise", "surprise me"}
#: For so many wishes what is left of an answer is kept, until midnight.
_SPARES = 40
#: After a drawing of our own the same wish means "another one" for so many seconds.
_ANOTHER = 1800.0


@dataclass(frozen=True)
class Kind:
    name: str
    task: str
    form: Mapping[str, Any]
    read: Callable[[Mapping[str, Any], Sequence[str]], tuple[list[Piece], list[str]]]
    #: The wish if somebody wants anything.
    anything: str
    #: Requests in a day, for people and for what comes by itself. What comes by itself cannot use up what a child may ask for.
    people: int
    itself: int
    #: Tokens of an answer: the most, and fewer than what is not worth asking for.
    most: int
    least: int
    #: Something that needs no AI.
    our_own: Callable[[str], Piece | None] = lambda wish: None
    #: Whether somebody looks at the pieces and says which one is the best.
    looks: bool = False


MESSAGE = Kind(
    "message", words.TASK, words.FORM, words.read,
    "your choice: a true and surprising fact, a joke, a real quote or something that fits the season", 60, 20, 2000, 800)  # fmt: skip
PICTURE = Kind(
    "picture", pictures.TASK, pictures.FORM, pictures.read, "your choice: one cheerful thing that fits the season", 30, 20, 5000, 2500,
    pictures.our_own, looks=True)  # fmt: skip

#: Why there is nothing, in words for people.
REASONS = {
    "limit": "The AI has made enough for today and is back tomorrow. Our pictures, a surprise and your own words still work.",
    "message": "The AI has written enough for today and writes again tomorrow. It still draws pictures.",
    "picture": "The AI has drawn enough for today and draws again tomorrow. It still writes messages.",
    "unsaved": "The board cannot save anything right now, so it did not ask the AI. Our pictures, a surprise and your own words still work.",
    "unsuitable": "That is nothing for the family board. Try another idea.",
    "unfit": "Nothing came that fits on the board. Try again.",
    "down": "The AI did not answer. Try again.",
    "off": "The AI is not set up.",
    "busy": "Two others are being made. Try again soon.",
    "empty": "Say in a few words what it should be about.",
    "stopped": "Stopped.",
}


class Nothing(Exception):
    """There is no piece. *reason* is one of `REASONS`."""

    def __init__(self, reason: str, about: str = "") -> None:
        super().__init__(f"{reason}: {about}" if about else reason)
        self.reason = reason


class Stopped(Exception):
    """Nobody waits for it any more."""


class Studio:
    def __init__(self, ai: AI | None, memory: Memory, clock: Callable[[], float] = monotonic) -> None:
        #: *ai* is None if there is no key. *clock* counts seconds.
        self.ai, self.memory, self.clock = ai, memory, clock
        self._spares: dict[tuple[str, str], tuple[date, list[Piece]]] = {}
        self._drawn: dict[str, float] = {}
        self._at_work: WeakValueDictionary[tuple[str, str], _Turn] = WeakValueDictionary()
        self._lock = Lock()

    def left(self, kind: Kind, by_itself: bool = False) -> int:
        return self.memory.left(*_who(kind, by_itself)) if self.ai else 0

    def make(self, kind: Kind, wish: str, readings: str = "", by_itself: bool = False, stopped: Callable[[], bool] = lambda: False) -> Piece:
        """A new piece. This takes seconds, up to `SECONDS`. *readings* are values from the home that it must use."""
        ends = self.clock() + SECONDS
        key = kind.name, same(wish)
        with self._lock:
            turn = self._at_work.setdefault(key, _Turn())
        with turn.lock:  # who stops and asks again waits for the first answer, which is paid for already
            piece = None if readings else self._at_hand(kind, wish, by_itself)
            if piece is None:
                pieces = self._paid(kind, wish, readings, by_itself, stopped, ends)
                piece = pieces.pop(0)
                if not readings:  # values change, so what is left of such an answer is old at once
                    self._put_by(key, pieces)
            if stopped():
                if not readings:
                    self.give_back(kind, wish, piece)
                raise Stopped
            with suppress(Exception):  # it only helps not to have the same again
                self.memory.made(wish, piece.title)
            return piece

    def give_back(self, kind: Kind, wish: str, piece: Piece) -> None:
        """Nobody took it. It is paid for, so it is the next one for the same wish."""
        with self._lock:
            day, spares = self._spares.get(key := (kind.name, same(wish)), (None, []))
        self._put_by(key, [piece, *(spares if day == self.memory.now().date() else [])])

    def _put_by(self, key: tuple[str, str], pieces: list[Piece]) -> None:
        with self._lock:
            self._spares.pop(key, None)
            self._spares[key] = self.memory.now().date(), pieces
            while len(self._spares) > _SPARES:
                del self._spares[next(iter(self._spares))]

    def _at_hand(self, kind: Kind, wish: str, by_itself: bool) -> Piece | None:
        own, now = kind.our_own(wish), self.clock()
        with self._lock:
            if own is not None:
                # A person who asks again soon wants another one. What comes by itself never repeats itself.
                again = own.title in self.memory.lately(wish) if by_itself else now - self._drawn.get(same(wish), -_ANOTHER) < _ANOTHER
                if not again:
                    self._drawn[same(wish)] = now
                    return own
            day, spares = self._spares.get((kind.name, same(wish)), (None, []))
            return spares.pop(0) if spares and day == self.memory.now().date() else None

    def _paid(self, kind: Kind, wish: str, readings: str, by_itself: bool, stopped: Callable[[], bool], ends: float) -> list[Piece]:
        if self.ai is None:
            raise Nothing("off")
        if not self.left(kind, by_itself):
            raise self._enough(kind, by_itself)
        if any(self._unfit(self.ai, [wish], ends)):
            raise Nothing("unsuitable", "the wish")
        try:
            with self.memory.request(*_who(kind, by_itself)) as bill:
                pieces = self._rounds(self.ai, kind, wish, readings, stopped, ends, bill)
                return self._best_first(self.ai, wish, pieces, ends, bill) if kind.looks and len(pieces) > 1 else pieces
        except NoMore as error:
            raise self._enough(kind, by_itself) from error
        except Unsaved as error:
            raise Nothing("unsaved") from error
        except (NoAnswer, Refused) as error:
            raise _down(str(error)) from error

    def _enough(self, kind: Kind, by_itself: bool) -> Nothing:
        """For today. Is it all, or only this kind?"""
        return Nothing(kind.name if any(self.left(other, by_itself) for other in (MESSAGE, PICTURE) if other.name != kind.name) else "limit")

    def _rounds(self, ai: AI, kind: Kind, wish: str, readings: str, stopped: Callable[[], bool], ends: float, bill: Bill) -> list[Piece]:
        """One answer, and a second one if nothing in the first fits the board."""
        lately, problems = self.memory.lately(wish), list[str]()
        topic = kind.anything if same(wish) in _ANYTHING else wish
        for again in (False, True):
            left = ends - _AFTER - self.clock()
            if stopped():
                raise Stopped
            if left < _ROUND:
                break
            about = {"topic": topic, "today": f"{self.memory.now():%A, %d %B %Y}", "readings": readings, "lately": lately, "problems": problems}
            question = Question(kind.task, json.dumps({name: value for name, value in about.items() if value}, ensure_ascii=False), kind.form)
            aside = (_LOOK_AT * LOOKS.into + _LOOK * LOOKS.out) if kind.looks else 0.0
            try:
                told = _ask(ai, (WRITES, SPARE), question, kind.most, kind.least, left, bill, aside, self.clock)
            except _NoRoom:
                break
            if told.get("unsuitable") is True:
                raise Nothing("unsuitable", "the AI says so")
            pieces, problems = kind.read(told, lately)
            if pieces:
                flags = self._unfit(ai, [f"{piece.text or piece.title}\n{piece.by}".strip() for piece in pieces], ends)
                pieces = [piece for piece, unfit in zip(pieces, flags, strict=True) if not unfit]
                if not pieces:
                    raise Nothing("unsuitable", "all that came")
                return pieces
        raise Nothing("unfit" if problems else "down", " ".join(problems))

    def _best_first(self, ai: AI, wish: str, pieces: list[Piece], ends: float, bill: Bill) -> list[Piece]:
        try:
            told = _ask(ai, (LOOKS, SPARE), pictures.look(wish, pieces), _LOOK, _LOOK, ends - self.clock(), bill, 0.0, self.clock, _LOOK_AT)
        except (NoAnswer, Refused, _NoRoom):
            return pieces  # nobody has looked, so the first one is as good as any
        return pictures.best_first(pieces, told)

    def _unfit(self, ai: AI, texts: list[str], ends: float) -> list[bool]:
        """If nobody can say whether it is fit there is nothing at all."""
        try:
            return ai.unfit(texts, min(10.0, max(1.0, ends - self.clock())))
        except (NoAnswer, Refused) as error:
            raise _down(f"nobody can say whether it is fit: {error}") from error


def _down(why: str) -> Nothing:
    """People hear only that there was no answer. Who looks after the program finds in its log that the key is wrong."""
    _log.warning("The AI gave no answer: %s", why)
    return Nothing("down", why)


class _Turn:
    """Those who want the same wait for each other."""

    def __init__(self) -> None:
        self.lock = Lock()


class _NoRoom(Exception):
    """What is left of the dollars of a request is not enough for another answer."""


def _who(kind: Kind, by_itself: bool) -> tuple[str, str, int]:
    return (ITSELF, kind.name, kind.itself) if by_itself else (PEOPLE, kind.name, kind.people)


def _ask(ai: AI, models: Sequence[Model], question: Question, most: int, least: int, seconds: float, bill: Bill, aside: float,
         clock: Callable[[], float], tokens: int = 0) -> Mapping[str, Any]:  # fmt: skip
    """The answer of the first model. If the AI does not know it any more, that of the next. A refusal costs nothing."""
    ends = clock() + seconds
    # A token has about four letters, so this is on the safe side.
    asked = tokens or (len(question.task) + len(question.about) + len(json.dumps(question.form))) // 2
    for model in models:
        last = model is models[-1]
        room = min(most, bill.room(model, asked, 0.0 if last else aside))  # the last one is dearer, so nothing is put aside there
        if room < least:
            raise _NoRoom
        cost = bill.asks(model, asked, room)
        try:
            answer = ai.ask(model, question, room, min(60.0, max(1.0, ends - clock())))
        except Refused as error:
            bill.refused(cost)
            if last or not error.another:
                raise
            continue
        bill.answered(cost, answer.dollars)
        return answer.told
    raise _NoRoom
