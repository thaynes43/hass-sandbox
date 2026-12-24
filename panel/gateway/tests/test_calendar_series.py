"""Repeating events against a made-up calendar that follows their rules as Home Assistant does."""
from __future__ import annotations

import asyncio
import itertools
import json
import random
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from panel_gateway import calendar_actions, calendar_rules
from panel_gateway.calendar_feed import HOME_ZONE, CalendarFetchError
from panel_gateway.room_power import item_key
from panel_gateway.upstream import UpstreamError
from tests.test_calendar_actions import (
    MONTH,
    TARGET,
    Context,
    Skipping,
    form_of,
)

OTHER = "calendar.maintenance"
GOOGLE, LOCAL = 3, 7
BLANK = {"title": "", "location": "", "notes": "", "start": "2026-03-10", "end": "2026-03-11"}
ONE = timedelta(days=1)


class Calendar(Context):
    """Daily and weekly rules, single dates that were changed or deleted, and Home Assistant's three commands."""

    def __init__(self, flags: int = GOOGLE) -> None:
        super().__init__(flags=flags)
        self.entity_ids = self.desired = self.subscribed = frozenset({TARGET, OTHER})
        self.states[OTHER] = "off"
        self.attributes[OTHER] = {"supported_features": LOCAL}
        self.kept: dict[str, dict[str, dict[str, Any]]] = {TARGET: {}, OTHER: {}}
        self.hidden: set[str] = set()
        self.refuse: set[str] = set()
        self.reads: list[tuple[str, str]] = []
        self.ids = itertools.count(1)
        self.google = flags == GOOGLE
        self.drops = False  # dates that were changed on their own, with the later ones of an ended series

    def add(self, uid: str, start: str, end: str, title: str = "Swim class", rule: str = "", target: str = TARGET, **more: str) -> None:
        self.kept[target][uid] = {"start": start, "end": end, "summary": title, "rrule": rule, "gone": set(), "own": {}, **more}

    @staticmethod
    def _at(event: dict[str, Any], day: date) -> datetime:
        """The start on that day. A clock time stays the same over a clock change."""
        return datetime.fromisoformat(f"{day}{event['start'][10:16] or 'T00:00'}").replace(tzinfo=HOME_ZONE)

    def _name(self, uid: str, event: dict[str, Any], day: date, target: str) -> str:
        """The ID of one date, as each of the two libraries writes it."""
        if "T" not in event["start"]:
            return f"{uid}_{day:%Y%m%d}" if self.google and target == TARGET else f"{day:%Y%m%d}"
        at = self._at(event, day)
        return f"{uid}_{at.astimezone(UTC):%Y%m%dT%H%M%SZ}" if self.google and target == TARGET else f"{at:%Y%m%dT%H%M%S}"

    def _days(self, event: dict[str, Any], last: date) -> list[date]:
        first = date.fromisoformat(event["start"][:10])
        if not event["rrule"]:
            return [first]
        parts = dict(part.split("=") for part in event["rrule"].split(";"))
        every, names = int(parts.get("INTERVAL", 1)), parts.get("BYDAY", calendar_rules.weekday(first)).split(",")
        if until := parts.get("UNTIL"):
            # The real libraries fail every later read of the calendar when the end has the wrong form.
            assert until.endswith("Z") == ("T" in event["start"])
            end = datetime.fromisoformat(until)
            last = min(last, end.astimezone(HOME_ZONE).date() if end.tzinfo else end.date())
            if end.tzinfo and self._at(event, last) > end:
                last -= ONE
        days, week = [], first - ONE * first.weekday()
        for day in (first + ONE * n for n in range((last - first).days + 1)):
            if parts["FREQ"] == "DAILY":
                fits = (day - first).days % every == 0
            else:
                fits = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")[day.weekday()] in names and (day - week).days // 7 % every == 0
            if fits:
                days.append(day)
        return days[:int(parts.get("COUNT", 9999))]

    def rows(self, target: str = TARGET, last: date = date(2027, 1, 1)) -> list[dict[str, Any]]:
        rows = []
        for uid, event in self.kept[target].items():
            first = date.fromisoformat(event["start"][:10])
            # A date that was changed on its own outlives the end of its series.
            own = {day for name in event["own"] if (day := date.fromisoformat(name)) <= last}
            for day in sorted({*self._days(event, last), *own}):
                if (name := f"{day:%Y%m%d}") in event["gone"]:
                    continue
                row = {"uid": uid, **{key: event.get(key, "") for key in ("summary", "location", "description")}}
                for key in ("start", "end"):
                    moved = date.fromisoformat(event[key][:10]) + (day - first)
                    row[key] = str(moved) if len(event[key]) == 10 else datetime.fromisoformat(f"{moved}T{event[key][11:16]}").replace(tzinfo=HOME_ZONE).isoformat()
                if event["rrule"]:
                    # Home Assistant names a rule only when no second line stands beside it.
                    rule = None if event.get("beside") else event["rrule"]
                    row |= {"recurrence_id": self._name(uid, event, day, target), "rrule": rule, **event["own"].get(name, {})}
                rows.append(row)
        return rows

    def dates(self, title: str, target: str = TARGET, last: date = date(2027, 1, 1)) -> list[str]:
        return sorted(row["start"][:10] for row in self.rows(target, last) if row["summary"] == title)

    async def fetch(self, entity_id: str, start: str, end: str) -> bytes:
        self.reads.append((start[:10], end[:10]))
        rows = [row for row in self.rows(entity_id, date(2028, 6, 1)) if row["start"][:10] < end[:10] and row["end"] > start[:10] and row["uid"] not in self.hidden]
        return json.dumps([
            {**row, **{key: {"dateTime" if "T" in row[key] else "date": row[key]} for key in ("start", "end")}} for row in rows
        ]).encode()

    async def _request(self, conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        kind = message["type"]
        self.calls.append((kind, message))
        failed = {"type": "result", "success": False, "error": {"code": "failed", "message": "private"}}
        if kind in self.refuse:
            return failed
        if (asked := message.get("recurrence_id")) and asked not in {row.get("recurrence_id") for row in self.rows(message["entity_id"], date(2030, 1, 1))}:
            return failed
        self._local(message.get("event") or message.get("service_data") or {})
        if kind == "call_service":
            data, target = message["service_data"], message["target"]["entity_id"]
            start, end = (next(value for key, value in data.items() if key.startswith(edge)) for edge in ("start_", "end_"))
            self.add(f"new-{next(self.ids)}", start, end, data["summary"], target=target, location=data["location"], description=data["description"])
        elif kind == "calendar/event/create":
            data = message["event"]
            self.add(f"new-{next(self.ids)}", data["dtstart"], data["dtend"], data["summary"], data["rrule"], message["entity_id"],
                     location=data["location"], description=data["description"])
        else:
            self._change(message)
        if not self.acks:
            self.hidden |= {uid for uid in self.kept[TARGET] if uid.startswith("new-")}
            raise UpstreamError("timeout")
        return {"type": "result", "success": True, "result": {"context": {"id": "ack"}} if kind == "call_service" else None}

    @staticmethod
    def _local(data: dict[str, Any]) -> None:
        """Home Assistant wants one offset for both times, then turns them into its own."""
        times = {key: datetime.fromisoformat(data[key]) for key in data if key in ("dtstart", "dtend", "start_date_time", "end_date_time") and "T" in data[key]}
        assert len({at.utcoffset() for at in times.values()}) < 2, "Expected all values to have the same timezone"
        data.update({key: at.astimezone(HOME_ZONE).isoformat() for key, at in times.items()})

    def _change(self, message: dict[str, Any]) -> None:
        events, uid = self.kept[message["entity_id"]], message["uid"]
        event, asked = events[uid], message.get("recurrence_id")
        days = {*self._days(event, date(2030, 1, 1)), *map(date.fromisoformat, event["own"])}
        day = next((day for day in days if self._name(uid, event, day, message["entity_id"]) == asked), None)
        assert (day is None) == (asked is None)
        name = f"{day:%Y%m%d}" if day else None
        if message["type"] == "calendar/event/update":
            data = message["event"]
            new = {"start": data["dtstart"], "end": data["dtend"], **{key: data[key] for key in ("summary", "location", "description")}}
            if name:
                event["own"][name] = {**new, "rrule": None}
            else:
                event.update(new)
        elif name is None:
            del events[uid]
        elif message.get("recurrence_range") != "THISANDFUTURE":
            event["gone"].add(name)
        else:
            # The libraries put the end there without a look at the old one, and leave dates of their own.
            assert day is not None
            if day <= date.fromisoformat(event["start"][:10]) and not event["own"]:
                del events[uid]
                return
            timed, last = "T" in event["start"], day - ONE
            rule = calendar_rules.read(event["rrule"])
            assert rule is not None
            text = replace(rule, until=last, count=None).text(timed=timed)
            if timed and self.google and message["entity_id"] == TARGET:
                # gcal_sync: 24 hours before this date, in UTC.
                text = re.sub(r"UNTIL=\w+", f"UNTIL={self._at(event, day).astimezone(UTC) - ONE:%Y%m%dT%H%M%SZ}", text)
            event["rrule"] = text
            if self.drops:
                event["gone"] |= {name for name in event["own"] if name >= f"{day:%Y%m%d}"}

    def ask(self, op: str, day: str = "", *, of: str = "Swim class", scope: str = "one", into: list[str] | None = None, **changes: Any) -> dict[str, Any]:
        """What the display would send for the event on that day in this month."""
        body: dict[str, Any] = {"op": op}
        if day:
            events = self.run(op="read", **MONTH)["calendars"][0]["events"]
            event = next(event for event in events if event["start"][:10] == day and event["title"] == of)
            body |= {"source": "family", **MONTH, "revision": event["revision"]}
        else:
            event = BLANK
        self.calls.clear()
        self.reads.clear()
        if op == "delete":
            return {**body, "scope": scope, "confirm": True}
        body["form"] = form_of(event, **changes)
        if op == "edit":
            body["scope"] = scope
        if into or op == "create":
            body["into"] = into or ["family"]
        return body

    def done(self, *args: Any, **kwargs: Any) -> str:
        assert self.run(**self.ask(*args, **kwargs)) == {"confirmed": True}, self.said
        return self.said


def weekly(flags: int = GOOGLE, *, start: str = "2025-11-04", rule: str = "FREQ=WEEKLY;BYDAY=TU") -> Calendar:
    calendar = Calendar(flags)
    calendar.add("class", f"{start}T17:00:00-05:00", f"{start}T18:00:00-05:00", rule=rule, description="Bring a towel\nhttps://example.test/form")
    return calendar


TUESDAYS = [str(date(2025, 11, 4) + ONE * 7 * n) for n in range(61)]
TIMED = {"allDay": False, "from": "17:00", "to": "18:30", "start": "2026-03-10", "end": "2026-03-10"}


@pytest.mark.parametrize(("form", "rule", "dates"), [
    ({**TIMED, "repeat": "WEEKLY", "days": ["TH"], "ends": "until", "limit": "2026-03-20"},
     "FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20260321T035959Z", ["2026-03-10", "2026-03-12", "2026-03-17", "2026-03-19"]),
    ({"repeat": "WEEKLY", "every": "2", "ends": "until", "limit": "2026-04-07"},
     "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU;UNTIL=20260407", ["2026-03-10", "2026-03-24", "2026-04-07"]),
    ({"repeat": "DAILY", "every": "3", "ends": "count", "limit": "3"}, "FREQ=DAILY;INTERVAL=3;COUNT=3", ["2026-03-10", "2026-03-13", "2026-03-16"]),
])
def test_a_new_series_goes_out_once_with_its_rule(form: dict[str, Any], rule: str, dates: list[str]) -> None:
    calendar = Calendar()
    assert calendar.done("create", title="Swim class", notes="Bring a towel", **form) == "Event saved."
    kind, message = calendar.calls[0]
    assert (kind, message["event"]["rrule"], len(calendar.calls)) == ("calendar/event/create", rule, 1)
    assert calendar.dates("Swim class") == dates
    event = next(row for row in calendar.run(op="read", **MONTH)["calendars"][0]["events"] if row["recurring"])
    assert form_of(event)["repeat"] == form["repeat"] and form_of(event)["limit"] == form["limit"]


@pytest.mark.parametrize(("form", "words"), [
    ({"title": " "}, "Enter a title."),
    ({"title": "See https://example.test"}, "without links"),
    ({"notes": "x\nhttps://example.test"}, "cannot save links or codes in the notes"),
    ({"location": "x" * 1025}, "can have 1024 characters"),
    ({"notes": "x\n" * 4097}, "can have 8192 characters"),
    ({"title": "x" * 1025}, "at most 1024 plain characters"),
    ({"end": "2026-03-09"}, "end must come after the start"),
    ({"allDay": False, "from": "10:00", "to": "10:00"}, "end must come after the start"),
    ({"allDay": False, "from": "", "to": "10:00"}, "full dates and times"),
    ({"allDay": False, "start": "2026-03-08", "from": "02:30", "to": "10:00"}, "clock change"),
    ({"start": "2036-12-01", "end": "2036-12-01"}, "ten years"),
    ({"repeat": "WEEKLY", "every": "0"}, "every 1 to 99"),
    ({"repeat": "WEEKLY", "ends": "until", "limit": ""}, "until a date"),
    ({"repeat": "DAILY", "ends": "count", "limit": "0"}, "9999 times"),
    ({"repeat": "DAILY", "ends": "until", "limit": "2026-03-09"}, "before the first"),
    ({"repeat": "HOURLY"}, "every 1 to 99"),
    ({"repeat": "KEEP"}, "does not say how this series repeats"),
])
def test_a_form_that_cannot_be_saved_says_why_and_sends_nothing(form: dict[str, Any], words: str) -> None:
    calendar = Calendar()
    module = calendar_actions.for_home([], calendar)
    assert not module.TARGETS
    body = calendar.ask("create", **{"title": "Swim class", **form})
    with pytest.raises(ValueError) as info:
        calendar.run(**body)
    said = info.value.text if isinstance(info.value, calendar_actions._Told) else calendar_actions._SAID[str(info.value)]
    assert words in said and not calendar.calls


def test_words_reach_the_display_and_an_earlier_client_still_gets_its_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calendar_actions, "item_key", lambda _, entity: entity)
    monkeypatch.setattr(calendar_actions, "_KEYS", {"family": ("Family", TARGET)})
    calendar = Calendar()
    module = calendar_actions.for_home([TARGET], calendar)
    body = calendar.ask("create", title="")
    assert asyncio.run(module.handle(calendar.card, body)) == {"confirmed": False, "text": "Enter a title."}
    calendar.refuse = {"call_service"}
    refused = asyncio.run(module.handle(calendar.card, calendar.ask("create", title="Party", notes="x" * 8192)))
    assert refused == {"confirmed": False, "text": "Not saved. The calendar did not take it."}
    calendar.refuse = set()
    page = asyncio.run(module.handle(calendar.card, {"op": "read"}))
    earlier = {"op": "create", "source": "family", **MONTH, "revision": page["calendars"][0]["revision"],
               "event": {"title": "", "location": "", "notes": "", "start": "2026-03-10", "end": "2026-03-11"}}
    with pytest.raises(ValueError, match="^rejected$"):
        asyncio.run(module.handle(calendar.card, earlier))
    earlier["event"]["title"] = "Swim class"
    assert asyncio.run(module.handle(calendar.card, earlier))["confirmed"] is True
    assert calendar.dates("Swim class") == ["2026-03-10"]
    # What the form offers comes along for people who can change something, and not for a viewer.
    assert [value for value, *_ in page["scopes"]] == ["one", "future", "all"] and len(page["weekdays"]) == 7
    assert "scopes" not in asyncio.run(module.read_view(calendar.card, {"op": "read"}))


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize(("scope", "left"), [
    ("one", [day for day in TUESDAYS if day != "2026-03-17"]), ("future", [day for day in TUESDAYS if day < "2026-03-17"]), ("all", []),
])
def test_deleting_one_date_this_and_later_or_the_series(scope: str, left: list[str], flags: int) -> None:
    calendar = weekly(flags)
    assert calendar.done("delete", "2026-03-17", scope=scope) == "Deleted."
    assert calendar.dates("Swim class") == left and len(calendar.calls) == 1


