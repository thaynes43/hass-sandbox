"""Keeps the board: it takes the steps, does what people ask for, and writes down what hangs there."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from itertools import pairwise
from logging import INFO, WARNING, getLogger
from threading import RLock
from typing import Any
from uuid import uuid4

from boardkeeper import core
from boardkeeper.card import Card, Level, Setting, Source
from boardkeeper.core import MEMORY, NEVER, TWICE, Board, State, Why
from boardkeeper.errors import Not, named
from boardkeeper.flaps import EMPTY, Cells
from boardkeeper.house import House, NoSchool, Unread
from boardkeeper.sources.calendar import clock_time
from boardkeeper.sources.school import School
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.store import Hung, Store

#: Under this name it writes down what it wants to hang there.
OWN = "new"
#: If nothing else happens, how long a card has hung is written down so often. A stop loses no more than this.
SAVE = timedelta(minutes=1)
#: One can look so far ahead, and sees so many of the next cards.
FAR, NEXT = timedelta(hours=12), 4
#: A look ahead takes a while. It is good until something changes or the next card is due, and no longer than this, for what an AI has made
#: meanwhile. When a card is late nobody looks again within the short time.
FRESH, DUE = timedelta(minutes=5), timedelta(seconds=30)
#: A message is wanted for so long. One that is to stay goes when the board goes to sleep.
WANTED = timedelta(hours=36)
#: So long an empty board stays empty.
EMPTY_MINUTES = 30.0
#: So long the board says that there is no school, after somebody has said so.
SAID_MINUTES = 30.0
PERSON, _CLEAR, _SETTING, _QUIET, _NO_SCHOOL = "person", "clear ", "setting ", "quiet", "no school"

Hours = tuple[time, time]
_log = getLogger(__name__)


@dataclass(frozen=True)
class Next:
    """What hangs there from *at* on, if nobody does anything."""

    at: datetime
    #: None if the board sleeps then, or has nothing.
    card: Card | None
    awake: bool
    #: It was interrupted and goes on.
    back: bool


@dataclass
class Keeper:
    store: Store
    house: House
    sources: Sequence[Source]
    #: What the house begins with. What a person has changed since comes from the store.
    settings: Mapping[str, Setting]
    #: When the board sleeps.
    quiet: Hours | None
    clock: Callable[[], datetime]
    #: The keys of the sources that a surprise may come from.
    fun: Sequence[str] = ()
    #: What goes wrong now, in short, under the name of who does it.
    faults: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        now, known = self.clock(), {source.key for source in self.sources}
        self._lock, self._looking = RLock(), RLock()
        for key, told in [*self.store.facts(_SETTING).items(), (_QUIET, self.store.fact(_QUIET)), (_NO_SCHOOL, self.store.fact(_NO_SCHOOL))]:
            try:
                if key == _QUIET and told is not None:
                    self.quiet = hours(told["hours"])
                elif key == _NO_SCHOOL and told is not None:
                    self.house.no_school = NoSchool(datetime.fromisoformat(told["at"]), told["on"] is True)
                elif key in known:
                    self.settings = {**self.settings, key: setting(told)}
            except (LookupError, TypeError, ValueError) as error:  # an older program may have kept it in another way
                self.fault(f"setting {key}", named(error))
        self.state = self.store.state() or State(now, seen={card: at for card, at in self.store.seen.items() if now - at < MEMORY})
        self.store.missed(OWN, self.state.at, now)
        self._saved = datetime.min.replace(tzinfo=now.tzinfo)
        self._ahead: tuple[object, datetime, tuple[Next, ...], frozenset[str]] | None = None
        #: The sources and titles of what has hung there today.
        self._today, self._were = now.date(), self._hung_today(now)

    def awake(self, now: datetime) -> bool:
        return _awake(self.quiet, now)

    # The steps.

    def tick(self) -> None:
        """Every few seconds."""
        self._do(lambda state, now: state)

    def save(self) -> None:
        """Before the program stops."""
        with self._lock:
            self.store.keep(self.state)

    def _do(self, act: Callable[[State, datetime], State]) -> None:
        """First a step to this moment, so that the time before belongs to what hung there. Then what somebody does, and a step again."""
        with self._lock:
            now = self.clock()
            self.house.forget(now)
            self._now_is(self._step(self.state, now), now)
            state = act(self.state, now)
            if state is not self.state:
                self._now_is(self._step(state, now), now)

    def _step(self, state: State, now: datetime) -> State:
        return core.step(state, now, Board(self.awake(now)), self.sources, self.settings)

    def _now_is(self, state: State, now: datetime) -> None:
        before, self.state = self.state, state
        for key in {*before.faults, *state.faults}:
            self.fault(f"source {key}", state.faults.get(key, "").partition(":")[0])  # the rest may have a title in it
        self._write_down(state, now)
        if _mark(before) != _mark(state) or not timedelta(0) <= now - self._saved < SAVE:
            self.store.keep(state)
            self._saved = now
        self.fault("store", self.store.trouble())

    def _write_down(self, state: State, now: datetime) -> None:
        """A line for each card that goes up, and one when the board goes to sleep. Then nobody turns its flaps until the morning."""
        last, card = self.store.last(OWN), state.shown.card if state.shown else None
        if not state.awake:
            one = Hung(now, "", "", "The board sleeps", "", Why.ASLEEP, last.cells if last else EMPTY)
        elif card is None:
            one = Hung(now, "", "", "Nothing", "", Why.NOTHING, EMPTY)
        else:
            one = Hung(now, card.key, card.source, card.title, card.about, state.why, card.cells)
        if now.date() != self._today:
            self._today, self._were = now.date(), frozenset()
        self._were |= {(one.source, one.title)}
        if last is None or (last.card or last.why) != (one.card or one.why):
            self.store.wrote(OWN, one)
            _log.info("%s: %s", one.source or "nobody", one.why)
        elif last.cells != one.cells:
            self.store.turned(OWN, one.cells)

    def broken(self) -> dict[str, str]:
        with self._lock:
            return dict(self.faults)

    def fault(self, who: str, what: str = "") -> None:
        """Something does not work, or it works again. Each is said once."""
        with self._lock:
            before = self.faults.pop(who, "")
            if what:
                self.faults[who] = what
        if what != before:
            _log.log(WARNING if what else INFO, "%s: %s", who, what or "works again")

    # What people do.

    def message(self, made: Cells, title: str, minutes: float | None, wait: bool = False, number: str = "") -> None:
        """*number* is that of the request. The same one twice is one message. Without *minutes* it stays until the board sleeps."""
        key = f"message {number or uuid4().hex}"
        same = [thing for source in self.sources if isinstance(source, Shelf) for thing in source.like(made)]  # it is not there by itself soon after
        self._do(lambda state, now: core.send(core.was_there(state, same), Card(key, PERSON, title, "", made, Level.PERSON, now + WANTED, minutes), wait))

    def clear(self) -> None:
        """An empty board for a while. What waits is not thrown away."""

        def act(state: State, now: datetime) -> State:
            if state.shown is not None and state.shown.card.key.startswith(_CLEAR):
                return state
            for held in state.interrupted:  # two of them are not twice as long
                state = core.remove(state, held.card.key) if held.card.key.startswith(_CLEAR) else state
            card = Card(f"{_CLEAR}{uuid4().hex}", PERSON, "An empty board", "", EMPTY, Level.PERSON, now + WANTED, EMPTY_MINUTES)
            return core.send(state, card)

        self._do(act)

    def surprise(self) -> None:
        def act(state: State, now: datetime) -> State:
            self._wakes(state)
            after = core.surprise(state, now, [source for source in self.sources if source.key in self.fun])
            twice = state.why is Why.CALLED and state.shown is not None and state.shown.this_time < TWICE
            if _key(after) == _key(state) and not twice:
                raise Not("There is no surprise left. Try again later.")
            return after

        self._do(act)

    def look(self, key: str, wanted: str = "") -> None:
        """Somebody wants to see what a source has now, also if it is switched off. *wanted* is a card that comes later. Then it is this one and no
        other, or none."""
        source = self._source(key)
        later = self.next(self.state) if wanted else ()
        coming = next((one.card for one in later if one.card and (one.card.source, one.card.key) == (key, wanted)), None)
        if wanted and coming is None:
            raise Not("That is not there any more.")

        def act(state: State, now: datetime) -> State:
            self._wakes(state)
            try:
                card = source.offer(now, {}) if coming is None else _as_now(source, coming, now)
            except Exception as error:
                _log.warning("source %s: %s", key, named(error))
                raise Not(f"This does not work now: {source.name}") from error
            if card is None:
                raise Not(f"There is nothing to show now: {source.name}")
            return state if card.key == _key(state) else core.show(state, card)  # it hangs there, and for longer than a look

        self._do(act)

    def _wakes(self, state: State) -> None:
        """Nobody sees what goes up at night, and in the morning it would be over."""
        if not state.awake:
            until = f" until {clock_time(datetime.combine(state.at, self.quiet[1]))}" if self.quiet else ""
            raise Not(f"The board sleeps{until}.")

    def show(self, card: str) -> None:
        """What waits goes up now."""

        def act(state: State, now: datetime) -> State:
            self._wakes(state)
            return core.show_next(state, card)

        self._do(act)

    def remove(self, card: str) -> None:
        """It does not come again. If it is gone already there is nothing to do."""
        self._do(lambda state, now: core.remove(state, card))

    def empty(self, queue: str) -> None:
        """All that waits goes, if it is still what the person saw. *queue* stands for that."""

        def act(state: State, now: datetime) -> State:
            if queue != queue_of(state) and _waiting(state):
                raise Not("Something else waits now. Look again.")
            for card in _waiting(state):
                state = core.remove(state, card)
            return state

        self._do(act)

    def earlier(self, card: str, over: str) -> None:
        """One place forward in the line, past the card that the person saw there. If somebody was faster nothing moves."""

        def act(state: State, now: datetime) -> State:
            line = [held.card.key for held in state.line]
            return core.earlier(state, card) if (over, card) in pairwise(line) else state

        self._do(act)

    def set_quiet(self, was: Hours | None, now_is: Hours | None) -> None:
        with self._lock:
            if self.quiet != was:
                raise Not("Somebody else has just changed it. Look again.")
            self.store.tell(_QUIET, {"hours": told_hours(now_is)})
            self.quiet = now_is
            self.tick()

    def change(self, key: str, was: Setting, now_is: Setting) -> None:
        """*was* is what the person saw, so that two displays never undo each other."""
        with self._lock:
            source = self._source(key)
            if self.settings.get(source.key, Setting()) != was:
                raise Not("Somebody else has just changed it. Look again.")
            self.store.tell(f"{_SETTING}{source.key}", told_setting(now_is))
            self.settings = {**self.settings, source.key: now_is}
            self.tick()

    def no_school(self, on: bool, day: date | None = None) -> None:
        """Somebody says that there is no school today, or takes it back. It is over at midnight. *day* is the one on which it was asked.

        Who taps looks at the board. So what is true now goes up at once and over everything, whatever the settings of the card say.
        """
        school = self._school()
        if school is None:
            raise Not("This board knows no school.")

        def act(state: State, now: datetime) -> State:
            if day not in (None, now.date()):
                raise Not("It is another day now. Look again.")
            said = school.said(now.date())
            if on is (said is not None and said.on):  # two taps are one
                return state
            self.store.tell(_NO_SCHOOL, {"at": now.isoformat(), "on": on})
            self.house.no_school = NoSchool(now, on)
            for held in (state.shown, *state.interrupted):  # what was said before about today is not true any more, also while the board sleeps
                if held and held.card.source == school.key and school.day(held.card) == now.date():
                    state = core.remove(state, held.card.key)
            try:
                card = school.answer(now)
            except Unread:  # it comes by itself when somebody has read it
                card = None
            return core.show(state, card, SAID_MINUTES, card.fresh_until) if card else state

        self._do(act)

    def no_school_today(self) -> bool | None:
        """None if there is no card about the school."""
        school = self._school()
        if school is None:
            return None
        said = school.said(self.clock().date())
        return said is not None and said.on

    def _school(self) -> School | None:
        return next((source for source in self.sources if isinstance(source, School)), None)

    def put(self, thing: Thing, was: Thing | None) -> None:
        """Something for the shelf, or a new version of it. *was* is what the person saw there."""
        with self._lock:
            there = next((one for one in self.store.shelf() if one.key == thing.key), None)
            if there == thing:
                return  # a double tap
            if there != was:
                raise Not("Somebody else has just changed it. Look again.")
            self.store.put(thing, self.clock())

    def _source(self, key: str) -> Source:
        for source in self.sources:
            if source.key == key:
                return source
        raise Not("That is not there any more.")

    # What comes.

    def soon(self, one: Source, within: timedelta) -> bool:
        """Whether *one*, which stands for the source with its key, would have the next turn before this time is over."""
        with self._looking:
            with self._lock:
                state, now, settings, quiet = self.state, self.clock(), self.settings, self.quiet
            return core.soon(state, now + within, lambda at: _awake(quiet, at), self.sources, settings, one)

    def next(self, state: State) -> tuple[Next, ...]:
        return self.ahead(state)[0]

    def ahead(self, state: State) -> tuple[tuple[Next, ...], frozenset[str]]:
        """From this state on the next cards, and when each of those that wait goes up. It is the same calculation run forward, so it is
        what will be. Then the cards that wait and never go up, because their time is over before."""
        with self._looking:
            with self._lock:
                now, settings, quiet = self.clock(), self.settings, self.quiet
            mark = _mark(state), settings, quiet, self._known()
            if self._ahead and self._ahead[0] == mark:
                _, since, coming, gone = self._ahead
                if timedelta(0) <= now - since < (FRESH if coming and now < coming[0].at else DUE):
                    return coming, gone
            waiting = {held.card.key for held in (*state.interrupted, *state.line)}
            found, lost = list[Next](), set[str]()
            for later in core.ahead(state, now + FAR, lambda at: _awake(quiet, at), self.sources, settings):
                card = later.shown.card if later.shown and later.awake else None
                key = card.key if card else ""
                if len(found) < NEXT or key in waiting:
                    found.append(Next(later.at.astimezone(now.tzinfo), card, later.awake, card is not None and later.why is Why.BACK))
                still = waiting & {held.card.key for held in (*later.interrupted, *later.line)}
                lost |= waiting - still - {key}
                waiting = still
                if len(found) >= NEXT and not waiting:
                    break
            self._ahead = mark, now, tuple(found), frozenset(lost)
            return self._ahead[2], self._ahead[3]

    def _known(self) -> tuple[object, ...]:
        """What the sources know of. If somebody has read the same weather again that is nothing new."""
        house = self.house
        weather = house.weather and replace(house.weather, at=NEVER)
        return weather, house.calendars, house.school, house.menus, house.unread, house.no_school, self.store.shelf()

    def at_once(self, card: Card) -> bool:
        """Whether one can `look` at this card now. What is about another day or another hour comes only then."""
        try:
            return self.state.awake and _as_now(self._source(card.source), card, self.clock()) is not None
        except Exception:  # noqa: BLE001 - one source must not stop the board
            return False

    def again(self, one: Next) -> bool:
        """Something with this name has hung there today. Of the clock everybody knows that."""
        card = one.card
        return card is not None and card.level is not Level.CLOCK and one.at.date() == self._today and (card.source, card.title) in self._were

    def _hung_today(self, now: datetime) -> frozenset[tuple[str, str]]:
        try:
            hung = self.store.hung(OWN, datetime.combine(now.date(), time(), now.tzinfo), now + SAVE)
        except Not:
            return frozenset()
        return frozenset((one.source, one.title) for one in hung if one.at.astimezone(now.tzinfo).date() == now.date())


# As they are kept and sent.


def setting(told: Mapping[str, Any]) -> Setting:
    """An error if it makes no sense."""
    on, minutes, rest = told["on"], told["minutes"], told["rest"]
    if type(on) is not bool or any(type(value) not in (int, float) for value in (rest, *([] if minutes is None else [minutes]))):
        raise ValueError("on is yes or no, and the times are minutes")
    if not 0 <= rest <= 24 * 60 or (minutes is not None and not 1 <= minutes <= 24 * 60):
        raise ValueError("no time is longer than a day")
    return Setting(on, minutes, timedelta(minutes=rest), hours(told["hours"]))


def told_setting(one: Setting) -> dict[str, Any]:
    return {"on": one.on, "minutes": one.minutes, "rest": one.rest / timedelta(minutes=1), "hours": told_hours(one.hours)}


def hours(told: Sequence[str] | None) -> Hours | None:
    if told is None:
        return None
    start, end = (minute(time.fromisoformat(at)) for at in told)
    return start, end


def minute(at: time) -> time:
    if at.tzinfo is not None:
        raise ValueError("it is always the time of this house")
    return at.replace(second=0, microsecond=0)


def told_hours(one: Hours | None) -> list[str] | None:
    return None if one is None else [f"{at:%H:%M}" for at in one]


def _awake(quiet: Hours | None, now: datetime) -> bool:
    return quiet is None or not Setting(hours=quiet).allows(now, None)


def _as_now(source: Source, card: Card, now: datetime) -> Card | None:
    """A card that comes later as it is at this moment. None if there is no such thing now."""
    drawn = source.draw(card, now, timedelta(0))
    return None if drawn is None or drawn == EMPTY else replace(card, cells=drawn)


def _waiting(state: State) -> list[str]:
    """The cards that wait. While the board sleeps that is also the one that goes on in the morning."""
    first = () if state.awake or state.shown is None else (state.shown,)
    return [held.card.key for held in (*first, *state.interrupted, *state.line)]


def queue_of(state: State) -> str:
    """Another one when something else waits."""
    return sha256("\n".join(sorted(_waiting(state))).encode()).hexdigest()[:24]


def _key(state: State) -> str:
    return state.shown.card.key if state.shown else ""


def _mark(state: State) -> tuple[object, ...]:
    """All that is not only time that goes by."""
    held = [[held.card.key for held in some] for some in (state.interrupted, state.line)]
    return _key(state), state.why, state.awake, held, state.done, state.last
