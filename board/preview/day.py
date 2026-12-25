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
    #: How many minutes it can hang there from now on, if nothing interrupts it. None is until the board sleeps.
    left: int | None
    #: What waits and has not been there yet.
    line: tuple[str, ...]
    #: What would come next if nobody did anything, and what of it was interrupted and comes back. Only where another card goes up.
    coming: tuple[tuple[datetime, str], ...] | None = None
    back: tuple[tuple[datetime, str], ...] | None = None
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
        card.level if card else None, _left(shown, now) if shown else None,
        tuple(held.card.title for held in (*state.interrupted, *state.line) if not held.hung), act=act)  # fmt: skip


def _left(held: Held, now: datetime) -> int | None:
    """The rest of its minutes, or less if it is not true for so long."""
    return None if held.left is None else round(min(held.left, held.card.fresh_until - now) / timedelta(minutes=1))


def _with_coming(moment: Moment, state: State, awake: Awake, sources: Sequence[Source], settings: Mapping[str, Setting]) -> Moment:
    coming, back, waiting = list[tuple[datetime, str]](), list[tuple[datetime, str]](), {held.card.key for held in state.interrupted if held.hung}
    for later in ahead(state, moment.at + timedelta(hours=12), awake, sources, settings):
        card = later.shown.card if later.shown and later.awake else None
        told = later.at.astimezone(moment.at.tzinfo), card.title if card else "Nothing" if later.awake else "The board sleeps"
        if len(coming) < 4:
            coming.append(told)
        if card and card.key in waiting:
            back.append(told)
        waiting &= {held.card.key for held in later.interrupted}
        if len(coming) == 4 and not waiting:
            break
    return replace(moment, coming=tuple(coming), back=tuple(back))