def test_this_and_later_takes_dates_that_were_changed_on_their_own() -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {
        "20260317": {"summary": "Swim gala", "rrule": None},
        "20260407": {"start": "2026-04-08T17:00:00-04:00", "end": "2026-04-08T18:00:00-04:00", "rrule": None},
        "20260303": {"summary": "Swim test", "rrule": None},
    }
    calendar.done("delete", "2026-03-17", of="Swim gala", scope="future")
    assert calendar.dates("Swim class") == [day for day in TUESDAYS if day < "2026-03-17" and day != "2026-03-03"]
    assert calendar.dates("Swim gala") == [] and calendar.dates("Swim test") == ["2026-03-03"]
    # The end of the series goes first, so that a refusal leaves everything as it is.
    assert [call[1].get("recurrence_range") for call in calendar.calls] == ["THISANDFUTURE", None, None]


def test_a_deletion_that_stops_half_way_is_not_called_done_and_can_go_on() -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {"20260317": {"summary": "Swim gala", "rrule": None}}
    request = calendar._request

    async def second_fails(conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        calendar.refuse = {"calendar/event/delete"} if calendar.calls else set()
        return await request(conn, message, timeout)

    calendar._request = second_fails  # type: ignore[method-assign]
    with pytest.raises(calendar_actions._Told) as info:
        calendar.run(**calendar.ask("delete", "2026-03-10", scope="future"))
    assert info.value.text == "Not finished. Later dates of this series are still there, the first on Tue, Mar 17, 2026."
    before = [day for day in TUESDAYS if day < "2026-03-10"]
    assert calendar.dates("Swim gala") == ["2026-03-17"] and calendar.dates("Swim class") == before
    calendar.refuse, calendar._request = set(), request  # type: ignore[method-assign]
    calendar.done("delete", "2026-03-17", of="Swim gala", scope="future")
    assert calendar.dates("Swim gala") == [] and calendar.dates("Swim class") == before


@pytest.mark.parametrize(("end", "left"), [("20260303", ["20260324", "20260331"]), ("20251202", ["20260324"])])
def test_what_is_left_of_a_series_that_has_ended_goes_without_reviving_it(end: str, left: list[str]) -> None:
    calendar = weekly(rule=f"FREQ=WEEKLY;BYDAY=TU;UNTIL={end}T220000Z")
    calendar.kept[TARGET]["class"]["own"] = {name: {"summary": "Swim gala", "rrule": None} for name in left}
    before = calendar.dates("Swim class")
    calendar.done("delete", "2026-03-24", of="Swim gala", scope="future")
    assert calendar.dates("Swim gala") == [] and calendar.dates("Swim class") == before
    assert [call[1].get("recurrence_range") for call in calendar.calls] == [None] * len(left)


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize(("end", "beside"), [("20260210", True), ("20251028", False)])
def test_dates_changed_alike_do_not_revive_a_series_that_has_ended(end: str, beside: bool, flags: int) -> None:
    """What Home Assistant's own "this and future" leaves of a series, with no date that names a rule."""
    calendar = weekly(flags, start="2025-09-02", rule=f"FREQ=WEEKLY;BYDAY=TU;UNTIL={end}T230000Z")
    left = [date(2026, 3, 24) + ONE * 7 * n for n in range(6)]
    calendar.kept[TARGET]["class"] |= {"beside": beside, "own": {f"{day:%Y%m%d}": {"summary": "Swim gala", "rrule": None} for day in left}}
    before = calendar.dates("Swim class")
    calendar.done("delete", "2026-03-24", of="Swim gala", scope="future")
    assert calendar.dates("Swim gala") == [] and calendar.dates("Swim class") == before
    assert [call[1].get("recurrence_range") for call in calendar.calls] == [None] * 6


def test_a_series_with_far_apart_dates_and_no_named_rule_is_ended_as_a_whole() -> None:
    calendar = weekly(start="2025-03-18", rule="FREQ=WEEKLY;INTERVAL=52;BYDAY=TU")
    calendar.kept[TARGET]["class"]["beside"] = True
    assert calendar.dates("Swim class", last=date(2029, 1, 1)) == ["2025-03-18", "2026-03-17", "2027-03-16", "2028-03-14"]
    calendar.done("delete", "2026-03-17", scope="future")
    assert calendar.dates("Swim class", last=date(2029, 1, 1)) == ["2025-03-18"] and len(calendar.calls) == 1


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("op", ["delete", "edit"])
def test_a_series_without_a_named_rule_is_ended_by_one_command(op: str, flags: int) -> None:
    """Home Assistant names no rule when a second line, such as left-out dates, stands beside it."""
    calendar = weekly(flags)
    event = calendar.kept[TARGET]["class"]
    event |= {"beside": True, "gone": {"20260303"}, "own": {
        "20260331": {"start": "2026-04-01T17:00:00-04:00", "end": "2026-04-01T18:00:00-04:00"}, "20260414": {"summary": "Swim gala"},
    }}
    changes: dict[str, Any] = {"repeat": "WEEKLY"} if op == "edit" else {}
    body = calendar.ask(op, "2026-03-17", scope="future", **changes)
    if op == "edit":
        body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}, calendar.said
    assert calendar.dates("Swim class") == [day for day in TUESDAYS if day < "2026-03-17" and day != "2026-03-03"]
    assert calendar.dates("Swim gala") == [] and len(calendar.dates("Diving class")) == (42 if op == "edit" else 0)
    assert [call[1].get("recurrence_range") for call in calendar.calls if call[0].endswith("delete")] == ["THISANDFUTURE", None, None]


