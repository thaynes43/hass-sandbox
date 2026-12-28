"""Of the calendars: what comes in the next days, what belongs to this day, and a reminder when something starts soon."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from boardkeeper.card import BETWEEN, Card, Level, Seen
from boardkeeper.flaps import COLUMNS, ROWS, Cells, DoesNotFit, plain, table, words, wrap
from boardkeeper.house import Event, House
from boardkeeper.sources.birthday import birthday

#: So long after its start an event is still named.
STARTED = timedelta(minutes=15)


class Agenda:
    """The next events, as many as fit. It takes turns."""

    def __init__(self, house: House, calendar: str, name: str, ahead: timedelta = timedelta(days=7)) -> None:
        self.house, self.calendar, self.name, self.ahead = house, calendar, name, ahead
        self.key = f"agenda {calendar}"

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        cells = self._face(now)
        if cells is None:
            return None
        return Card(f"{self.key} {now:%Y-%m-%d %H}", self.key, f"{self.name}: what comes", "From the calendar", cells, Level.TURN, now + timedelta(hours=12), 30)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return self._face(now)

    def _face(self, now: datetime) -> Cells | None:
        events = [event for event in _ahead(self.house, self.calendar, now) if event.start <= now + self.ahead]
        if all(event.all_day and event.start <= now for event in events):
            return None  # that is told by Today
        return _one(events[0], now) if len(events) == 1 else _table(events, now)


class Today:
    """What belongs to the whole day. Shown once, on the day. A birthday has a source of its own."""

    def __init__(self, house: House, calendar: str, name: str, hours: tuple[time, time] = (time(7), time(20))) -> None:
        self.house, self.calendar, self.hours = house, calendar, hours
        # Beside the other sources of the same calendar, for whoever turns one of them off.
        self.key, self.name = f"today {calendar}", f"{name}: today"

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        start, end = self.hours
        cells = self._face(now)
        if cells is None or not start <= now.time() < end:
            return None
        until = datetime.combine(now.date(), end, now.tzinfo)
        return Card(f"{self.key} {now:%Y-%m-%d}", self.key, BETWEEN.join(self._titles(now)), "The whole day", cells, Level.ITS_TIME, until, 60)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        drawn = self._face(now)
        return drawn if card.key.endswith(f"{now:%Y-%m-%d}") else None  # another day has other things

    def _titles(self, now: datetime) -> list[str]:
        whole = [event.title or "Something" for event in _ahead(self.house, self.calendar, now) if event.all_day and event.start <= now]
        return list(dict.fromkeys(title for title in whole if not birthday(title)))

    def _face(self, now: datetime) -> Cells | None:
        titles = self._titles(now)
        return _fitting("Today\n\n", titles, "") if titles else None


class Reminder:
    """Something starts within the next half hour, and once more ten minutes before. Each time over all else, for five minutes. What starts
    together is one card, whatever calendars it is in."""

    key, name = "reminder", "Reminders"

    def __init__(self, house: House, *calendars: str, before: tuple[timedelta, ...] = (timedelta(minutes=30), timedelta(minutes=10))) -> None:
        #: *before* begins with the longest.
        self.house, self.calendars, self.before = house, calendars, before

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        for key, (start, titles) in self._soon(now).items():
            if key not in seen:
                title, about = BETWEEN.join(titles), f"At {clock_time(start.astimezone(now.tzinfo))}"
                return Card(key, self.key, title, about, _starts(titles, start, now), Level.REMINDER, start, 5)
        return None

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        if found := self._soon(now).get(card.key):
            return _starts(found[1], found[0], now)
        self.house.needs(*self.calendars)  # perhaps it is in one that nobody has read yet
        return None

    def _soon(self, now: datetime) -> dict[str, tuple[datetime, list[str]]]:
        """When it starts, and the titles. A calendar that nobody has read yet keeps no other one back."""
        read = [calendar for calendar in self.calendars if calendar not in self.house.unread]
        if not read:
            self.house.needs(*self.calendars)
        together: dict[datetime, dict[str, None]] = {}  # the same title is told once, also if it is in two calendars
        for event in sorted({event for calendar in read for event in _ahead(self.house, calendar, now)}, key=lambda event: (event.start, event.title)):
            if not event.all_day and now < event.start <= now + self.before[0]:
                together.setdefault(event.start, {})[event.title or "Something"] = None
        soon = {}
        for start, titles in together.items():
            before = min(before for before in self.before if start - now <= before)
            soon[f"{self.key} {before // timedelta(minutes=1)} {start.isoformat()} {', '.join(titles)}"] = start, list(titles)
        return soon


def _ahead(house: House, calendar: str, now: datetime) -> list[Event]:
    """What has not begun yet, or only just, and what belongs to the whole day. The next one first."""
    house.needs(calendar)
    events = [event for event in house.calendars.get(calendar, ()) if now < (event.end if event.all_day else event.start + STARTED)]
    return sorted(dict.fromkeys(events), key=lambda event: (event.start, event.title))


def _starts(titles: list[str], start: datetime, now: datetime) -> Cells:
    minutes = -int((now - start).total_seconds() // 60)
    return _fitting("", titles, f"\n\nat {clock_time(start.astimezone(now.tzinfo))}\nin {minutes} min", "o")


def _one(event: Event, now: datetime) -> Cells:
    local = event.start.astimezone(now.tzinfo)
    when = day_name(local.date(), now.date()) + ("" if event.all_day else f" at {clock_time(local)}")
    return _fitting("", [event.title], f"\n\n{when}\n{_until(event.start, now)}".rstrip())


def _table(events: list[Event], now: datetime) -> Cells:
    """A line for each day, and under it a line for each event, or two for a long title. What does not fit is counted."""
    times = {event: "" if event.all_day else f"{clock_time(event.start.astimezone(now.tzinfo), short=True)} " for event in events[: ROWS - 1]}
    wide = max(map(len, times.values()))
    if any(len(_line(event.title)) >= COLUMNS - (wide if when else 0) for event, when in times.items()):
        wide = 0  # no columns, the words need the room
    rows, day, told = list[str](), None, 0
    for event, when in times.items():
        date = max(event.start.astimezone(now.tzinfo).date(), now.date())
        head, left = [] if date == day else [day_name(date, now.date())], f" {when:<{wide}}" if when else " "
        room = ROWS - (told + 1 < len(events)) - len(rows)  # the last line says how many more there are
        lines = [*head, *in_two(left, event.title)]
        if len(lines) > room:  # rather a title made shorter than an empty line
            lines = [*head, left + short(event.title, COLUMNS - len(left))]
        if len(lines) > room:
            break
        rows += lines
        day, told = date, told + 1
    if more := events[told:]:
        rows.append(_more(sum(max(event.start.astimezone(now.tzinfo).date(), now.date()) == day for event in more), len(more)))
    return table(rows)


def _more(that_day: int, all_of_them: int) -> str:
    """It stands under a day, so nobody may think that all of them are on it."""
    later = all_of_them - that_day
    return f" +{that_day} more, +{later} later" if that_day and later else f" +{all_of_them} on later days" if later else f" +{all_of_them} more"


def _fitting(before: str, titles: list[str], after: str, frame: str = "") -> Cells:
    """The titles in full if they fit, rather without the empty lines than cut. If not, each loses its last words, as many as it must."""
    for width in (99, 40, 30, 20, 12):
        text = before + "\n".join(short(title, width) for title in titles) + after
        for lines in (text, text.replace("\n\n", "\n")):
            try:
                return words(lines, frame)
            except DoesNotFit:
                continue
    return words(f"{before}{len(titles)} events{after}", frame)


def in_two(left: str, title: str) -> list[str]:
    """A long title goes on in a second line. Only one that is too long for both is cut."""
    title, room = _line(title), COLUMNS - len(left)
    if len(title) <= room or (not left.strip() and " " not in title[: room + 1]):
        return [left + short(title, room)]
    end = max(title.rfind(" ", 0, room + 1), 0)
    return [left + title[:end], "  " + short(title[end:].strip(), COLUMNS - 2)]


def two_lines(title: str) -> list[str]:
    """Words for the middle of the board, in one line or two. If they are too long the last ones go."""
    for width in (99, 40, 30):
        try:
            if len(lines := wrap(short(title, width))) <= 2:
                return lines
        except DoesNotFit:
            continue
    return [short(title, 20)]


def _line(title: str) -> str:
    """What somebody wrote, in one line."""
    return " ".join(plain(title).split()) or "Something"


def short(title: str, width: int) -> str:
    """Whole words only, and two dots say that there was more."""
    title = _line(title)
    if len(title) <= width:
        return title
    start = title[: width - 1].rsplit(" ", 1)[0] if " " in title[: width - 1] else title[: width - 2]
    return (start.rstrip(" ,.-&(:;") or title[: width - 2]) + ".."


def day_name(day: date, today: date) -> str:
    away = (day - today).days
    return "Today" if not away else "Tomorrow" if away == 1 else f"{day:%A}" if 0 < away < 7 else f"{day:%a %b} {day.day}"


def clock_time(at: datetime, short: bool = False) -> str:
    return f"{at:%I}".lstrip("0") + (f":{at:%M}" if at.minute or not short else "") + ("" if short else " ") + f"{at:%p}"


def _until(start: datetime, now: datetime) -> str:
    """In round numbers, and minutes rather a little too early than too late. Tomorrow needs no more words."""
    minutes, days = (start - now).total_seconds() / 60, (start.astimezone(now.tzinfo).date() - now.date()).days
    if days:
        return f"in {days} days" if days > 1 else ""
    if minutes >= 120:
        return f"in {round(minutes / 60)} hours"
    return f"in {int(minutes // 5) * 5} min" if minutes >= 5 else "in a moment" if minutes > 0 else "now"
