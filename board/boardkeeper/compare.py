"""A day of both programs side by side: what the old one showed, what this one would have shown, and what of that a family would notice.

``python -m boardkeeper.compare 2026-01-05`` reads the file of the program that runs. It needs no key and changes nothing. What it says has
the words of the house in it, so it is for the people who live there.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from itertools import groupby
from os import environ
from pathlib import Path
from zoneinfo import ZoneInfo

from boardkeeper.core import Why
from boardkeeper.flaps import read as rows
from boardkeeper.keeper import OWN
from boardkeeper.old_board import OLD
from boardkeeper.plan import read
from boardkeeper.said import Said, events, in_full, same
from boardkeeper.store import AWAY, Hung, Past

#: What the sources of both are called here. The name of a source goes as far as its first space or, in the old program, begins like this.
NAMES = {
    "clock": "Clock", "weather": "Weather", "agenda": "Calendar", "today": "Calendar", "reminder": "Calendar", "birthday": "Birthday",
    "sleeps": "Sleeps until", "school": "School day", "quote": "Quote", "riddle": "Riddle", "drawings": "Pictures", "messages": "Saved messages",
    "ai message": "AI messages", "ai picture": "AI pictures",
    "calendar_clock": "Clock", "weather_schedule": "Weather", "calendar_summary": "Calendar", "messages_from_library": "Saved messages",
    "art_from_library": "Pictures", "art_generated_by_ai": "AI pictures", "message_generated_by_ai": "AI messages",
}  # fmt: skip
SENT, ASLEEP, NOTHING, GONE = "Somebody sent it", "The board sleeps", "Nothing", "Nobody knows"
#: The old program says this of a board on which nothing of its own hangs.
_NOBODY = "external"
#: The two may differ by so much, and nobody would notice.
CLOSE = timedelta(minutes=15)
#: Who sees an event in the last so many minutes before it is reminded of it.
BEFORE = timedelta(minutes=30)
#: Weather is for its part of the day.
PART = timedelta(minutes=90)
#: What looks the same for so long is a picture on the wall and no board. The clock is never the same.
STALE = timedelta(hours=2)


@dataclass(frozen=True)
class Piece:
    """Something that hung there from *start* to *end*. These are in UTC, because in the night in which the clocks go back an hour comes twice."""

    start: datetime
    end: datetime
    name: str
    hung: Hung

    @property
    def long(self) -> timedelta:
        return self.end - self.start

    @property
    def text(self) -> str:
        """The words on the board. A picture has a title only."""
        said = ["".join(" " if sign.islower() else sign for sign in row).split() for row in rows(self.hung.cells)]
        return " / ".join(" ".join(row) for row in said if row) if any(word.isalpha() for row in said for word in row) else self.hung.title

    @property
    def there(self) -> bool:
        return self.name not in (ASLEEP, NOTHING, GONE)


@dataclass(frozen=True)
class Told:
    """An event and the piece that told of it."""

    said: Said
    piece: Piece


def pieces(hung: Sequence[Hung], start: datetime, end: datetime) -> list[Piece]:
    """One after the other."""
    ends = [*[after.at for after in hung[1:]], end]
    return [
        Piece(max(one.at, start).astimezone(UTC), after.astimezone(UTC), _name(one), one)
        for one, after in zip(hung, ends, strict=True) if after > start]  # fmt: skip


def _name(one: Hung) -> str:
    if one.card == "":
        return {Why.ASLEEP: ASLEEP, AWAY: GONE}.get(one.why, NOTHING)
    first = one.source.partition(" ")[0]
    known = NAMES.get(one.source) or NAMES.get(first) or next((name for begin, name in NAMES.items() if "_" in begin and first.startswith(begin)), SENT)
    return NOTHING if first == _NOBODY else known


def compare(old: Sequence[Hung], new: Sequence[Hung], start: datetime, end: datetime, zone: ZoneInfo) -> str:
    """In words. Only the time in which both were there counts."""
    if not old or not new or (start := max(start, old[0].at, new[0].at)) >= end:
        return f"{start.astimezone(zone):%A, %d %B %Y}: there is nothing of both to lay side by side."
    return "\n".join(_Day(pieces(old, start, end), pieces(new, start, end), start.astimezone(UTC), end.astimezone(UTC), zone).told())


class _Day:
    def __init__(self, old: list[Piece], new: list[Piece], start: datetime, end: datetime, zone: ZoneInfo) -> None:
        self.start, self.end, self.zone, self.today = start, end, zone, start.astimezone(zone).date()
        self.both = ("the old one", old), ("this one", new)
        self.events = tuple(self._events(ours) for _, ours in self.both)

    def told(self) -> Iterator[str]:
        notes = [*self._told_by_one(), *self._another_hour(), *self._reminded_by_one(), *self._others()] or ["Nothing."]
        yield from (f"{self.start.astimezone(self.zone):%A, %d %B %Y}, {self._clock(self.start)} to {self._clock(self.end)}", "", "What a family would notice")
        yield from (f"- {note}" for note in notes)
        yield from ("", *self._weather(), "", *self._table(), "", *self._side_by_side())

    # The events of the calendar.

    def _events(self, ours: list[Piece]) -> list[Told]:
        """What was over before this day is of no use any more."""
        return [Told(said, piece) for piece in ours for said in events(piece.hung, self.zone) if said.day is None or said.day >= self.today]

    def _told_by_one(self) -> Iterator[str]:
        """What hung there already when the day began was a matter of the day before."""
        for (whose, _), ours, theirs, (other_one, there) in zip(self.both, self.events, self.events[::-1], self.both[::-1], strict=True):
            alone, later = list[tuple[Said, list[str], bool]](), list[str]()
            for one in ours:
                if one.said.own and one.piece.hung.at >= self.start and not _known(one.said, ours, theirs):
                    said, times, sure = one.said, [self._clock(one.piece.start)], not _unknown(there, one.piece.start, one.piece.start)
                    for place, (other, before, sure_before) in enumerate(alone):
                        if found := in_full(other, said):
                            alone[place] = found, before + times, sure or sure_before
                            break
                    else:
                        alone.append((said, times, sure))
            for said, times, sure in alone:
                doubt = "" if sure else f", but nobody knows what {other_one} showed then"
                if said.day and said.day > self.today + timedelta(days=1):
                    later.append(self._event(said) + doubt)
                else:
                    yield f"Only {whose} told of this: {self._event(said)}. It hung there at {', '.join(times)}{doubt}"
            if later:
                yield f"Only {whose} told of what comes after tomorrow: {'; '.join(later)}"

    def _another_hour(self) -> Iterator[str]:
        old, new = self.events
        for one in _once(told.said for told in old if told.said.at):
            hours = _hours(one, new)
            if not {None, one.at} & hours and _known(one, old, new):
                yield f"Another hour: {self._event(one)} in the old one, and {' and '.join(f'{at:%H:%M}' for at in sorted(filter(None, hours)))} in this one"

    def _reminded_by_one(self) -> Iterator[str]:
        """Only of what both have told, for the other events were named above."""
        for (whose, _), ours, theirs, (_, those) in zip(self.both, self.events, self.events[::-1], self.both[::-1], strict=True):
            for one in _once(told.said for told in ours if told.said.at and told.said.own):
                there = [other for other in theirs if same(one, other.said)]
                if one.day is None or one.at is None or not any(other.said.at in (None, one.at) for other in there):
                    continue
                at = datetime.combine(one.day, one.at, self.zone).astimezone(UTC)

                def reminds(told: Told, at: datetime = at) -> bool:
                    return told.piece.start <= at and told.piece.end > at - BEFORE

                mine = [told for told in ours if same(one, told.said) and reminds(told)]
                if self.start <= at - BEFORE and at <= self.end and mine and not any(map(reminds, there)) and not _unknown(those, at - BEFORE, at):
                    yield f"Only {whose} told of this in the last half hour before it: {self._event(one)}. It hung there at {self._clock(mine[0].piece.start)}"

    def _event(self, said: Said) -> str:
        away = (said.day - self.today).days if said.day else None
        day = {None: "", 0: ", today", 1: ", tomorrow"}.get(away, f", {said.day:%A %d %B}" if said.day else "")
        return f"{said.text}{day}{f' at {said.at:%H:%M}' if said.at else ''}"

    # All else.

    def _others(self) -> Iterator[str]:
        (_, old), (_, new) = self.both
        for (whose, ours), theirs in zip(self.both, (new, old), strict=True):
            cards = [piece for piece in ours if piece.name == "School day"]
            for text in dict.fromkeys(piece.text for piece in cards):
                yield f"Only {whose} has the school card: {self._clock(next(piece.start for piece in cards if piece.text == text))}, {text}"
            for piece in ours:
                near = piece.start - PART, piece.end + PART
                if piece.name == "Weather" and not _unknown(theirs, *near) and not any(other.name == "Weather" and other.start < near[1] and other.end > near[0] for other in theirs):
                    yield f"Only {whose} had weather at this time: {self._line(piece)}"
        for piece in old:
            if piece.name == SENT:
                yield f"Somebody sent this to the old one, and this one cannot know it: {self._line(piece)}"
        for whose, ours in self.both:
            for _, group in groupby(ours, key=lambda piece: (piece.there, piece.name == "Clock", piece.hung.cells)):
                alike = [*group]
                long = alike[-1].end - alike[0].start
                if alike[0].there and alike[0].name != "Clock" and long >= STALE * sum(piece.hung.turns for piece in alike) / len(alike):
                    yield f"The same for a long time on {whose}: {self._line(alike[0], long)}"
            for piece in ours:
                if piece.name == NOTHING and piece.long >= CLOSE:
                    yield f"An empty board on {whose}: {self._clock(piece.start)}, {_long(piece.long)}"
                if piece.name == GONE:
                    yield f"Nobody knows what hung on {whose}: {self._clock(piece.start)}, {_long(piece.long)}"
        yield from self._nights()

    def _nights(self) -> Iterator[str]:
        nights = [[(piece.start, piece.end) for piece in ours if piece.name == ASLEEP] for _, ours in self.both]
        if len(nights[0]) != len(nights[1]) or any(abs(a - b) > CLOSE for one, other in zip(*nights, strict=True) for a, b in zip(one, other, strict=True)):
            yield "They do not sleep at the same time: " + " and ".join(
                f"{whose} {', '.join(f'{self._clock(start)} to {self._clock(end)}' for start, end in night) or 'never'}"
                for (whose, _), night in zip(self.both, nights, strict=True))  # fmt: skip

    def _weather(self) -> Iterator[str]:
        """Only a person can say whether both say the same."""
        yield "The weather of both"
        found = sorted((piece.start, whose, piece) for whose, ours in self.both for piece in ours if piece.name == "Weather")
        yield from [f"{self._clock(at)}  {whose:<12} {piece.text}" for at, whose, piece in found] or ["None."]

    def _table(self) -> Iterator[str]:
        ours = [ours for _, ours in self.both]
        yield f"{'How the time was spent':<34}{'the old one':>14}{'this one':>14}"
        spent = [Counter[str](), Counter[str]()]
        for times, pieces_ in zip(spent, ours, strict=True):
            for piece in pieces_:
                times[piece.name] += round(piece.long.total_seconds())
        for name in sorted({*spent[0], *spent[1]}, key=lambda name: (-spent[1][name], name)):
            yield f"{name:<34}" + "".join(f"{_long(timedelta(seconds=times[name])):>14}" for times in spent)
        yield f"{'Cards that went up':<34}" + "".join(f"{sum(piece.there for piece in one):>14}" for one in ours)
        yield f"{'How often the flaps turned':<34}" + "".join(f"{sum(piece.hung.turns for piece in one if piece.there):>14}" for one in ours)
        yield f"{'The most cards in an hour':<34}" + "".join(f"{_most(one):>14}" for one in ours)

    def _side_by_side(self) -> Iterator[str]:
        """Each time at which one of them changes."""
        yield f"{'':<7}{'The old one':<52}This one"
        for at in sorted({piece.start.replace(second=0, microsecond=0) for _, ours in self.both for piece in ours}):
            cells = list[str]()
            for _, ours in self.both:
                starts = [piece for piece in ours if at <= piece.start < at + timedelta(minutes=1)]
                cells.append(_short(starts[-1]) if starts else "|")
            yield f"{self._clock(at)}  {cells[0]:<52}{cells[1]}".rstrip()

    def _clock(self, at: datetime) -> str:
        return f"{at.astimezone(self.zone):%H:%M}"

    def _line(self, piece: Piece, long: timedelta | None = None) -> str:
        why = f" ({piece.hung.why})" if piece.hung.why else ""
        return f"{self._clock(piece.start)}, {_long(long or piece.long)}, {piece.name}: {piece.text}{why}"


def _hours(one: Said, told: list[Told]) -> set[time | None]:
    return {other.said.at for other in told if same(one, other.said)}


def _known(one: Said, ours: list[Told], theirs: list[Told]) -> bool:
    """Have the others told of it, if only with another hour? What is there twice on a day is known twice in ours, and theirs is the other one."""
    hours = _hours(one, theirs)
    return bool(hours) and (not hours.isdisjoint({None, one.at}) or one.at is None or not hours <= _hours(one, ours))


def _unknown(pieces: list[Piece], start: datetime, end: datetime) -> bool:
    """Does nobody know what hung there at some time from *start* to *end*?"""
    return any(piece.name == GONE and piece.start <= end and piece.end > start for piece in pieces)


def _once(said: Iterator[Said]) -> list[Said]:
    return [*{(one.words, one.day, one.at): one for one in said}.values()]


def _most(ours: list[Piece]) -> int:
    ups = [piece.start for piece in ours if piece.there]
    return max((sum(start <= other < start + timedelta(hours=1) for other in ups) for start in ups), default=0)


def _short(piece: Piece) -> str:
    text = f"{piece.name}: {piece.text}" if piece.there else piece.name
    return text if len(text) <= 50 else f"{text[:47]}..."


def _long(time: timedelta) -> str:
    hours, minutes = divmod(round(time.total_seconds() / 60), 60)
    return f"{hours} h {minutes:02}" if hours else f"{minutes} min"


def main() -> None:
    zone, past = read(Path(environ["BOARD_PLAN"]).read_text()).zone, Past(environ["BOARD_FILE"])
    now = datetime.now(zone)
    for day in sys.argv[1:] or [now.date().isoformat()]:
        start = datetime.combine(datetime.fromisoformat(day).date(), time(), zone)
        end = min(datetime.combine(start.date() + timedelta(days=1), time(), zone), now)
        print(compare(past.hung(OLD, start, end), past.hung(OWN, start, end), start, end, zone), end="\n\n")


if __name__ == "__main__":
    main()