@pytest.mark.parametrize("scope", ["future", "all"])
def test_a_series_without_a_named_rule_says_what_can_be_changed(scope: str) -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["beside"] = True
    body = calendar.ask("edit", "2026-03-17", scope=scope)
    assert body["form"]["repeat"] == "KEEP"
    body["form"]["title"] = "Diving class"
    with pytest.raises(calendar_actions._Told) as info:
        calendar.run(**body)
    assert info.value.text == (
        "Not saved. The calendar does not say how this series repeats. Choose “This and later” and how it repeats, or change only this one."
    )
    assert not calendar.calls and calendar.dates("Swim class") == TUESDAYS


@pytest.mark.parametrize("op", ["delete", "edit"])
def test_nothing_starts_when_too_many_dates_were_changed_on_their_own(op: str) -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {f"{day:%Y%m%d}": {"summary": "Swim gala", "rrule": None} for day in (date(2026, 4, 7) + ONE * 7 * n for n in range(7))}
    held = calendar.rows()
    changes: dict[str, Any] = {"to": "19:00"} if op == "edit" else {}
    body = calendar.ask(op, "2026-03-17", scope="future", **changes)
    with pytest.raises(calendar_actions._Told, match="rejected") as info:
        calendar.run(**body)
    assert "Use the calendar app" in info.value.text and not calendar.calls and calendar.rows() == held


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("op", ["delete", "edit"])
@pytest.mark.parametrize("clock", ["01:30", "17:00", "23:30", ""])
@pytest.mark.parametrize("day", ["2026-03-07", "2026-03-08", "2026-03-09", "2026-10-31", "2026-11-01", "2026-11-02"])
def test_the_days_before_stay_around_a_clock_change(day: str, clock: str, op: str, flags: int) -> None:
    calendar = Calendar(flags)
    times = (f"2026-02-20T{clock}:00-05:00", f"2026-02-20T{clock[:3]}{int(clock[3:]) + 15}:00-05:00") if clock else ("2026-02-20", "2026-02-21")
    calendar.add("pill", *times, title="Pill", rule="FREQ=DAILY")
    was, month = calendar.dates("Pill"), MONTH if day < "2026-04" else {"start": "2026-10-20", "end": "2026-11-10"}
    row = next(row for row in calendar.run(op="read", **month)["calendars"][0]["events"] if row["start"][:10] == day)
    body = {"source": "family", **month, "revision": row["revision"], "scope": "future"}
    calendar.run(**body, **({"op": "delete", "confirm": True} if op == "delete" else {"op": "edit", "form": {**form_of(row), "title": "Pills"}}))
    assert calendar.dates("Pill") == [date for date in was if date < day], calendar.said
    assert calendar.dates("Pills") == ([date for date in was if date >= day] if op == "edit" else [])


