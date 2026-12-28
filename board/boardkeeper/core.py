"""What hangs on the board, and why.

A calculation and nothing else: a state and a moment go in, the next state comes out. It reads no clock, no file and no
network, and it cannot write to a board.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from boardkeeper.card import SHOWN, Card, Level, Seen, Setting, Source
from boardkeeper.flaps import EMPTY, Cells

#: The most that one step counts. If it was longer the program stood still, and nobody knows what hung there.
LONGEST = timedelta(minutes=1)
#: By itself nothing interrupts a card that has just gone up.
FIRST_LOOK = timedelta(minutes=1)
#: With less than this left a card does not come back. Of what came by itself, three quarters of its time are also enough.
WORTH_IT = timedelta(minutes=2)
ENOUGH = 3 / 4
#: So long the clock has the board between two cards that take turns.
CALM = timedelta(minutes=10)
#: By itself the board does not turn twice within so short a time, because it may lose the second one. So what only counts the time does not turn its
#: flaps if it goes so soon after, and the clock does not come for so short a time.
MOMENT = timedelta(seconds=30)
NEVER = datetime.min.replace(tzinfo=UTC)
_COUNTS = Level.CLOCK, Level.REMINDER
#: Two taps so close are one.
TWICE = timedelta(seconds=1.5)
#: A reminder holds the board no longer than this.
REMINDER_MINUTES = 5.0
#: So long a card is remembered.
MEMORY = timedelta(days=400)


class Why(StrEnum):
    CLOCK = "Nothing else wants the board"
    TURN = "Its turn"
    ITS_TIME = "Right on time"
    SENT = "Somebody sent it"
    REMINDER = "It starts soon"
    CALLED = "Somebody wanted to see it now"
    BACK = "Back after an interruption"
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
    #: How often something else came between.
    cut: int = 0

    @property
    def rank(self) -> tuple[int, float]:
        """A higher level first. Of the cards that have their time, the one that is over soonest."""
        return self.card.level, -self.card.fresh_until.timestamp() if self.card.level is Level.ITS_TIME else 0

    @property
    def left(self) -> timedelta | None:
        return None if self.card.minutes is None else timedelta(minutes=self.card.minutes) - self.hung

    @property
    def over(self) -> bool:
        return self.left is not None and self.left <= timedelta(0)

    @property
    def worth_it(self) -> bool:
        if not self.hung or self.left is None:
            return True
        by_itself = self.card.level < Level.PERSON
        return self.left >= WORTH_IT and not (by_itself and self.hung >= ENOUGH * (self.hung + self.left))


@dataclass(frozen=True)
class State:
    #: Up to here the time has been counted. In UTC, which has no summer time.
    at: datetime
    shown: Held | None = None
    why: Why = Why.NOTHING
    #: The latest is the last.
    interrupted: tuple[Held, ...] = ()
    #: What people let wait, in their order.
    line: tuple[Held, ...] = ()
    #: What has had its time, and until when it could still be offered.
    done: Mapping[str, datetime] = field(default_factory=dict)
    #: When each card had had its time, for as long as a list may be.
    seen: Seen = field(default_factory=dict)
    #: When the last card of a source had had its time.
    last: Mapping[str, datetime] = field(default_factory=dict)
    #: How long the clock has hung since the last card that took a turn.
    calm: timedelta = timedelta(0)
    awake: bool = True
    #: When the board turned its flaps last.
    turned: datetime = NEVER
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
    """The state at *now*, which is the time of the house. By itself the board does not turn twice within a moment."""
    before, after = state.shown, _step(state, now, board, sources, settings)
    if not after.awake:
        return after
    if not state.awake or (before and not _on(before, [source.key for source in sources], settings)):
        return replace(after, turned=after.at)  # it wakes up, or a person has switched off what hangs there
    same = _key(state) == _key(after)
    if same and state.cells == after.cells:
        return after
    # The old flaps stay, and if it is another card, the old card with them.
    if same and after.shown:
        still = replace(after, shown=replace(after.shown, card=replace(after.shown.card, cells=state.cells)))
    else:
        still = replace(_count(state, now, board), faults=after.faults)
        if still.shown and (still.shown.over or still.shown.card.fresh_until <= still.at):
            still = _ended(still, still.shown)  # it hangs on, but its rest begins, or what waits for that would never come
    if timedelta(0) < after.at - state.turned < MOMENT:
        return still
    if before and (_level(after) in _COUNTS if same else _level(after) is Level.CLOCK):
        # A minute goes by on the card, or the clock goes up. Does something else follow at once?
        later = _step(after, now + MOMENT, board, sources, settings)
        if _key(later) != _key(after):
            sooner = _step(replace(state, calm=state.calm + MOMENT), now, board, sources, settings)  # perhaps it can come now
            return still if same or _level(sooner) is Level.CLOCK else sooner
    return replace(after, turned=after.at)


def _step(state: State, now: datetime, board: Board, sources: Sequence[Source], settings: Mapping[str, Setting]) -> State:
    state = replace(_count(state, now, board), faults={})
    if not board.awake:
        return replace(_night(state) if state.awake else state, awake=False, why=Why.ASLEEP)
    if not state.awake:
        state = replace(state, awake=True, why=Why.NOTHING if state.shown is None else _why(state.shown))
    if state.shown is not None and state.shown.over:
        state = _ended(state, state.shown)  # it may hang on, but its rest begins
    by_key = {source.key: source for source in sources}
    state = _fresh(state, now, by_key, settings)
    offers, state = _offers(state, now, sources, settings)
    return _choose(state, now, offers, by_key)


def ahead(
    state: State, until: datetime, awake: Callable[[datetime], bool], sources: Sequence[Source], settings: Mapping[str, Setting]
) -> Iterator[State]:
    """The same calculation, run forward in minutes. It gives each state in which another card goes up.

    *until* is a time of the house, as *now* is in a step.
    """
    at = state.at
    while at < until:
        before, at = state, at + timedelta(minutes=1)
        now = at.astimezone(until.tzinfo)
        state = step(state, now, Board(awake(now)), sources, settings)
        if _key(state) != _key(before) or state.awake != before.awake:
            yield state


def soon(state: State, until: datetime, awake: Callable[[datetime], bool], sources: Sequence[Source], settings: Mapping[str, Setting], one: Source) -> bool:
    """Whether the next card that goes up before *until* would be that of *one*, which stands for the source with its key."""
    sources = [one if source.key == one.key else source for source in sources]
    later = next(ahead(state, until, awake, sources, settings), None)
    return later is not None and later.awake and later.shown is not None and later.shown.card.source == one.key


# What people do. First a step to this moment, so that the time before belongs to what hung there. Then one of these, and a step again.


def send(state: State, card: Card, wait: bool = False) -> State:
    """Something from a person. It goes up at once, or it waits until the board is free."""
    if card.key in state.done or card.key in [held.card.key for held in _all(state)]:
        return state  # the same key is the same thing, as after a double tap
    held = Held(card)
    if wait:
        return replace(state, line=(*state.line, held))
    if state.shown is not None and state.shown.card.level > card.level:
        return replace(state, interrupted=(*state.interrupted, held))  # the next one
    return _up(state, held, Why.SENT)


def show(state: State, card: Card, minutes: float = 1, until: datetime | None = None) -> State:
    """Somebody stands there and wants to see it. It goes up over everything and then counts as sent by a person.

    It has its own key, so the card can still have its turn. Nobody waits for it until the next morning, if *until* does not say so.
    """
    for held in _all(state):
        if held.card.key.startswith(card.key + SHOWN):  # tapped again
            return state if held is state.shown else show_next(state, held.card.key)
    key, until = f"{card.key}{SHOWN}{state.at.isoformat()}", until or state.at + 2 * timedelta(minutes=minutes)
    card = replace(card, key=key, minutes=minutes, level=Level.PERSON, fresh_until=min(card.fresh_until, until))
    return _up(state, Held(card), Why.CALLED)


def surprise(state: State, now: datetime, sources: Sequence[Source], minutes: float = 2) -> State:
    """Somebody wants something, whatever it is. *sources* are those that are fun. The one that was not there for the longest
    time gives it, and each tap gives another thing."""
    if state.shown is not None and state.shown.this_time < TWICE and state.why is Why.CALLED:
        return state
    # A list gives nothing twice in a day. For a surprise all that was there today counts as yesterday's, so that no tap is for nothing.
    seen = {key: at - timedelta(days=1) for key, at in {**state.seen, **{held.card.thing: state.at for held in _all(state)}}.items()}
    cards = list[Card]()
    for source in sources:
        try:
            cards += [card for card in [source.offer(now, seen)] if card is not None and card.source == source.key]
        except Exception as error:  # noqa: BLE001 - one source must not stop the board
            state = _fault(state, source, error)
    card = min(cards, key=lambda card: max((at for key, at in seen.items() if key.startswith(card.source + " ")), default=NEVER), default=None)
    if card is None:
        return state
    # It counts as seen from the tap on, because the next tap may cut it short.
    return show(replace(state, seen={**state.seen, card.thing: state.at}), card, minutes)


def show_next(state: State, key: str) -> State:
    """What waits or was interrupted goes up now and keeps the rest of its time. It counts as sent by a person, if not more."""
    for held in (*state.interrupted, *state.line):
        if held.card.key == key:
            return _up(_without(state, key), replace(held, card=replace(held.card, level=max(held.card.level, Level.PERSON))), Why.CALLED)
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
        return replace(_finish(state), turned=state.at)
    for held in (*state.interrupted, *state.line):
        if held.card.key == key:
            state = _ended(_without(state, key), held)
    return state


def was_there(state: State, keys: Iterable[str]) -> State:
    """These count as seen now, because the same letters come in another way."""
    return replace(state, seen={**state.seen, **dict.fromkeys(keys, state.at)})


# The steps of the calculation.


def _key(state: State) -> str | None:
    return None if state.shown is None else state.shown.card.key


def _level(state: State) -> Level:
    """A black board is no more than a clock."""
    return Level.CLOCK if state.shown is None else state.shown.card.level


def _why(held: Held) -> Why:
    return Why.BACK if held.hung else _WHY[held.card.level]


def _on(held: Held, sources: Collection[str], settings: Mapping[str, Setting]) -> bool:
    """Whether its source is there and switched on. One can look at a card of a source that is switched off."""
    there = held.card.level is Level.PERSON or held.card.source in sources
    return there and (SHOWN in held.card.key or settings.get(held.card.source, Setting()).on)


def _all(state: State) -> tuple[Held, ...]:
    return (*(() if state.shown is None else (state.shown,)), *state.interrupted, *state.line)


def _count(state: State, now: datetime, board: Board) -> State:
    """Time belongs to a card only while the board is awake and has taken it."""
    at, shown = now.astimezone(UTC), state.shown
    passed = min(max(at - state.at, timedelta(0)), LONGEST)
    if at < state.at:  # somebody has put the clock right
        last, seen = ({key: min(then, at) for key, then in times.items()} for times in (state.last, state.seen))
        state = replace(state, last=last, seen=seen)
        if state.at - at > timedelta(hours=1):  # by days, perhaps: then nothing is over for longer than one
            state = replace(state, done={key: min(until, at + timedelta(days=1)) for key, until in state.done.items()})
    state = replace(state, at=at)
    if shown is None or not (state.awake and board.awake and board.took):
        return state
    shown = replace(shown, hung=shown.hung + passed, this_time=shown.this_time + passed)
    return replace(state, shown=shown, calm=state.calm + passed if shown.card.level is Level.CLOCK else state.calm)


def _night(state: State) -> State:
    """The board goes to sleep. What a person sent goes on in the morning with the rest of its time, unless it was to stay
    for the day. All else is chosen anew in the morning."""
    if state.shown is not None and (state.shown.card.level is not Level.PERSON or state.shown.card.minutes is None):
        state = _finish(state)
    line = state.line
    state = _keep(state, lambda held: held.card.level is Level.PERSON and held.card.minutes is not None)
    return replace(state, line=line, calm=timedelta(0))


def _fresh(state: State, now: datetime, by_key: Mapping[str, Source], settings: Mapping[str, Setting]) -> State:
    """Nothing hangs or waits that is not true any more, or whose source is gone or was switched off."""

    def stays(held: Held) -> bool:
        return held.card.fresh_until > state.at and _on(held, by_key, settings)

    if state.shown is not None and not stays(state.shown):
        state = _finish(state)
    if state.shown is not None:
        shown, source = state.shown, state.shown.card.source
        state, drawn = _draw(state, now, shown, by_key)
        if drawn is None and source not in state.faults:
            state = replace(_untrue(state, shown), shown=None, why=Why.NOTHING)
        else:
            state = replace(state, shown=drawn) if drawn else _leave(state)
    state = _keep(state, stays)
    return replace(state, done={key: until for key, until in state.done.items() if until > state.at})


def _draw(state: State, now: datetime, held: Held, by_key: Mapping[str, Source]) -> tuple[State, Held | None]:
    """The card as it is now. None if its source says that it is over, or shows nothing, or fails: then nobody knows whether it
    is true."""
    source = by_key.get(held.card.source)
    if source is None:
        return state, held
    try:
        drawn = source.draw(replace(held.card, key=held.card.thing), now, held.hung)
        return state, None if drawn is None or drawn == EMPTY else replace(held, card=replace(held.card, cells=drawn))
    except Exception as error:  # noqa: BLE001 - one source must not stop the board
        return _fault(state, source, error), None


def _offers(state: State, now: datetime, sources: Sequence[Source], settings: Mapping[str, Setting]) -> tuple[list[Held], State]:
    """What the sources have for this moment. The one that has waited longest comes first."""
    offers: list[Held] = []
    # What is over for now counts as seen, even if it never hung there, or a list would offer it again and again.
    seen = {**state.seen, **dict.fromkeys(state.done, state.at)}
    for source in sorted(sources, key=lambda source: state.last.get(source.key, NEVER)):
        try:
            if held := _offer(state, now, source, settings.get(source.key, Setting()), seen):
                offers.append(held)
        except Exception as error:  # noqa: BLE001 - one source must not stop the board
            state = _fault(state, source, error)
    return offers, state


def _offer(state: State, now: datetime, source: Source, setting: Setting, seen: Seen) -> Held | None:
    if not setting.allows(now, None):
        return None
    card = source.offer(now, seen)
    if card is None or card.source != source.key or card.key in state.done or card.fresh_until <= state.at:
        return None
    if not card.due and not setting.allows(now, state.last.get(source.key)):
        return None  # it rests. When to leave does not wait for that, for another child may have had the last card
    minutes = None if card.firm else setting.minutes if setting.minutes is not None else card.minutes
    if card.level is Level.REMINDER:
        minutes = min(minutes or REMINDER_MINUTES, REMINDER_MINUTES)
    return Held(replace(card, minutes=minutes))


def _choose(state: State, now: datetime, offers: list[Held], by_key: Mapping[str, Source]) -> State:
    shown = state.shown
    clock = any(held.card.level is Level.CLOCK for held in offers) or (shown is not None and shown.card.level is Level.CLOCK)
    if clock and state.calm < CALM:
        offers = [held for held in offers if held.card.level is not Level.TURN]
    # Of the same level: what was interrupted, the latest first, then the line, then the sources.
    line = state.line
    if shown is not None and not shown.over and shown.card.level is not Level.CLOCK:
        if shown.this_time < FIRST_LOOK:
            return state
        line = ()  # it is there to wait
    firm = next((held.card.key for held in offers if held.card.fresh_until - held.card.firm <= state.at), None)
    if firm and shown is not None and not shown.over and (shown.card.key == firm or shown.card.level is Level.PERSON):
        return state

    def rank(held: Held) -> tuple[bool, bool, tuple[int, float]]:
        return firm is not None and held.card.level is Level.PERSON, held.card.key == firm, held.rank

    for held in sorted((*reversed(state.interrupted), *line, *offers), key=rank, reverse=True):
        if shown is not None and not shown.over and held.card.key != firm and held.rank <= shown.rank:
            return state
        state, drawn = _draw(state, now, held, by_key)
        if drawn is not None:
            return _up(_without(state, held.card.key), drawn, _why(held))
        if held.card.source not in state.faults:  # if it failed, it may come back
            state = _untrue(_without(state, held.card.key), held)
    return state if shown is None or not shown.over else replace(state, why=Why.STAYS)


def _up(state: State, held: Held, why: Why) -> State:
    state = _leave(state)
    calm = timedelta(0) if held.card.level is Level.TURN else state.calm
    return replace(state, shown=replace(held, this_time=timedelta(0)), why=why, calm=calm, turned=state.at)


def _leave(state: State) -> State:
    """What hangs there goes. It comes back later if it still has time, and what takes turns only as often as it may."""
    shown = state.shown
    if shown is None or shown.over or shown.card.level is Level.CLOCK or not shown.worth_it:
        return _finish(state)
    if shown.card.level is Level.TURN and shown.cut >= shown.card.returns:
        return _finish(state)
    return replace(state, shown=None, why=Why.NOTHING, interrupted=(*state.interrupted, replace(shown, cut=shown.cut + 1)))


def _finish(state: State) -> State:
    """What hangs there goes and does not come back."""
    return state if state.shown is None else replace(_ended(state, state.shown), shown=None, why=Why.NOTHING)


def _untrue(state: State, held: Held) -> State:
    """Its source says that it is not true any more. What is due then comes again if it is true after all."""
    return state if held.card.due else _ended(state, held)


def _ended(state: State, held: Held) -> State:
    """It is over and does not come again. If it has hung there it was seen, and its source rests. The clock never ends."""
    card = held.card
    if card.level is Level.CLOCK or card.key in state.done:
        return state
    state = replace(state, done={**state.done, card.key: card.fresh_until})
    if not held.hung or (SHOWN in card.key and not held.over):  # a look that was cut short is none
        return state
    seen = {key: at for key, at in state.seen.items() if state.at - at < MEMORY} | {card.thing: state.at}
    return replace(state, seen=seen, last=state.last if SHOWN in card.key else {**state.last, card.source: state.at})


def _without(state: State, key: str) -> State:
    """Without this one, which goes up or is already over."""
    interrupted, line = (tuple(held for held in helds if held.card.key != key) for helds in (state.interrupted, state.line))
    return replace(state, interrupted=interrupted, line=line)


def _keep(state: State, stays: Callable[[Held], bool]) -> State:
    """Only what may stay. What was interrupted and goes has had its time."""
    for held in state.interrupted:
        if not stays(held):
            state = _ended(state, held)
    return replace(state, interrupted=tuple(filter(stays, state.interrupted)), line=tuple(filter(stays, state.line)))


def _fault(state: State, source: Source, error: Exception) -> State:
    return replace(state, faults={**state.faults, source.key: f"{type(error).__name__}: {error}"})
