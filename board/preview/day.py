"""Plays a day and keeps what a person would see."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from itertools import pairwise

from boardkeeper.card import Level, Setting, Source
from boardkeeper.core import Board, Held, State, ahead, step
from boardkeeper.flaps import Cells
from preview.demo import Act

TICK = timedelta(seconds=15)

Awake = Callable[[datetime], bool]


@dataclass(frozen=True)
class Moment:
    """From *at* on the board looks like this, until the next one."""

    at: datetime
    cells: Cells
    awake: bool
    key: str
    title: str
    about: str
    why: str
    level: Level | None
    #: What comes back afterwards, and how many minutes it has left.
    back: tuple[tuple[str, int | None], ...]
    line: tuple[str, ...]
    #: What would come next if nobody did anything. Only where another card goes up.
    coming: tuple[tuple[datetime, str], ...] | None
    act: str = ""


def play(
    start: datetime, end: datetime, sleep: tuple[time, time], sources: Sequence[Source], settings: Mapping[str, Setting], acts: Sequence[Act],
    world: Callable[[datetime], None],
) -> list[Moment]:  # fmt: skip
    """*world* is called before each step and brings the house up to date."""

    def awake(now: datetime) -> bool:
        return not Setting(hours=sleep).allows(now, None)

    state, now, todo, moments = State(start), start, sorted(acts, key=lambda act: act[0]), list[Moment]()
    while now < end:
        world(now)
        # First the time that has passed, then what people do at this moment.
        state, act = step(state, now, Board(awake(now)), sources, settings), ""
        while todo and todo[0][0] <= now:
            _, act, does = todo.pop(0)
            state = does(state)
        state = step(state, now, Board(awake(now)), sources, settings)
        if state.faults:
            raise RuntimeError(state.faults)
        moment = _moment(state, now, act)
        last = moments[-1] if moments else None
        if last and not moment.awake:
            moment = replace(moment, cells=last.cells)  # nobody turns the flaps of a board that sleeps
        new = last is None or (last.key, last.awake) != (moment.key, moment.awake)
        if new or act or (last and (last.cells, last.why, last.line) != (moment.cells, moment.why, moment.line)):
            moments.append(_with_coming(moment, state, awake, sources, settings) if new or act else moment)
        now += TICK
    return moments


def changes_an_hour(moments: Sequence[Moment]) -> int:
    """The most in any hour that the board makes by itself: another card goes up that is not the clock and that nobody sent."""
    ups = [now.at for before, now in pairwise(moments)
           if now.key != before.key and now.level not in (None, Level.CLOCK, Level.PERSON)]
    return max((sum(timedelta(0) <= other - one < timedelta(hours=1) for other in ups) for one in ups), default=0)


def _moment(state: State, now: datetime, act: str) -> Moment:
    shown = state.shown
    card = shown.card if shown else None
    return Moment(
        now, state.cells, state.awake, card.key if card else "", card.title if card else "", card.about if card else "", str(state.why),
        card.level if card else None, tuple((held.card.title, _left(held)) for held in reversed(state.interrupted)),
        tuple(held.card.title for held in state.line), None, act)  # fmt: skip


def _left(held: Held) -> int | None:
    return None if held.left is None else round(held.left / timedelta(minutes=1))


def _with_coming(moment: Moment, state: State, awake: Awake, sources: Sequence[Source], settings: Mapping[str, Setting]) -> Moment:
    coming = []
    for later in ahead(state, moment.at + timedelta(hours=12), awake, sources, settings):
        coming.append((later.at.astimezone(moment.at.tzinfo), later.shown.card.title if later.shown and later.awake else "The board sleeps" if not later.awake else "Nothing"))
        if len(coming) == 4:
            break
    return replace(moment, coming=tuple(coming))
