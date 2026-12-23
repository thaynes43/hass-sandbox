"""Repeating events against a made-up calendar that follows their rules as Home Assistant does."""
from __future__ import annotations

import asyncio
import itertools
import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from panel_gateway import calendar_actions, calendar_rules
from panel_gateway.calendar_feed import HOME_ZONE
from panel_gateway.upstream import UpstreamError
from tests.test_calendar_actions import MONTH, TARGET, Context, form_of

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

    def add(self, uid: str, start: str, end: str, title: str = "Swim class", rule: str = "", target: str = TARGET, **more: str) -> None:
        self.kept[target][uid] = {"start": start, "end": end, "summary": title, "rrule": rule, "gone": set(), "own": {}, **more}

    def _days(self, event: dict[str, Any], last: date) -> list[date]:
        first = date.fromisoformat(event["start"][:10])
        if not event["rrule"]:
            return [first]
        parts = dict(part.split("=") for part in event["rrule"].split(";"))
        every, names = int(parts.get("INTERVAL", 1)), parts.get("BYDAY", calendar_rules.weekday(first)).split(",")
        if until := parts.get("UNTIL"):
            # The real libraries fail every later read of the calendar when the end has the wrong form.
            assert until.endswith("Z") == ("T" in event["start"])
            end = datetime.strptime(until, "%Y%m%dT%H%M%S%z").astimezone(HOME_ZONE).date() if "T" in until else datetime.strptime(until, "%Y%m%d").date()
            last = min(last, end)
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
            for day in self._days(event, last):
                if (name := f"{day:%Y%m%d}") in event["gone"]:
                    continue
                row = {"uid": uid, **{key: event.get(key, "") for key in ("summary", "location", "description")}}
                for key in ("start", "end"):
                    moved = date.fromisoformat(event[key][:10]) + (day - first)
                    row[key] = str(moved) if len(event[key]) == 10 else datetime.fromisoformat(f"{moved}T{event[key][11:16]}").replace(tzinfo=HOME_ZONE).isoformat()
                if event["rrule"]:
                    row |= {"recurrence_id": name, "rrule": event["rrule"], **event["own"].get(name, {})}
                rows.append(row)
        return rows

    def dates(self, title: str, target: str = TARGET, last: date = date(2027, 1, 1)) -> list[str]:
        return sorted(row["start"][:10] for row in self.rows(target, last) if row["summary"] == title)

    async def fetch(self, entity_id: str, start: str, end: str) -> bytes:
        self.reads.append((start[:10], end[:10]))
        rows = [row for row in self.rows(entity_id) if row["start"][:10] < end[:10] and row["end"] > start[:10] and row["uid"] not in self.hidden]
        return json.dumps([
            {**row, **{key: {"dateTime" if "T" in row[key] else "date": row[key]} for key in ("start", "end")}} for row in rows
        ]).encode()

    async def _request(self, conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        kind = message["type"]
        self.calls.append((kind, message))
        if kind in self.refuse:
            return {"type": "result", "success": False, "error": {"code": "failed", "message": "private"}}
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

    def _change(self, message: dict[str, Any]) -> None:
        events, uid = self.kept[message["entity_id"]], message["uid"]
        event, name = events[uid], message.get("recurrence_id")
        if message["type"] == "calendar/event/update":
            data = message["event"]
            new = {"start": data["dtstart"], "end": data["dtend"], **{key: data[key] for key in ("summary", "location", "description")}}
            if name:
                event["own"][name] = {**new, "rrule": None}
            else:
                event.update(new)
        elif name is None:
            del events[uid]
        elif message.get("recurrence_range") != "THISANDFUTURE" or name in event["own"]:
            event["gone"].add(name)
        else:
            last = datetime.strptime(name, "%Y%m%d").date() - ONE
            if last < date.fromisoformat(event["start"][:10]):
                del events[uid]
                return
            timed = "T" in event["start"]
            rule = calendar_rules.read(event["rrule"])
            assert rule is not None
            event["rrule"] = replace(rule, until=last, count=None).text(timed=timed)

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
    ({"location": "x" * 241}, "can have 240 characters"),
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
    ({"repeat": "KEEP"}, "in the meantime"),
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
    assert [call[1].get("recurrence_range") for call in calendar.calls] == [None, None, "THISANDFUTURE"]


def test_a_deletion_that_stops_half_way_is_not_called_done_and_can_go_on() -> None:
    calendar = weekly()
    calendar.kept[TARGET]["class"]["own"] = {"20260317": {"summary": "Swim gala", "rrule": None}}
    request = calendar._request

    async def second_fails(conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        calendar.refuse = {"calendar/event/delete"} if calendar.calls else set()
        return await request(conn, message, timeout)

    calendar._request = second_fails  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="^unconfirmed$"):
        calendar.run(**calendar.ask("delete", "2026-03-10", scope="future"))
    assert calendar.dates("Swim gala") == [] and "2026-03-10" in calendar.dates("Swim class")
    calendar.refuse, calendar._request = set(), request  # type: ignore[method-assign]
    calendar.done("delete", "2026-03-10", scope="future")
    assert calendar.dates("Swim class") == [day for day in TUESDAYS if day < "2026-03-10"]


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
    winter = [row["recurrence_id"] for row in calendar.rows() if "20251101" < row["recurrence_id"] < "20260215"]
    event["gone"] = set(winter)
    assert len(winter) > 25
    event["own"] = {"20260317": {"summary": "Swim gala", "start": "2026-03-19T17:00:00-04:00", "end": "2026-03-19T18:00:00-04:00", "rrule": None}}
    body = calendar.ask("edit", "2026-03-19", of="Swim gala", scope="all", start="2026-03-17", end="2026-03-17")
    assert body["form"]["repeat"] == "KEEP"
    body["form"]["title"] = "Diving class"
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.dates("Swim class") == [] and len(calendar.kept[TARGET]) == 1
    assert calendar.dates("Diving class")[:2] == ["2025-09-02", "2025-09-06"]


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
    assert calendar.run(**body) == {"confirmed": False}
    assert "The old event stays" in calendar.said and calendar.writes == ["call_service"]
    # Asking again only looks. When it has come, the old one goes.
    assert calendar.run(**body) == {"confirmed": False}
    assert calendar.writes == ["call_service"]
    calendar.acks, calendar.hidden = True, set()
    assert calendar.run(**body) == {"confirmed": True}
    assert calendar.writes == ["call_service", "calendar/event/delete"] and not calendar.sent
    assert calendar.dates("Swim class") == TUESDAYS


def test_an_old_event_that_does_not_go_is_named_and_a_second_try_adds_nothing() -> None:
    calendar = weekly()
    calendar.refuse = {"calendar/event/delete"}
    body = calendar.ask("edit", "2026-03-17", to="19:00")
    assert calendar.run(**body) == {"confirmed": False}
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
    assert calendar.run(**party) == {"confirmed": False}
    calendar.refuse = set()
    calendar.done("edit", "2026-03-17", to="19:00")
    assert calendar.run(**party) == {"confirmed": True}, calendar.said
    assert calendar.dates("Party") == ["2026-03-17"] and not calendar.sent


@pytest.mark.parametrize("flags", [GOOGLE, LOCAL])
@pytest.mark.parametrize("scope", ["one", "all"])
def test_very_long_notes_stay_when_something_else_changes(scope: str, flags: int) -> None:
    calendar = weekly(flags)
    notes = calendar.kept[TARGET]["class"]["description"] = "Bring a towel\n" * 800
    calendar.done("edit", "2026-03-17", scope=scope, to="19:00")
    assert {row["description"].strip() for row in calendar.rows()} == {notes.strip()} and len(notes) > 8192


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
    assert calendar.said == " ".join(f"{label}: Not saved. The calendar does not answer. Try again." for label in ("Family", "Hot tub"))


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
    ("word " * 300, "Something else", "longer than this display shows"),
])
def test_notes_that_are_not_shown_in_full_are_never_cut_by_a_change(held: str, notes: str, words: str) -> None:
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
