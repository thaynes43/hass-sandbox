"""What hangs on the board, and why.

A calculation and nothing else: a state and a moment go in, the next state comes out. It reads no clock, no file and no
network, and it cannot write to a board.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from boardkeeper.card import EMPTY, Card, Cells, Level, Setting, Source

#: By itself nothing interrupts a card that has just gone up.
FIRST_LOOK = timedelta(minutes=1)
#: With less than this left a card does not come back.
WORTH_IT = timedelta(minutes=2)
#: So long the clock has the board between two cards that take turns.
CALM = timedelta(minutes=10)
#: A reminder holds the board no longer than this.
REMINDER_MINUTES = 5.0


class Why(StrEnum):
    CLOCK = "Nothing else wants the board"
    TURN = "It is its turn"
    ITS_TIME = "It is the time for it"
    SENT = "Somebody sent it"
    REMINDER = "It starts soon"
    CALLED = "Somebody wanted to see it now"
    BACK = "It was interrupted and goes on"
    STAYS = "Nothing else is there"
    NOTHING = "There is nothing to show"
    ASLEEP = "The board sleeps"


_WHY = {
    Level.CLOCK: Why.CLOCK,
    Level.TURN: Why.TURN,
    Level.ITS_TIME: Why.ITS_TIME,
    Level.PERSON: Why.SENT,
    Level.REMINDER: Why.REMINDER,
}


@dataclass(frozen=True)
class Held:
    """A card that hangs, was interrupted or waits."""

    card: Card
    #: How long it has really hung on an awake board, in all.
    hung: timedelta = timedelta(0)
    #: The same since it last went up.
    this_time: timedelta = timedelta(0)
    #: Somebody stands there and has asked for it. Nothing is more important.
    called: bool = False

    @property
    def rank(self) -> int:
        return max(Level) + 1 if self.called else self.card.level

    @property
    def left(self) -> timedelta | None:
        return None if self.card.minutes is None else timedelta(minutes=self.card.minutes) - self.hung

    @property
    def over(self) -> bool:
        return self.left is not None and self.left <= timedelta(0)

    @property
    def worth_it(self) -> bool:
        return not self.hung or self.left is None or self.left >= WORTH_IT


@dataclass(frozen=True)
class State:
    #: Up to here the time has been counted.
    at: datetime
    shown: Held | None = None
    why: Why = Why.NOTHING
    #: The latest is the last.
    interrupted: tuple[Held, ...] = ()
    #: What people let wait, in their order.
    line: tuple[Held, ...] = ()
    #: What has had its time, and until when it could still be offered.
    done: Mapping[str, datetime] = field(default_factory=dict)
    #: When the last card of a source had had its time.
    last: Mapping[str, datetime] = field(default_factory=dict)
    #: How long the clock has hung since the last card that took a turn.
    calm: timedelta = timedelta(0)
    awake: bool = True
    #: Sources that failed in this step, with their error.
    faults: Mapping[str, str] = field(default_factory=dict)

    @property
    def cells(self) -> Cells:
        return EMPTY if self.shown is None else self.shown.card.cells


@dataclass(frozen=True)
class Board:
    awake: bool = True
    #: Whether what is shown has really hung there since the last step. Not so while the board does not answer.
    took: bool = True


def step(state: State, now: datetime, board: Board, sources: Sequence[Source], settings: Mapping[str, Setting]) -> State:
    """The state at *now*."""
    if now < state.at:
        raise ValueError("time does not go back")
    state = replace(_count(state, now, board), faults={})
    if not board.awake:
        return replace(_night(state) if state.awake else state, awake=False, why=Why.ASLEEP)
    state = replace(state, awake=True)
    if state.shown is not None and state.shown.over:
        state = _ended(state, state.shown.card)  # it may hang on, but its rest begins
    by_key = {source.key: source for source in sources}
    state = _fresh(state, by_key, settings)
    offers, state = _offers(state, sources, settings)
    return _choose(state, offers, by_key)


def ahead(
    state: State, until: datetime, awake: Callable[[datetime], bool], sources: Sequence[Source], settings: Mapping[str, Setting]
) -> Iterator[State]:
    """The same calculation, run forward in minutes. It gives each state in which another card goes up."""
    while state.at < until:
        before = state
        now = state.at + timedelta(minutes=1)
        state = step(state, now, Board(awake(now)), sources, settings)
        if _key(state) != _key(before) or state.awake != before.awake:
            yield state


# What people do. Each gives a new state, and the next step acts on it.


def send(state: State, card: Card, wait: bool = False) -> State:
    """Something from a person. It goes up at once, or it waits until the board is free."""
    held = Held(card)
    if wait:
        return replace(state, line=(*state.line, held))
    if state.shown is not None and state.shown.rank > card.level:
        return replace(state, interrupted=(*state.interrupted, held))  # the next one
    return _up(state, held, Why.SENT)


def show(state: State, card: Card, minutes: float = 1) -> State:
    """Somebody wants to see it now. It beats everything, for a short time. Nobody waits for it until the next morning."""
    key, until = f"{card.key}:shown {state.at.isoformat()}", state.at + 2 * timedelta(minutes=minutes)
    card = replace(card, key=key, minutes=minutes, fresh_until=min(card.fresh_until, until))
    return _up(state, Held(card, called=True), Why.CALLED)


def show_next(state: State, key: str) -> State:
    """What waits or was interrupted goes up now and keeps the rest of its time."""
    for held in (*state.interrupted, *state.line):
        if held.card.key == key:
            return _up(_without(state, key), replace(held, called=True), Why.CALLED)
    return state


def earlier(state: State, key: str) -> State:
    """One place forward in the line."""
    line = list(state.line)
    place = next((n for n, held in enumerate(line) if held.card.key == key), 0)
    if place:
        line[place - 1], line[place] = line[place], line[place - 1]
    return replace(state, line=tuple(line))


def remove(state: State, key: str) -> State:
    """It goes, wherever it is, and does not come again."""
    if state.shown is not None and state.shown.card.key == key:
        return _finish(state)
    for held in (*state.interrupted, *state.line):
        if held.card.key == key:
            state = _ended(_without(state, key), held.card)
    return state


# The steps of the calculation.


def _key(state: State) -> str | None:
    return None if state.shown is None else state.shown.card.key


def _count(state: State, now: datetime, board: Board) -> State:
    """Time belongs to a card only while the board is awake and has taken it."""
    passed, shown = now - state.at, state.shown
    state = replace(state, at=now)
    if shown is None or not (state.awake and board.awake and board.took):
        return state
    shown = replace(shown, hung=shown.hung + passed, this_time=shown.this_time + passed)
    return replace(state, shown=shown, calm=state.calm + passed if shown.card.level is Level.CLOCK else state.calm)


def _night(state: State) -> State:
    """The board goes to sleep. What a person sent goes on in the morning with the rest of its time, unless it was to stay
    for the day. All else is chosen anew in the morning."""
    if state.shown is not None and (state.shown.card.level is not Level.PERSON or state.shown.card.minutes is None):
        state = _finish(state)
    keep = tuple(held for held in state.interrupted if held.card.level is Level.PERSON and held.card.minutes is not None)
    return replace(state, interrupted=keep, calm=timedelta(0))


def _fresh(state: State, by_key: Mapping[str, Source], settings: Mapping[str, Setting]) -> State:
    """Nothing hangs or waits that is not true any more, or whose source was switched off."""

    def stays(held: Held) -> bool:
        return held.card.fresh_until > state.at and settings.get(held.card.source, Setting()).on

    if state.shown is not None and not stays(state.shown):
        state = _finish(state)
    if state.shown is not None:
        state, drawn = _draw(state, state.shown, by_key)
        state = _finish(state) if drawn is None else replace(state, shown=drawn)
    return replace(
        state,
        interrupted=tuple(held for held in state.interrupted if stays(held)),
        line=tuple(held for held in state.line if stays(held)),
        done={key: until for key, until in state.done.items() if until > state.at},
    )


def _draw(state: State, held: Held, by_key: Mapping[str, Source]) -> tuple[State, Held | None]:
    """The card as it is now. None if its source says that it is over, or fails: then nobody knows whether it is still true."""
    source = by_key.get(held.card.source)
    if source is None:
        return state, held
    try:
        drawn = source.draw(held.card, state.at, held.hung)
        return state, None if drawn is None else replace(held, card=replace(held.card, cells=drawn))
    except Exception as error:  # noqa: BLE001 - one source must not stop the board
        return _fault(state, source, error), None


def _offers(state: State, sources: Sequence[Source], settings: Mapping[str, Setting]) -> tuple[list[Held], State]:
    """What the sources have for this moment. The one that has waited longest comes first."""
    offers: list[Held] = []
    there = {held.card.key for held in (*state.interrupted, *state.line)} | {_key(state)}
    for source in sorted(sources, key=lambda source: state.last.get(source.key, datetime.min.replace(tzinfo=state.at.tzinfo))):
        setting = settings.get(source.key, Setting())
        if not setting.allows(state.at, state.last.get(source.key)):
            continue
        try:
            card = source.offer(state.at)
        except Exception as error:  # noqa: BLE001
            state = _fault(state, source, error)
            continue
        if card is None or card.source != source.key or card.key in state.done or card.key in there or card.fresh_until <= state.at:
            continue
        minutes = setting.minutes if setting.minutes is not None else card.minutes
        if card.level is Level.CLOCK:
            minutes = None
        elif card.level is Level.REMINDER:
            minutes = min(minutes or REMINDER_MINUTES, REMINDER_MINUTES)
        offers.append(Held(replace(card, minutes=minutes)))
    return offers, state


def _choose(state: State, offers: list[Held], by_key: Mapping[str, Source]) -> State:
    shown = state.shown
    clock = any(held.card.level is Level.CLOCK for held in offers) or (shown is not None and shown.card.level is Level.CLOCK)
    if clock and state.calm < CALM:
        offers = [held for held in offers if held.card.level is not Level.TURN]
    if shown is not None and not shown.over:
        # By itself only something more important gets past it, and not in its first minute. A line is there to wait.
        offers = [held for held in offers if held.rank > shown.rank]
        if shown.card.level is not Level.CLOCK:
            if shown.this_time < FIRST_LOOK or not offers:
                return state
            best = max(offers, key=lambda held: held.rank)
            return _up(state, best, _WHY[best.card.level])
    # Of the same level: what was interrupted, the latest first, then the line, then the sources.
    waiting = [(held, Why.BACK if held.hung else _WHY[held.card.level]) for held in reversed(state.interrupted)]
    waiting += [(held, _WHY[held.card.level]) for held in (*state.line, *offers)]
    for held, why in sorted(waiting, key=lambda one: -one[0].rank):
        if shown is not None and not shown.over and held.rank <= shown.rank:
            break
        state, drawn = _draw(_without(state, held.card.key), held, by_key)
        if drawn is not None:
            return _up(state, drawn, why)
        state = _ended(state, held.card)
    if shown is not None and shown.over:
        return replace(state, why=Why.STAYS)
    return state if shown is not None else replace(state, why=Why.NOTHING)


def _up(state: State, held: Held, why: Why) -> State:
    """It goes up. What hung there comes back later if it still has time."""
    shown = state.shown
    if shown is not None:
        if shown.over or shown.card.level is Level.CLOCK or not shown.worth_it:
            state = _finish(state)
        else:
            state = replace(state, interrupted=(*state.interrupted, replace(shown, this_time=timedelta(0), called=False)))
    calm = timedelta(0) if held.card.level is Level.TURN else state.calm
    return replace(state, shown=replace(held, this_time=timedelta(0)), why=why, calm=calm)


def _finish(state: State) -> State:
    """What hangs there goes and does not come back."""
    return state if state.shown is None else replace(_ended(state, state.shown.card), shown=None, why=Why.NOTHING)


def _ended(state: State, card: Card) -> State:
    """It has had its time. The clock never has."""
    if card.level is Level.CLOCK or card.key in state.done:
        return state
    return replace(state, done={**state.done, card.key: card.fresh_until}, last={**state.last, card.source: state.at})


def _without(state: State, key: str) -> State:
    return replace(
        state,
        interrupted=tuple(held for held in state.interrupted if held.card.key != key),
        line=tuple(held for held in state.line if held.card.key != key),
    )


def _fault(state: State, source: Source, error: Exception) -> State:
    return replace(state, faults={**state.faults, source.key: f"{type(error).__name__}: {error}"})