def test_this_and_later_finds_a_date_that_was_changed_more_than_a_year_ahead() -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {"20270601": {"summary": "Swim gala", "rrule": None}}
    calendar.done("delete", "2026-03-17", scope="future")
    assert calendar.dates("Swim gala", last=date(2028, 1, 1)) == [] and len(calendar.calls) == 2


def test_a_deletion_is_not_called_undone_when_the_reads_after_it_fail() -> None:
    calendar = weekly()
    fetch, body = calendar.fetch, calendar.ask("delete", "2026-03-17", scope="future")

    async def fails_later(entity_id: str, start: str, end: str) -> bytes:
        if calendar.calls and (start[:10], end[:10]) != tuple(MONTH.values()):
            raise CalendarFetchError("timeout")
        return await fetch(entity_id, start, end)

    calendar.fetch = fails_later  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="^unconfirmed$"):
        calendar.run(**body)


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
def test_changing_one_date_of_a_series(flags: int) -> None:
    calendar = weekly(flags)
    assert calendar.done("edit", "2026-03-17", of="Swim class", to="19:00") == "Event saved."
    changed = [row for row in calendar.rows() if row["start"][:10] == "2026-03-17"]
    assert [row["end"][11:16] for row in changed] == ["19:00"] and calendar.dates("Swim class") == TUESDAYS
    # The link in the notes is not shown and still there.
    assert changed[0]["description"] == "Bring a towel\nhttps://example.test/form" and not changed[0].get("rrule")
    kinds = [kind for kind, _ in calendar.calls]
    assert kinds == (["calendar/event/update"] if flags == LOCAL else ["call_service", "calendar/event/delete"])


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
def test_changing_this_and_later_keeps_the_past(flags: int) -> None:
    calendar = weekly(flags)
    calendar.done("edit", "2026-03-17", scope="future", start="2026-03-18", end="2026-03-18")
    before = [day for day in TUESDAYS if day < "2026-03-17"]
    assert calendar.dates("Swim class")[:len(before) + 1] == [*before, "2026-03-18"]


def test_this_and_later_with_another_title_and_rule() -> None:
    calendar = weekly()
    body = calendar.ask("edit", "2026-03-17", scope="future", repeat="WEEKLY", every="2", days=["FR"], ends="until", limit="2026-04-20")
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.dates("Swim class") == [day for day in TUESDAYS if day < "2026-03-17"]
    assert calendar.dates("Diving class") == ["2026-03-17", "2026-03-20", "2026-03-31", "2026-04-03", "2026-04-14", "2026-04-17"]


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
def test_changing_the_series_keeps_its_first_date(flags: int) -> None:
    calendar = weekly(flags)
    body = calendar.ask("edit", "2026-03-17", scope="all", to="19:00")
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.dates("Diving class") == TUESDAYS and calendar.dates("Swim class") == []
    assert {row["end"][11:16] for row in calendar.rows()} == {"19:00"} and {row["start"][11:16] for row in calendar.rows()} == {"17:00"}
    assert len(calendar.reads) < 45


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize(("scope", "left"), [("future", [day for day in TUESDAYS if day < "2026-03-17"]), ("all", [])])
def test_a_series_that_no_longer_repeats_leaves_the_date_in_the_form(scope: str, left: list[str], flags: int) -> None:
    calendar = weekly(flags)
    body = calendar.ask("edit", "2026-03-17", scope=scope, repeat="")
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    assert (calendar.dates("Diving class"), calendar.dates("Swim class")) == (["2026-03-17"], left)


def test_the_first_date_is_found_across_a_long_pause_other_weekdays_and_a_moved_start() -> None:
    calendar = weekly(start="2025-09-02", rule="FREQ=WEEKLY;BYDAY=TU,SA")
    event = calendar.kept[TARGET]["class"]
    winter = [name for row in calendar.rows() if "20251101" < (name := row["start"][:10].replace("-", "")) < "20260215"]
    event["gone"] = set(winter)
    assert len(winter) > 25
    event["own"] = {"20260317": {"summary": "Swim gala", "start": "2026-03-19T17:00:00-04:00", "end": "2026-03-19T18:00:00-04:00", "rrule": None}}
    body = calendar.ask("edit", "2026-03-19", of="Swim gala", scope="all", start="2026-03-17", end="2026-03-17")
    assert body["form"]["repeat"] == "KEEP"
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.dates("Swim class") == [] and len(calendar.kept[TARGET]) == 1
    assert calendar.dates("Diving class")[:2] == ["2025-09-02", "2025-09-06"]


@pytest.mark.parametrize(("name", "to"), [("20251104", "2025-11-06"), ("20251111", "2025-10-28"), ("20251125", "2025-10-20")])
def test_a_moved_date_does_not_move_the_first_date_of_the_series(name: str, to: str) -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {name: {"start": f"{to}T17:00:00-05:00", "end": f"{to}T18:00:00-05:00", "rrule": None}}
    calendar.done("edit", "2026-03-17", scope="all", to="19:00")
    assert calendar.dates("Swim class") == TUESDAYS


def moved(calendar: Calendar, day: str, to: str) -> dict[str, Any]:
    """One date was moved on its own. Then the title changes from there on, and nothing else."""
    calendar.kept[TARGET]["class"]["own"] = {day.replace("-", ""): {"start": f"{to}T17:00:00-04:00", "end": f"{to}T18:00:00-04:00", "rrule": None}}
    body = calendar.ask("edit", to, scope="future")
    assert body["form"]["repeat"] == "KEEP"
    body["form"]["title"] = "Diving class"
    return body


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize(("day", "to", "first"), [
    ("2026-03-17", "2026-03-16", "2026-03-17"), ("2026-03-17", "2026-03-18", "2026-03-17"), ("2026-03-17", "2026-03-19", "2026-03-17"),
    # Moved before an earlier one of its series, which then changes with it.
    ("2026-03-24", "2026-03-16", "2026-03-17"), ("2026-03-24", "2026-03-19", "2026-03-24"), ("2026-03-24", "2026-03-25", "2026-03-24"),
])
def test_a_moved_date_follows_the_rule_again_when_it_changes_with_the_later_ones(day: str, to: str, first: str, flags: int) -> None:
    calendar = weekly(flags)
    body = moved(calendar, day, to)
    assert calendar.run(**body) == {"confirmed": True}, calendar.said
    assert calendar.dates("Diving class") == [day for day in TUESDAYS if day >= first]
    assert calendar.dates("Swim class") == [day for day in TUESDAYS if day < first]


def test_an_earlier_date_that_was_moved_behind_them_does_not_bring_the_dates_between_back() -> None:
    calendar = weekly()
    body = moved(calendar, "2026-03-24", "2026-03-19")
    calendar.kept[TARGET]["class"]["own"]["20260310"] = {"start": "2026-04-02T17:00:00-04:00", "end": "2026-04-02T18:00:00-04:00", "rrule": None}
    assert calendar.run(**body) == {"confirmed": True}, calendar.said
    assert calendar.dates("Diving class")[0] == "2026-03-24"
    assert calendar.dates("Swim class")[-3:] == ["2026-03-03", "2026-03-17", "2026-04-02"]


def moved_alone(day: str, to: str, flags: int = GOOGLE, **event: str) -> Calendar:
    """The weekly class, with one date that somebody moved and renamed."""
    calendar = weekly(flags, **event)
    to, hour = to[:10], to[11:] or "17"
    zone = "-05:00" if to < "2026-03-08" else "-04:00"
    calendar.kept[TARGET]["class"]["own"] = {day.replace("-", ""): {
        "summary": "Swim gala", "start": f"{to}T{hour}:00:00{zone}", "end": f"{to}T{hour}:45:00{zone}", "rrule": None,
    }}
    return calendar


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize(("to", "said"), [
    # The last one is on the day itself, after the chosen date.
    ("2026-03-19", "Thu, Mar 19, 2026"), ("2026-04-02", "Thu, Apr 2, 2026"), ("2026-03-17T19", "Tue, Mar 17, 2026"),
])
def test_a_date_that_was_moved_behind_the_chosen_one_stays_when_the_later_ones_change(to: str, said: str, flags: int) -> None:
    calendar = moved_alone("2026-03-10", to, flags)
    assert calendar.done("edit", "2026-03-17", scope="future", title="Diving class") == (
        f"Event saved. Dates that were moved on their own stay where they are: {said}.")
    assert calendar.dates("Swim gala") == [to[:10]]
    assert calendar.dates("Swim class") == [date for date in TUESDAYS if date < "2026-03-10"]
    assert calendar.dates("Diving class") == [date for date in TUESDAYS if date >= "2026-03-17"]
    # To delete this and later goes by what is on view.
    calendar = moved_alone("2026-03-10", to, flags)
    assert calendar.done("delete", "2026-03-17", scope="future") == "Deleted."
    assert calendar.dates("Swim gala") == []


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("op", ["edit", "delete"])
@pytest.mark.parametrize(("chosen", "to", "said"), [
    # The second one is outside the month on view, the third on the day itself, before the chosen date.
    ("2026-03-17", "2026-03-11", "Wed, Mar 11, 2026"), ("2026-03-17", "2026-02-19", "Thu, Feb 19, 2026"),
    ("2026-03-17", "2026-03-17T09", "Tue, Mar 17, 2026"),
    # The first date of all, whose end is the end of the whole series.
    ("2026-03-03", "2026-03-02", "Mon, Mar 2, 2026"),
])
def test_a_date_that_was_moved_before_the_chosen_one_is_not_put_at_risk(chosen: str, to: str, said: str, op: str, flags: int) -> None:
    """The end of a series counts by the rule, so a calendar may drop such a date with the later ones."""
    calendar = moved_alone("2026-03-24", to, flags, **({"start": chosen} if chosen == "2026-03-03" else {}))
    before = calendar.rows()
    changes: dict[str, Any] = {"title": "Diving class"} if op == "edit" else {}
    with pytest.raises(calendar_actions._Told, match="rejected") as info:
        calendar.run(**calendar.ask(op, chosen, scope="future", **changes))
    assert info.value.text == f"Not changed. Dates that were moved before this one could get lost: {said}. Use the calendar app for this."
    assert not calendar.calls and calendar.rows() == before


@pytest.mark.parametrize("op", ["edit", "delete"])
def test_a_date_that_was_moved_before_the_chosen_one_stays_when_the_series_need_not_end(op: str) -> None:
    calendar = moved_alone("2026-03-24", "2026-03-11", rule="FREQ=WEEKLY;UNTIL=20260408T035959Z;BYDAY=TU")
    calendar.kept[TARGET]["class"]["beside"] = True  # so that its few later dates go one by one
    changes: dict[str, Any] = {"title": "Diving class", "repeat": "WEEKLY", "days": ["TU"]} if op == "edit" else {}
    assert calendar.done(op, "2026-03-17", scope="future", **changes) == (
        f"{'Event saved' if op == 'edit' else 'Deleted'}. Dates that were moved on their own stay where they are: Wed, Mar 11, 2026.")
    assert calendar.dates("Swim gala") == ["2026-03-11"]
    assert calendar.dates("Swim class") == [date for date in TUESDAYS if date < "2026-03-17"]


def test_a_date_that_goes_alone_goes_before_those_that_may_be_gone_already() -> None:
    """The series ends a day later over the change to summer time, and the calendar drops the changed date with it."""
    calendar = Calendar()
    calendar.add("class", "2026-02-01T23:00:00-05:00", "2026-02-01T23:30:00-05:00", rule="FREQ=WEEKLY;BYDAY=SU")
    calendar.kept[TARGET]["class"]["own"] = {"20260322": {"start": "2026-03-25T23:00:00-04:00", "end": "2026-03-25T23:30:00-04:00", "rrule": None}}
    calendar.drops = True
    assert calendar.done("delete", "2026-03-08", scope="future") == "Deleted."
    assert calendar.dates("Swim class") == ["2026-02-01", "2026-02-08", "2026-02-15", "2026-02-22", "2026-03-01"]


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("repeat", ["", "WEEKLY"])
def test_an_event_over_the_night_of_a_clock_change_is_saved(repeat: str, flags: int) -> None:
    times = {"start": "2026-03-07", "end": "2026-03-08", "from": "20:00", "to": "03:30"}
    calendar = Calendar(flags)
    assert calendar.done("create", title="Night bus", **times, repeat=repeat, allDay=False) == "Event saved."
    first = min(calendar.rows(), key=lambda row: str(row["start"]))
    assert (first["start"], first["end"]) == ("2026-03-07T20:00:00-05:00", "2026-03-08T03:30:00-04:00")
    # Also when an event is moved there, in place or not.
    calendar = Calendar(flags)
    calendar.add("bus", "2026-03-10T20:00:00-04:00", "2026-03-11T03:30:00-04:00", "Night bus")
    assert calendar.done("edit", "2026-03-10", of="Night bus", **times, repeat=repeat) == "Event saved."
    assert calendar.dates("Night bus")[0] == "2026-03-07"


@pytest.mark.parametrize("to", ["2026-03-19", "2026-05-14"])
def test_a_moved_date_that_the_calendar_drops_all_the_same_is_named(to: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calendar, change = moved_alone("2026-03-10", to), Calendar._change

    def drops(self: Calendar, message: dict[str, Any]) -> None:
        change(self, message)
        self.kept[TARGET]["class"]["gone"].add("20260310")
    monkeypatch.setattr(Calendar, "_change", drops)
    assert calendar.done("edit", "2026-03-17", scope="future", title="Diving class") == (
        f"Event saved. Dates that were moved on their own are gone too: {date.fromisoformat(to):%a, %b} {int(to[8:])}, 2026.")
    # Nobody moved this one, so without it the change has not worked.
    calendar = moved_alone("2026-03-10", to)
    calendar.kept[TARGET]["class"]["own"] = {}
    calendar.run(**calendar.ask("edit", "2026-03-17", scope="future", title="Diving class"))
    assert calendar.said.startswith("The changed event is saved, but")


def test_a_date_that_was_moved_past_a_later_one_needs_a_rule_of_its_own() -> None:
    calendar = weekly()
    body = moved(calendar, "2026-03-17", "2026-03-26")
    with pytest.raises(calendar_actions._Told, match="rejected") as info:
        calendar.run(**body)
    assert "moved past a later one" in info.value.text and not calendar.calls
    # Also when that later one has been moved itself, even further.
    calendar = weekly(rule="FREQ=WEEKLY;BYDAY=TU,WE")
    body = moved(calendar, "2026-03-17", "2026-03-19")
    calendar.kept[TARGET]["class"]["own"]["20260318"] = {"start": "2026-03-27T17:00:00-04:00", "end": "2026-03-27T18:00:00-04:00", "rrule": None}
    with pytest.raises(calendar_actions._Told, match="rejected") as info:
        calendar.run(**body)
    assert "moved past a later one" in info.value.text and not calendar.calls


@pytest.mark.parametrize(("start", "rule", "to", "dates"), [
    ("2026-02-24", "FREQ=WEEKLY;BYDAY=TU;COUNT=8", "2026-03-19", ["2026-03-17", "2026-03-24", "2026-03-31", "2026-04-07", "2026-04-14"]),
    ("2026-03-01", "FREQ=DAILY;INTERVAL=2;UNTIL=20260322T040000Z", "2026-03-18", ["2026-03-17", "2026-03-19", "2026-03-21"]),
])
def test_a_moved_date_changes_neither_the_number_nor_the_step_of_its_series(start: str, rule: str, to: str, dates: list[str]) -> None:
    calendar = weekly(start=start, rule=rule)
    before = [day for day in calendar.dates("Swim class") if day < "2026-03-17"]
    assert calendar.run(**moved(calendar, "2026-03-17", to)) == {"confirmed": True}, calendar.said
    assert (calendar.dates("Swim class"), calendar.dates("Diving class")) == (before, dates)


@pytest.mark.parametrize(("day", "first"), [("2026-03-20", ""), ("2026-03-24", "2026-03-24")])
def test_a_day_that_the_kept_rule_does_not_have_is_refused(day: str, first: str) -> None:
    calendar = weekly()
    body = moved(calendar, "2026-03-17", "2026-03-19")
    body["form"] |= {"start": day, "end": day}
    if first:
        assert calendar.run(**body) == {"confirmed": True} and calendar.dates("Diving class")[0] == first
        return
    with pytest.raises(calendar_actions._Told, match="rejected") as info:
        calendar.run(**body)
    assert info.value.text == "Not saved. This day does not fit how the series repeats. Choose how it repeats." and not calendar.calls


@pytest.mark.parametrize(("day", "to", "first"), [
    ("2026-03-17", "2026-03-19", "2025-11-06"), ("2026-03-17", "2026-03-16", "2025-11-03"), ("2026-03-17", "2026-03-24", "2025-11-11"),
])
def test_moving_the_series_moves_its_first_date_as_far(day: str, to: str, first: str) -> None:
    calendar = weekly()
    body = calendar.ask("edit", day, scope="all", start=to, end=to, days=[])
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    moved = calendar.dates("Diving class")
    assert (moved[0], to in moved, calendar.dates("Swim class")) == (first, True, [])


def shifted(first: date, rule: str, chosen: date, to: date, form: str = "") -> date:
    """Where a changed series starts, when one of its dates was moved in the form."""
    event = calendar_actions._Event({}, {"start": str(chosen)}, True, True)
    draft = calendar_actions._Draft({"dtstart": str(to), "dtend": str(to + ONE)}, form or rule)
    return calendar_actions._whole(draft, event, first).day


@pytest.mark.parametrize(("first", "rule", "chosen", "to", "form", "start"), [
    # A start in the week before would leave out the date in the form, and put all the others a week off.
    ("2025-08-19", "INTERVAL=3;BYDAY=TU,TH,SU", "2026-03-19", "2026-03-16", "INTERVAL=3;BYDAY=MO,TU,SU", "2025-08-18"),
    ("2025-09-02", "INTERVAL=2;BYDAY=TU,SA", "2026-03-21", "2026-03-23", "INTERVAL=2;BYDAY=MO,TU", "2025-09-08"),
    # Every week has them all, so the other weekdays keep their first date.
    ("2025-09-02", "BYDAY=TU,SA", "2026-03-21", "2026-03-23", "BYDAY=MO,TU", "2025-09-02"),
    ("2025-09-06", "BYDAY=TU,SA", "2026-03-17", "2026-03-18", "BYDAY=WE,SA", "2025-09-06"),
    ("2025-08-19", "BYDAY=TU,TH,SU", "2026-03-19", "2026-03-16", "BYDAY=MO,TU,SU", "2025-08-18"),
    ("2025-09-02", "INTERVAL=2;BYDAY=TU", "2026-03-17", "2026-03-15", "INTERVAL=2;BYDAY=SU", "2025-08-31"),
])
def test_a_moved_weekly_series_starts_in_a_week_of_its_own_rule(first: str, rule: str, chosen: str, to: str, form: str, start: str) -> None:
    at = [date.fromisoformat(day) for day in (first, chosen, to)]
    assert str(shifted(at[0], "FREQ=WEEKLY;" + rule, at[1], at[2], "FREQ=WEEKLY;" + form)) == start


@pytest.mark.parametrize(("first", "rule", "chosen", "to", "start"), [
    ("2025-11-17", "MONTHLY", "2026-03-17", "2026-04-02", "2025-12-02"),
    ("2025-10-31", "MONTHLY", "2026-03-31", "2026-03-30", "2025-10-30"),
    ("2025-11-05", "MONTHLY", "2026-03-05", "2026-03-31", "2025-12-31"),  # November has no 31st
    ("2024-03-01", "YEARLY", "2026-03-01", "2026-02-27", "2024-02-27"),
    ("2025-11-01", "DAILY;INTERVAL=4", "2026-03-17", "2026-03-15", "2025-10-30"),
])
def test_a_moved_series_by_day_month_or_year_keeps_the_day_in_the_form(first: str, rule: str, chosen: str, to: str, start: str) -> None:
    at = [date.fromisoformat(day) for day in (first, chosen, to)]
    assert str(shifted(at[0], "FREQ=" + rule, at[1], at[2])) == start


def test_the_day_in_the_form_is_always_a_date_of_the_moved_series() -> None:
    pick, names = random.Random(5), ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
    for _ in range(3000):
        every, days, first = pick.randint(1, 3), set(pick.sample(names, pick.randint(1, 4))), date(2025, 8, 1) + ONE * pick.randrange(60)
        days.add(names[first.weekday()])
        monday = first - ONE * first.weekday()
        # The dates of the series, and of the changed one, counted without the module's own rules.
        dates = [day for day in (first + ONE * n for n in range(260)) if names[day.weekday()] in days and (day - monday).days // 7 % every == 0]
        chosen = pick.choice(dates)
        to = chosen + ONE * pick.randint(-20, 20)
        form = (days - {names[chosen.weekday()]}) | {names[to.weekday()]}
        text = f"FREQ=WEEKLY;INTERVAL={every};BYDAY="
        start = shifted(first, text + ",".join(days), chosen, to, text + ",".join(form))
        said = f"{first} every {every} on {days}: {chosen} to {to} starts on {start}"
        assert names[start.weekday()] in form and start <= to, said
        assert (to - (start - ONE * start.weekday())).days // 7 % every == 0, said
        assert abs(start - first - (to - chosen)) <= ONE * (7 * every + 6), said


def test_a_number_of_times_counts_the_whole_series() -> None:
    calendar = weekly(start="2026-02-24", rule="FREQ=WEEKLY;BYDAY=TU;COUNT=8")
    calendar.done("edit", "2026-03-17", scope="future", to="19:00")
    assert calendar.dates("Swim class") == [str(date(2026, 2, 24) + ONE * 7 * n) for n in range(8)]
    calendar = weekly(start="2026-02-24", rule="FREQ=WEEKLY;BYDAY=TU;COUNT=8")
    with pytest.raises(calendar_actions._Told) as info:
        calendar.run(**calendar.ask("edit", "2026-03-17", scope="future", limit="3"))
    assert "already has that many" in info.value.text and not calendar.calls


def test_a_rule_that_is_too_special_for_the_form_stays_as_it_is() -> None:
    calendar = weekly()
    row = calendar.rows()[0]
    calendar.kept[TARGET]["class"]["rrule"] = ""
    rule = "FREQ=MONTHLY;BYDAY=2TU;UNTIL=20261231T235959Z"
    calendar.rows = lambda target=TARGET, last=None: [  # type: ignore[method-assign]
        {**row, "rrule": rule, "recurrence_id": "20260310", "start": "2026-03-10T17:00:00-04:00", "end": "2026-03-10T18:00:00-04:00"}]
    body = calendar.ask("edit", "2026-03-10", scope="future", to="19:00")
    assert body["form"]["repeat"] == "KEEP"
    # This fake calendar cannot expand such a rule. What goes out is what matters here.
    with pytest.raises(AssertionError):
        calendar.run(**body)
    assert calendar.calls[0][1]["event"]["rrule"] == rule
    with pytest.raises(calendar_actions._Told) as info:
        calendar.run(**{**body, "scope": "all"})
    assert "Choose “This and later”" in info.value.text


def test_the_old_event_stays_when_the_new_one_is_neither_seen_nor_answered() -> None:
    calendar = weekly()
    calendar.acks = False
    body = calendar.ask("edit", "2026-03-17", to="19:00")
    assert calendar.run(**body) == {"confirmed": False, "open": True}
    assert "The old event stays" in calendar.said and calendar.writes == ["call_service"]
    # Asking again only looks. When it has come, the old one goes.
    assert calendar.run(**body) == {"confirmed": False, "open": True}
    assert calendar.writes == ["call_service"]
    calendar.acks, calendar.hidden = True, set()
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.writes == ["call_service", "calendar/event/delete"] and not calendar.sent
    assert calendar.dates("Swim class") == TUESDAYS


def test_an_old_event_that_does_not_go_is_named_and_a_second_try_adds_nothing() -> None:
    calendar = weekly()
    calendar.refuse = {"calendar/event/delete"}
    body = calendar.ask("edit", "2026-03-17", to="19:00")
    assert calendar.run(**body) == {"confirmed": False, "open": True}
    assert "the old one is still there" in calendar.said
    calendar.refuse = set()
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.writes == ["call_service", "calendar/event/delete", "calendar/event/delete"]
    assert calendar.dates("Swim class") == TUESDAYS


def test_a_finished_change_leaves_the_second_try_of_another_display_alone() -> None:
    calendar = weekly()
    calendar.add("party", "2026-03-17", "2026-03-18", "Party")
    party = calendar.ask("edit", "2026-03-17", of="Party", notes="Bring a cake")
    calendar.refuse = {"calendar/event/delete"}
    assert calendar.run(**party) == {"confirmed": False, "open": True}
    calendar.refuse = set()
    calendar.done("edit", "2026-03-17", to="19:00")
    assert calendar.run(**party) == {"confirmed": True}, calendar.said
    assert calendar.dates("Party") == ["2026-03-17"] and not calendar.sent


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("scope", ["one", "all"])
def test_very_long_texts_stay_whole_when_something_else_changes(scope: str, flags: int) -> None:
    calendar = weekly(flags)
    held = {"summary": "Swim class " * 120, "location": "Long road " * 120, "description": "Bring a towel\n" * 800}
    calendar.kept[TARGET]["class"].update(held)
    shown = calendar.run(op="read", **MONTH)["calendars"][0]["events"][0]
    assert [shown[key] for key in ("title", "location", "notes")] == [text.strip() for text in held.values()], "a long text is there to read"
    # Only a change of the long text itself is refused, with its reason. The others can still change.
    for key, cap in (("title", 1024), ("location", 1024), ("notes", 8192)):
        with pytest.raises(calendar_actions._Told) as info:
            calendar.run(**calendar.ask("edit", "2026-03-17", of=shown["title"], scope=scope, **{key: shown[key] + "!"}))
        assert str(cap) in info.value.text and not calendar.calls
    calendar.done("edit", "2026-03-17", of=shown["title"], scope=scope, to="19:00")
    for key, text in held.items():
        assert {row[key].strip() for row in calendar.rows()} == {text.strip()}


def test_texts_as_long_as_the_calendar_takes_are_saved_whole_and_come_back_whole() -> None:
    calendar = Calendar(LOCAL)
    texts = {"title": "t" * 1024, "location": "p" * 1024, "notes": "Bring a towel\n" * 580 + "The end."}
    calendar.done("create", **texts)
    row = next(event for event in calendar.run(op="read", **MONTH)["calendars"][0]["events"])
    assert {key: row[key] for key in texts} == texts and 8000 < len(texts["notes"]) <= 8192


def test_moving_an_event_to_another_calendar() -> None:
    calendar = Calendar()
    calendar.add("party", "2026-03-12", "2026-03-13", "Party", location="Park")
    calendar.done("edit", "2026-03-12", of="Party", into=["maintenance"])
    assert calendar.dates("Party") == [] and calendar.dates("Party", OTHER) == ["2026-03-12"]


def test_copying_an_event_into_two_calendars_and_one_of_them_fails() -> None:
    calendar = weekly()
    copy = calendar.ask("create", "2026-03-17", into=["family", "maintenance"], repeat="", start="2026-03-18", end="2026-03-18", days=[])
    assert calendar.run(**copy) == {"confirmed": True}
    assert calendar.said == "Family: Event saved. Hot tub: Event saved."
    for target in (TARGET, OTHER):
        assert "2026-03-18" in calendar.dates("Swim class", target)
    # The notes of a copy keep the link that is not shown.
    assert calendar.rows(OTHER)[0]["description"].endswith("https://example.test/form")
    calendar.refuse = {"call_service"}
    body = calendar.ask("create", title="Party", into=["family", "maintenance"])
    assert calendar.run(**body) == {"confirmed": False}
    assert calendar.said == " ".join(f"{label}: Not saved. The calendar did not take it." for label in ("Family", "Hot tub"))


def test_a_title_with_other_separators_is_kept_unless_someone_changes_it() -> None:
    calendar = Calendar(LOCAL)
    calendar.add("class", "2026-03-12", "2026-03-13", "Class > Practice")
    calendar.done("edit", "2026-03-12", of="Class › Practice", location="Park")
    assert calendar.dates("Class > Practice") == ["2026-03-12"]


@pytest.mark.parametrize(("notes", "saved"), [
    ("Bring goggles\n[not shown]", "Bring goggles\nhttps://example.test/form"),
    ("Bring a towel\n[not shown]\nand goggles", "Bring a towel\nhttps://example.test/form\nand goggles"),
    ("Bring a towel", "Bring a towel"), ("", ""),
])
def test_notes_can_change_next_to_a_link_that_is_not_shown(notes: str, saved: str) -> None:
    calendar = weekly(LOCAL)
    calendar.done("edit", "2026-03-17", notes=notes)
    assert calendar.calls[0][1]["event"]["description"] == saved


@pytest.mark.parametrize(("held", "notes", "words"), [
    ("https://example.test/a\nhttps://example.test/b", "[not shown]\nMore", "Keep every line"),
])
def test_lines_that_are_not_shown_are_never_lost_by_a_change(held: str, notes: str, words: str) -> None:
    calendar = Calendar(LOCAL)
    calendar.add("party", "2026-03-12", "2026-03-13", "Party", description=held)
    with pytest.raises(calendar_actions._Told) as info:
        calendar.run(**calendar.ask("edit", "2026-03-12", of="Party", notes=notes))
    assert words in info.value.text and not calendar.calls
    body = calendar.ask("edit", "2026-03-12", of="Party", location="Park")
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.calls[0][1]["event"]["description"] == held


# The second rule leaves its weekday to the first date, as other calendars write it. The form cannot tell them apart.
@pytest.mark.parametrize("rule", ["FREQ=WEEKLY;BYDAY=TU", "FREQ=DAILY;INTERVAL=7", "FREQ=WEEKLY;UNTIL=20261230T200000Z"])
def test_nothing_is_sent_when_nothing_has_changed(rule: str) -> None:
    calendar = weekly(rule=rule)
    for scope in ("one", "future", "all"):
        with pytest.raises(calendar_actions._Told) as info:
            calendar.run(**calendar.ask("edit", "2026-03-17", scope=scope))
        assert info.value.text == "Nothing has changed." and not calendar.calls


@pytest.mark.parametrize("patch", [
    {"scope": "every"}, {"scope": None}, {"into": []}, {"into": ["family", "family"]}, {"into": ["calendar.family"]}, {"into": "family"},
    {"rrule": "FREQ=DAILY"}, {"form": {}}, {"form": None}, {"into": ["holidays"]},
])
def test_only_the_offered_choices_are_taken(patch: dict[str, Any]) -> None:
    calendar = weekly()
    body = calendar.ask("edit", "2026-03-17", to="19:00")
    with pytest.raises(ValueError, match=r"^(rejected|unavailable)$"):
        calendar.run(**{**body, **patch})
    assert not calendar.calls


@pytest.mark.parametrize(("raw", "timed", "text"), [
    ("FREQ=WEEKLY;BYDAY=TU;UNTIL=20260331", True, "FREQ=WEEKLY;BYDAY=TU;UNTIL=20260401T035959Z"),
    ("FREQ=WEEKLY;BYDAY=TU;UNTIL=20260331T235959", False, "FREQ=WEEKLY;BYDAY=TU;UNTIL=20260331"),
    ("FREQ=MONTHLY;BYDAY=-1FR;UNTIL=20260401T035959Z", False, "FREQ=MONTHLY;BYDAY=-1FR;UNTIL=20260331"),
    ("FREQ=MONTHLY;BYDAY=-1FR;COUNT=4", True, "FREQ=MONTHLY;BYDAY=-1FR;COUNT=4"),
])
def test_the_end_of_a_kept_rule_gets_the_form_its_event_needs(raw: str, timed: bool, text: str) -> None:
    assert calendar_rules.kept(raw, timed=timed) == text and calendar_rules.same(raw, text)


@pytest.mark.parametrize(("unit", "start", "steps", "days"), [
    ("MONTHLY", "2026-03-31", 1, ["2026-01-31", "2025-12-31", "2025-10-31"]), ("YEARLY", "2024-02-29", 1, ["2020-02-29", "2016-02-29"]),
    ("DAILY", "2026-03-02", 2, ["2026-02-28", "2026-02-27"]), ("WEEKLY", "2026-03-02", 1, ["2026-02-23"]),
])
def test_where_earlier_dates_of_a_rule_lie(unit: str, start: str, steps: int, days: list[str]) -> None:
    found = calendar_rules.Rule(unit).earlier(date.fromisoformat(start), steps)
    assert [str(next(found)) for _ in days] == days


@pytest.mark.parametrize(("rule", "first", "day", "number"), [
    ("FREQ=DAILY;INTERVAL=2", "2026-03-01", "2026-03-07", 3), ("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR", "2026-03-06", "2026-03-20", 2),
    ("FREQ=MONTHLY", "2026-01-31", "2026-06-01", 3), ("FREQ=YEARLY", "2020-03-01", "2026-03-01", 6),
])
def test_how_many_dates_lie_before_one(rule: str, first: str, day: str, number: int) -> None:
    read = calendar_rules.read(rule)
    assert read is not None and read.dates_before(date.fromisoformat(first), date.fromisoformat(day)) == number


@pytest.mark.parametrize("rule", [{}, {"repeat": "WEEKLY", "ends": "count", "limit": "3"}])
def test_the_same_tap_after_a_restart_only_looks_for_the_event(rule: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(calendar_actions._KEYS, "family", ("Family", item_key("home", TARGET)))
    calendar = Calendar()
    calendar.acks = False
    body = calendar.ask("create", title="Swim class", **rule)
    assert calendar.run(**body) == {"confirmed": False, "open": True}
    module = calendar_actions.for_home([TARGET], calendar)
    calendar.calls.clear()

    def tap(**more: Any) -> dict[str, Any]:
        with asyncio.Runner(loop_factory=Skipping) as runner:
            return runner.run(module.handle(calendar.card, {**body, **more}))

    said = tap(again=True)
    assert not calendar.calls and said == {"confirmed": False, "open": True, "text": "Not confirmed. It was sent and may still appear. Trying again only checks."}
    calendar.hidden.clear()
    assert tap(again=True) == {"confirmed": True, "text": "Event saved."} and not calendar.calls
    # It has arrived, so another one like it is refused as always.
    assert tap()["text"] == "Not saved. This event is already in Family."


@pytest.mark.parametrize(("when", "why"), [("read", "does not answer. Try again."), ("sent", "did not take it.")])
def test_what_never_went_out_is_sent_by_the_next_tap(when: str, why: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """One of two calendars takes the event and does not show it yet. The other one does not answer, or refuses it."""
    for name, label, target in (("family", "Family", TARGET), ("maintenance", "Hot tub", OTHER)):
        monkeypatch.setitem(calendar_actions._KEYS, name, (label, item_key("home", target)))
    calendar = Calendar()
    module, fetch, call = calendar_actions.for_home([TARGET, OTHER], calendar), calendar.fetch, calendar._request

    async def reads(entity_id: str, start: str, end: str) -> bytes:
        if when == "read" and entity_id == OTHER:
            raise ValueError("unavailable")
        return await fetch(entity_id, start, end)

    async def sends(conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        calendar.refuse = {"call_service"} if message["target"]["entity_id"] == OTHER else set()
        reply = await call(conn, message, timeout)
        calendar.hidden = {uid for uid in calendar.kept[TARGET] if uid.startswith("new-")}
        return reply

    def tap(**more: Any) -> dict[str, Any]:
        with asyncio.Runner(loop_factory=Skipping) as runner:
            return runner.run(module.handle(calendar.card, {**body, **more}))

    body = calendar.ask("create", title="Party", into=["family", "maintenance"])
    with monkeypatch.context() as broken:
        broken.setattr(calendar, "fetch", reads)
        broken.setattr(calendar, "_request", sends)
        said = tap()
    assert said["open"] is True and said["text"].endswith("Hot tub: Not saved. The calendar " + why)
    calendar.refuse = set()
    # Meanwhile another display has read the calendar and seen the first one arrive.
    calendar.hidden = set()
    asyncio.run(module.handle(calendar.card, {"op": "read", **MONTH}))
    calendar.calls.clear()
    assert tap(again=True) == {"confirmed": True, "text": "Family: Event saved. Hot tub: Event saved."}
    assert len(calendar.dates("Party")) == len(calendar.dates("Party", OTHER)) == len(calendar.calls) == 1


def test_the_same_tap_is_sent_when_this_gateway_would_know_of_the_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(calendar_actions._KEYS, "family", ("Family", item_key("home", TARGET)))
    calendar = Calendar()
    module = calendar_actions.for_home([TARGET], calendar)
    asyncio.run(module.handle(calendar.card, {"op": "read"}))
    calendar.card.later[0] = 16
    body = calendar.ask("create", title="Swim class")
    assert asyncio.run(module.handle(calendar.card, {**body, "again": True}))["confirmed"] is True and len(calendar.calls) == 1


def test_one_date_does_not_stand_for_a_series() -> None:
    calendar = Calendar()
    for target in (TARGET, OTHER):
        calendar.add(f"one-{target}", "2026-03-10", "2026-03-11", target=target)
    weekly: dict[str, Any] = {"title": "Swim class", "repeat": "WEEKLY", "ends": "count", "limit": "3"}
    calendar.done("create", into=["family", "maintenance"], **weekly)
    assert calendar.dates("Swim class", OTHER) == ["2026-03-10", "2026-03-10", "2026-03-17", "2026-03-24"]
    with pytest.raises(calendar_actions._Told, match="conflict"):
        calendar.run(**calendar.ask("create", **weekly))
    # The other way round a date of a series is that event.
    with pytest.raises(calendar_actions._Told, match="conflict"):
        calendar.run(**calendar.ask("create", title="Swim class", start="2026-03-17", end="2026-03-17"))


def test_only_a_calendar_that_replaces_events_says_so() -> None:
    family, other = Calendar().run(op="read", **MONTH)["calendars"]
    assert family["replaces"] == "Saving replaces the event. Guests and reminders are not kept." and "replaces" not in other


@pytest.mark.parametrize(("scope", "left"), [("one", 60), ("future", 18), ("all", 0)])
def test_the_tap_after_a_lost_link_knows_that_the_event_is_gone(scope: str, left: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(calendar_actions._KEYS, "family", ("Family", item_key("home", TARGET)))
    calendar = weekly()
    module, fetch, call = calendar_actions.for_home([TARGET], calendar), calendar.fetch, calendar._request

    async def cut(*_: object) -> bytes:
        raise ValueError("unavailable")

    async def last(conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        reply = await call(conn, message, timeout)
        monkeypatch.setattr(calendar, "fetch", cut)
        return reply

    def tap(on: Any = module, **more: Any) -> dict[str, Any]:
        with asyncio.Runner(loop_factory=Skipping) as runner:
            return runner.run(on.handle(calendar.card, {**body, **more}))

    body = calendar.ask("delete", TUESDAYS[18], scope=scope)
    monkeypatch.setattr(calendar, "_request", last)
    assert tap() == {"confirmed": False, "text": "Not confirmed. Check the calendar, then try again."}
    monkeypatch.setattr(calendar, "fetch", fetch)
    calendar.calls.clear()
    # A gateway that has started since does not know what it sent, and says no more than it can see.
    assert tap(calendar_actions.for_home([TARGET], calendar), again=True)["text"].startswith("Not changed. This event has changed in the meantime, or it is gone.")
    # This answer can be lost as well.
    for _ in range(2):
        assert tap(again=True) == {"confirmed": True, "text": "Deleted."}
    assert not calendar.calls and len(calendar.dates("Swim class")) == left


def test_a_deletion_that_did_not_arrive_is_not_claimed_when_the_event_has_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    calendar = weekly()
    body = calendar.ask("delete", "2026-03-10", scope="all")

    async def lost(*_: object) -> dict[str, Any]:
        raise UpstreamError("timeout")

    with monkeypatch.context() as broken:
        broken.setattr(calendar, "_request", lost)
        with pytest.raises(ValueError, match="^unconfirmed$"):
            calendar.run(**body)
    calendar.kept[TARGET]["class"]["summary"] = "Swim meet"
    with pytest.raises(ValueError, match="^conflict$"):
        calendar.run(**body)
    assert not calendar.calls and calendar.dates("Swim meet")


def test_an_event_that_somebody_else_deleted_is_not_called_deleted_here() -> None:
    calendar = weekly()
    body = calendar.ask("delete", "2026-03-10")
    del calendar.kept[TARGET]["class"]
    with pytest.raises(ValueError, match="^conflict$"):
        calendar.run(**body)
    assert not calendar.calls
