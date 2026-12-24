"""Seven-day calendar feed (OP1156): parsing, projection, gateway lifecycle and loopback HTTP.

Everything is synthetic: invented entity IDs, labels and events. The HTTP tests talk only
to an in-process server on 127.0.0.1; nothing reaches an external host.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import pytest

from panel_gateway.calendar_feed import (
    HOME_ZONE,
    CalendarFetchError,
    CalendarLimits,
    HttpCalendarFetcher,
    parse_events,
    project_source,
    window,
)
from panel_gateway.clock import Clock
from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from tests.fakes import SYNTHETIC_HA_TOKEN, PanelClient
from tests.harness import Harness, async_test, of_type

CAL = "calendar.synthetic_family"
CAL_B = "calendar.synthetic_school"
TEMP = "sensor.synthetic_temp"
LIGHT = "light.synthetic_lamp"
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
CAL_ATTRS = ["message", "start_time", "end_time"]
# 10:00 in New York on 2026-12-14 (EST, UTC-5)
NOW = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
SERVICE_TITLE = "Panel > Zone > Service"
SERVICE_DISPLAY = "Panel › Zone › Service"
UNSAFE_SERVICE_TITLES = (
    "Panel>Zone>Service", "Panel  > Zone", "Panel >  > Service", "Panel > Zone> Service", "Panel > Zone >Service", "Panel < Zone > Service",
    "Panel > Zone > <b>Service</b>", "Panel > Zone > https://example.invalid",
    "Panel > Zone > calendar.synthetic_family", "Panel > Zone > A\u202eB",
)


def _item(fid: str, entity: str, group: str, attributes: list[str], label: str) -> dict[str, Any]:
    return {"id": fid, "entity": entity, "label": label, "group": group, "attributes": attributes}


def binding(cal_attrs: list[str] | None = None, second: bool = False) -> dict[str, Any]:
    home = [
        _item("item_001", TEMP, "weather", ["temperature"], "Outside"),
        _item("item_002", CAL, "calendar", CAL_ATTRS if cal_attrs is None else cal_attrs, "Family"),
    ]
    if second:
        home.append(_item("item_003", CAL_B, "calendar", CAL_ATTRS, "School"))
    views: dict[str, list[dict[str, Any]]] = {"home": home}
    for n, view_id in enumerate(VIEW_IDS[1:], start=10):
        views[view_id] = [_item(f"item_{n:03d}", LIGHT, "lights", ["brightness"], "Lamp")]
    return {"version": 1, "views": views}


def ev(start: str, end: str, summary: object = "Event", **extra: object) -> dict[str, Any]:
    def point(v: str) -> dict[str, str]:
        return {"date": v} if len(v) == 10 else {"dateTime": v}

    return {"summary": summary, "start": point(start), "end": point(end), **extra}


def body(events: list[dict[str, Any]]) -> bytes:
    return json.dumps(events).encode()


SAMPLE = [
    ev("2026-12-14T07:00:00-05:00", "2026-12-14T08:00:00-05:00", "Ended"),  # over: dropped
    ev("2026-12-16T18:00:00-05:00", "2026-12-16T19:00:00-05:00", "Recital"),
    ev("2026-12-14", "2026-12-15", "Holiday"),
    ev(
        "2026-12-14T14:30:00Z", "2026-12-14T16:00:00Z", "Dentist",
        description="private note", location="1 Private Rd", uid="uid-1", rrule="FREQ=DAILY",
    ),
    ev("2026-12-21T00:00:00-05:00", "2026-12-21T01:00:00-05:00", "Next week"),  # window end is exclusive
    ev("2026-12-13", "2026-12-14", "Yesterday"),  # all-day end is exclusive
]


def _project(events: list[dict[str, Any]], now: datetime = NOW, max_entries: int = 12) -> dict[str, Any]:
    _, start, end = window(now)
    return project_source("item_002", "Family", parse_events(body(events), start, end), now, max_entries, {})


# --- window, parsing and projection -------------------------------------------------------


def test_window_is_seven_new_york_dates_including_today() -> None:
    today, start, end = window(NOW)
    assert str(today) == "2026-12-14"
    assert start.isoformat() == "2026-12-14T00:00:00-05:00"
    assert end.isoformat() == "2026-12-21T00:00:00-05:00"
    # 03:00 UTC on the 15th is still the 14th in New York
    assert str(window(datetime(2026, 12, 15, 3, 0, tzinfo=UTC))[0]) == "2026-12-14"


@pytest.mark.parametrize(
    ("now", "start", "end"),
    [
        # spring forward on 2026-03-08: the window spans 167 hours
        (datetime(2026, 3, 5, 17, tzinfo=UTC), "2026-03-05T00:00:00-05:00", "2026-03-12T00:00:00-04:00"),
        # fall back on 2026-11-01: the window spans 169 hours
        (datetime(2026, 10, 29, 16, tzinfo=UTC), "2026-10-29T00:00:00-04:00", "2026-11-05T00:00:00-05:00"),
    ],
)
def test_window_respects_dst(now: datetime, start: str, end: str) -> None:
    _, s, e = window(now)
    assert (s.isoformat(), e.isoformat()) == (start, end)


def test_dst_event_times_are_sent_with_their_own_local_offset() -> None:
    now = datetime(2026, 3, 7, 17, tzinfo=UTC)  # Saturday before spring forward
    model = _project([ev("2026-03-09T13:00:00Z", "2026-03-09T14:00:00Z", "After DST")], now)
    (value,) = model.values()
    assert value["attributes"]["start_time"] == "2026-03-09T09:00:00-04:00"


def test_mixed_entries_have_the_exact_wire_shape_and_order() -> None:
    model = _project(SAMPLE)
    values = list(model.values())
    assert [v["attributes"].get("message") for v in values] == ["Holiday", "Dentist", "Recital"]
    assert all(KEY_RE.match(k) and k.startswith("cal_") for k in model)
    assert values[0] == {
        "label": "Family", "group": "calendar", "kind": "calendar", "state": "on",
        "attributes": {"start_time": "2026-12-14", "end_time": "2026-12-15", "message": "Holiday"},
    }
    assert values[1] == {
        "label": "Family", "group": "calendar", "kind": "calendar", "state": "on",
        "attributes": {
            "start_time": "2026-12-14T09:30:00-05:00", "end_time": "2026-12-14T11:00:00-05:00", "message": "Dentist",
            "recurring": True,
        },
    }
    assert values[2]["state"] == "off"
    text = json.dumps(model)
    for leaked in ("private note", "Private Rd", "uid-1", "FREQ", "Ended", "Next week", "Yesterday", CAL):
        assert leaked not in text


@pytest.mark.parametrize(
    ("extra", "marked"),
    [
        ({"rrule": "FREQ=WEEKLY;BYDAY=MO"}, True),
        ({"recurrence_id": "20261215T090000"}, True),
        ({"rrule": None, "recurrence_id": "20261215"}, True),
        ({}, False),
        ({"rrule": None, "recurrence_id": None}, False),
        ({"rrule": "", "recurrence_id": "  "}, False),
        ({"rrule": True, "recurrence_id": {"rrule": "FREQ=DAILY"}}, False),
        ({"rrule": ["FREQ=DAILY"], "recurring": True}, False),
    ],
)
def test_a_repeating_event_sends_a_flag_and_never_its_rule(extra: dict[str, object], marked: bool) -> None:
    plain = _project([ev("2026-12-15", "2026-12-16", "Class")])
    model = _project([ev("2026-12-15", "2026-12-16", "Class", **extra)])
    (value,) = model.values()
    assert value["attributes"].get("recurring") is (True if marked else None)
    assert set(value["attributes"]) - {"recurring"} == {"start_time", "end_time", "message"}
    assert list(model) == list(plain)  # the flag never changes a key
    assert "FREQ" not in json.dumps(model) and "20261215" not in json.dumps(model)


def test_keys_are_stable_unique_and_avoid_taken_ids() -> None:
    twins = [ev("2026-12-15", "2026-12-16", "Same"), ev("2026-12-15", "2026-12-16", "Same")]
    first, again = _project(twins), _project(list(reversed(twins)))
    assert list(first) == list(again) and len(first) == 2
    _, start, end = window(NOW)
    events = parse_events(body(twins), start, end)
    taken = dict.fromkeys(first)
    moved = project_source("item_002", "Family", events, NOW, 12, taken)
    assert len(moved) == 2 and not set(moved) & set(first)
    other = project_source("item_003", "Family", events, NOW, 12, {})
    assert not set(other) & set(first)


def test_empty_source_is_off_without_message_or_times() -> None:
    assert _project([]) == {
        "item_002": {"label": "Family", "group": "calendar", "kind": "calendar", "state": "off", "attributes": {}}
    }
    assert list(_project([SAMPLE[0]])) == ["item_002"]  # only ended events


def test_overflow_is_bounded_and_honest() -> None:
    events = [ev(f"2026-12-{d:02d}T{h:02d}:00:00-05:00", f"2026-12-{d:02d}T{h:02d}:30:00-05:00") for d in (15, 16, 17) for h in (9, 10, 11, 12, 13)]
    model = _project(events, max_entries=12)
    assert len(model) == 12
    last = list(model.values())[-1]
    assert last["attributes"] == {"message": "4 more this week"} and last["state"] == "off"


def test_week_displays_spaced_title_separators_as_chevrons() -> None:
    (value,) = _project([ev("2026-12-15", "2026-12-16", SERVICE_TITLE)]).values()
    assert value["attributes"]["message"] == SERVICE_DISPLAY


def test_a_very_long_title_is_cut_and_not_hidden() -> None:
    (value,) = _project([ev("2026-12-15", "2026-12-16", "Panel > Zone > " + "word" * 40)]).values()
    shown = value["attributes"]["message"]
    assert shown.startswith("Panel › Zone › word") and shown.endswith("…") and len(shown) == 120


@pytest.mark.parametrize(
    "summary",
    [
        "mailto:private-inbox", "/api/private", "javascript:x", "<b>x</b>", "see https://x.invalid",
        "www.example.test", "calendar.synthetic_family", "a" + chr(0x202E) + "b", "a\x00b", "x" * 121 + "https://example.invalid",
        7, None, "  ", *UNSAFE_SERVICE_TITLES,
    ],
)
def test_untrusted_summary_is_dropped_but_the_event_stays(summary: object) -> None:
    (value,) = _project([ev("2026-12-15", "2026-12-16", summary)]).values()
    assert "message" not in value["attributes"] and value["label"] == "Family"


@pytest.mark.parametrize(
    "payload",
    [
        b"{}",
        b"[1]",
        b"not json",
        b"\xff\xfe",
        b'[{"summary":"x","start":{"dateTime":"2026-12-15T09:00:00"},"end":{"dateTime":"2026-12-15T10:00:00"}}]',
        b'[{"summary":"x","start":{"date":"2026-12-15"},"end":{"dateTime":"2026-12-15T10:00:00-05:00"}}]',
        b'[{"summary":"x","start":{"date":"20261215"},"end":{"date":"20261216"}}]',
        b'[{"summary":"x","start":{"date":"2026-02-30"},"end":{"date":"2026-03-01"}}]',
        b'[{"summary":"x","start":{"date":"2026-12-16"},"end":{"date":"2026-12-15"}}]',
        b'[{"summary":"x","start":{"date":"2026-12-15","dateTime":"2026-12-15T10:00:00-05:00"},"end":{"date":"2026-12-16"}}]',
        b'[{"summary":"x","start":{"date":"2026-12-15"}}]',
        b'[{"summary":NaN,"start":{"date":"2026-12-15"},"end":{"date":"2026-12-16"}}]',
    ],
)
def test_malformed_replies_fail_whole(payload: bytes) -> None:
    _, start, end = window(NOW)
    with pytest.raises(CalendarFetchError):
        parse_events(payload, start, end)


def test_too_many_events_fail() -> None:
    _, start, end = window(NOW)
    with pytest.raises(CalendarFetchError):
        parse_events(body([ev("2026-12-15", "2026-12-16")] * 6), start, end, max_events=5)


# --- gateway integration --------------------------------------------------------------------


class Wall:
    """The time of day. It stands still until a test sets it, or lets it go with the clock."""

    def __init__(self) -> None:
        self.now = NOW
        self.clock: Clock | None = None
        self.since = 0.0

    def go(self, now: datetime, clock: Clock) -> None:
        self.now, self.clock, self.since = now, clock, clock.now()

    def __call__(self) -> datetime:
        return self.now + timedelta(seconds=self.clock.now() - self.since) if self.clock else self.now


class FakeFetcher:
    def __init__(self, reply: bytes | BaseException = b"[]") -> None:
        self.reply: bytes | BaseException = reply
        self.calls: list[tuple[str, str, str]] = []
        self.gate: asyncio.Event | None = None
        self.cancelled = 0

    async def fetch(self, entity_id: str, start: str, end: str) -> bytes:
        self.calls.append((entity_id, start, end))
        reply = self.reply
        try:
            if self.gate is not None:
                await self.gate.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        if isinstance(reply, BaseException):
            raise reply
        return reply


class CalHarness(Harness):
    def __init__(self, fetcher: FakeFetcher, states: dict[str, str] | None = None, **kw: Any) -> None:
        super().__init__(states=states or {TEMP: "20", CAL: "off", CAL_B: "off", LIGHT: "on"}, policy=load_policy(kw.pop("data", binding())))
        self.wall = Wall()
        self.fetcher = fetcher
        self.ha.attributes[CAL] = {"message": "Old next", "start_time": "2026-12-15 08:00:00", "end_time": "2026-12-15 09:00:00", "location": "x"}
        self.gateway = Gateway(
            self.config, transport=self.ha, clock=self.clock, rng=random.Random(7),
            calendar_fetcher=fetcher, calendar_wall=self.wall, calendar_limits=kw.pop("limits", None),
        )
        self.app = create_app(self.gateway)


def _cal_keys(model: dict[str, Any]) -> list[str]:
    return sorted(k for k, v in model.items() if v["group"] == "calendar")


def _apply(model: dict[str, Any], msgs: list[dict[str, Any]]) -> dict[str, Any]:
    for m in msgs:
        if m["type"] == "snapshot":
            model = dict(m["model"])
        elif m["type"] == "diff":
            for k in m["removed"]:
                model.pop(k, None)
            model.update(m["changes"])
    return model


ORIGINAL = {
    "label": "Family", "group": "calendar", "kind": "calendar", "state": "off",
    "attributes": {"message": "Old next", "start_time": "2026-12-15 08:00:00", "end_time": "2026-12-15 09:00:00"},
    "facts": [["Message", "Old next"], ["Starts", "2026-12-15 08:00:00", "time"], ["Ends", "2026-12-15 09:00:00", "time"]],
}


def _week_titles(entry: dict[str, Any]) -> list[str]:
    return [event["title"] for calendar in entry["week"]["calendars"] for event in calendar["events"]]


def _card(model: dict[str, Any]) -> list[tuple[str, str]]:
    """What the calendar's card on Home says: the title and the time of every row."""
    (card,) = [v["agenda"] for v in model.values() if "agenda" in v]
    return [(row["title"], row["when"]) for day in card["days"] for row in day["rows"]]


def _is_original(entry: dict[str, Any]) -> bool:
    """The entity's own event is back. It is also the only one on the card and in the week that stands in for the calendar."""
    drawn = {"week": 0, "agenda": 0}
    return {**entry, **drawn} == {**ORIGINAL, **drawn} and _week_titles(entry) == ["Old next"] == [title for title, _ in _card({"": entry})]


@async_test
async def test_feed_replaces_the_source_without_blocking_the_first_snapshot() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()  # the read hangs until released
    async with CalHarness(fetcher) as h:
        c = await h.client()
        msgs = await h.tick(c, 1)
        (snap,) = of_type(msgs, "snapshot")
        assert snap["available"] is True and _is_original(snap["model"]["item_002"])
        assert len(fetcher.calls) == 1
        entity, start, end = fetcher.calls[0]
        assert (entity, start, end) == (CAL, "2026-12-14T00:00:00-05:00", "2026-12-21T00:00:00-05:00")
        fetcher.gate.set()
        model = _apply(snap["model"], await h.tick(c, 1))
        assert "item_002" not in model and len(_cal_keys(model)) == 3
        assert model["item_001"] == snap["model"]["item_001"]
        weeks = [v for v in model.values() if "week" in v]
        assert len(weeks) == 1 and sorted(_week_titles(weeks[0])) == sorted(v["attributes"]["message"] for v in model.values() if v["group"] == "calendar")
        assert all(set(v["attributes"]) <= {"message", "start_time", "end_time", "recurring"} for v in model.values() if v["group"] == "calendar")
        # The events come after every other row, and each has its list for the sheet as well.
        assert all(["Starts", model[key]["attributes"]["start_time"]] in [fact[:2] for fact in model[key]["facts"]] for key in _cal_keys(model))


@async_test
async def test_one_shared_read_for_many_displays_and_none_for_rooms() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher) as h:
        room = await h.client(view="rooms/shed")
        await h.tick(room, 120)
        assert fetcher.calls == []  # Home not open anywhere: outside the effective scope
        await room.disconnect()
        a = await h.client(request_id="r-a")
        b = await h.client(request_id="r-b")
        await h.tick(a, 2)
        assert [c[0] for c in fetcher.calls] == [CAL]
        model = _apply({}, b.drain())
        assert len(_cal_keys(model)) == 3


@async_test
async def test_repeated_polls_follow_the_refresh_interval_and_day_rollover() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    limits = CalendarLimits(refresh_interval=300, retry_interval=60, poll_interval=30)
    async with CalHarness(fetcher, limits=limits) as h:
        c = await h.client()
        await h.tick(c, 200, step=5)
        assert len(fetcher.calls) == 1
        await h.tick(c, 130, step=5)
        assert len(fetcher.calls) == 2
        # Midnight in New York: today's window is read at once.
        h.wall.now = datetime(2026, 12, 15, 5, 0, 30, tzinfo=UTC)
        await h.tick(c, 35, step=5)
        assert len(fetcher.calls) == 3 and fetcher.calls[-1][1:] == ("2026-12-15T00:00:00-05:00", "2026-12-22T00:00:00-05:00")


async def _second(h: CalHarness, displays: list[PanelClient], models: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """One second for every display, and the card that they all show then."""
    await h.clock.advance(1)
    for index, display in enumerate(displays):
        news = display.drain()
        models[index] = _apply(models[index], news)
        for heartbeat in of_type(news, "heartbeat"):
            await display.send(heartbeat)
    cards = [_card(model) for model in models]
    assert cards == cards[:1] * len(displays)
    return cards[0]


@pytest.mark.parametrize("fails", [False, True], ids=["answered", "failed"])
@async_test
async def test_at_midnight_every_display_turns_to_the_new_day_without_a_gap(fails: bool) -> None:
    fetcher = FakeFetcher(body([*SAMPLE, ev("2026-12-14T23:00:00-05:00", "2026-12-15T00:00:00-05:00", "Late show")]))
    async with CalHarness(fetcher) as h:
        h.wall.go(datetime(2026, 12, 14, 23, 59, 50, tzinfo=HOME_ZONE), h.clock)
        displays = [await h.client(request_id=name) for name in ("r-1", "r-2")]
        models: list[dict[str, Any]] = [{}, {}]
        assert await _second(h, displays, models) == [("Holiday", "All day"), ("Late show", "until 12 AM"), ("Recital", "6 – 7 PM")]
        # Nothing answers for now. What yesterday's reading says of the new day shows at once, and nothing that is over.
        fetcher.reply = CalendarFetchError("status") if fails else body([ev("2026-12-21", "2026-12-22", "Seventh day")])
        fetcher.gate = asyncio.Event()
        while h.wall() < datetime(2026, 12, 15, 0, 0, 8, tzinfo=HOME_ZONE):
            card = await _second(h, displays, models)
            assert "item_002" not in models[0]
            assert [title for title, _ in card] == (["Recital"] if h.wall().astimezone(HOME_ZONE).day == 15 else ["Holiday", "Late show", "Recital"])
        assert [start for _, start, _ in fetcher.calls] == ["2026-12-14T00:00:00-05:00", "2026-12-15T00:00:00-05:00"]
        fetcher.gate.set()
        # Its answer takes the place of yesterday's reading, and so does its failure.
        assert await _second(h, displays, models) == ([("Old next", "8 – 9 AM")] if fails else [("Seventh day", "All day")])


@async_test
async def test_the_card_says_at_once_when_an_event_begins_and_when_it_ends() -> None:
    fetcher = FakeFetcher(body([ev("2026-12-14T10:00:20-05:00", "2026-12-14T10:01:10-05:00", "Call"), ev("2026-12-16", "2026-12-17", "Trip")]))
    async with CalHarness(fetcher) as h:
        h.wall.go(NOW, h.clock)
        displays = [await h.client(request_id=name) for name in ("r-1", "r-2")]
        models: list[dict[str, Any]] = [{}, {}]
        said = [(round((h.wall() - NOW).total_seconds()), [when for _, when in await _second(h, displays, models)]) for _ in range(80)]
        turns = [now for before, now in pairwise(said) if before[1] != now[1]]
        assert said[0][1] == ["10 – 10:01 AM", "All day"]
        # To the second, though no reading has changed. A pair is made of the time before a second and the card after it.
        assert turns == [(19, ["until 10:01 AM", "All day"]), (69, ["All day"])]
        assert len(fetcher.calls) == 1


@async_test
async def test_failure_drops_old_events_and_restores_the_entity_reading(caplog: pytest.LogCaptureFixture) -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    limits = CalendarLimits(refresh_interval=60, retry_interval=60, poll_interval=30)
    async with CalHarness(fetcher, limits=limits) as h:
        c = await h.client()
        model = _apply({}, await h.tick(c, 2))
        assert len(_cal_keys(model)) == 3
        fetcher.reply = CalendarFetchError("status")
        with caplog.at_level(logging.INFO, logger="panel_gateway.calendar"):
            model = _apply(model, await h.tick(c, 65, step=5))
        assert _cal_keys(model) == ["item_002"] and _is_original(model["item_002"])
        logs = " ".join(r.getMessage() for r in caplog.records)
        assert "reason=status" in logs and CAL not in logs and "synthetic" not in logs
        fetcher.reply = b"not json"
        await h.tick(c, 65, step=5)
        assert h.gateway.calendar is not None and h.gateway.calendar.failures == 2


@pytest.mark.parametrize(
    "failure",
    [CalendarFetchError("untrusted reason"), type("UntrustedExceptionName", (Exception,), {})()],
)
@async_test
async def test_fetcher_exception_details_are_never_logged(
    failure: Exception, caplog: pytest.LogCaptureFixture,
) -> None:
    async with CalHarness(FakeFetcher(failure)) as h:
        with caplog.at_level(logging.INFO, logger="panel_gateway.calendar"):
            c = await h.client()
            await h.tick(c, 1)
        messages = [r.getMessage() for r in caplog.records if r.name == "panel_gateway.calendar"]
        assert messages == ["calendar read failed reason=fetch"]


@async_test
async def test_timeout_is_bounded_and_falls_back() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    limits = CalendarLimits(fetch_timeout=10, retry_interval=60, poll_interval=30)
    async with CalHarness(fetcher, limits=limits) as h:
        c = await h.client()
        model = _apply({}, await h.tick(c, 12))
        assert fetcher.cancelled == 1 and _is_original(model["item_002"])
        assert h.gateway.calendar is not None and h.gateway.calendar.failures == 1


@async_test
async def test_unavailable_source_is_not_read_and_never_shows_cached_events() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher, states={TEMP: "20", CAL: "unavailable", LIGHT: "on"}) as h:
        c = await h.client()
        model = _apply({}, await h.tick(c, 40, step=5))
        assert fetcher.calls == [] and "item_002" in model and model["item_002"]["state"] is None
        h.ha.set_state(CAL, "off")
        model = _apply(model, await h.tick(c, 2))
        assert len(fetcher.calls) == 1 and len(_cal_keys(model)) == 3
        h.ha.set_state(CAL, "unknown")
        model = _apply(model, await h.tick(c, 2))
        assert _cal_keys(model) == ["item_002"] and model["item_002"]["state"] is None


@async_test
async def test_reconnect_needs_a_fresh_read() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher) as h:
        c = await h.client()
        await h.tick(c, 2)
        h.ha.go_down()
        fetcher.gate = asyncio.Event()
        await h.tick(c, 1)
        h.ha.up = True
        model = _apply({}, await h.tick(c, 10))
        assert _is_original(model["item_002"])  # the old connection's reading is not recovered
        fetcher.gate.set()
        model = _apply(model, await h.tick(c, 2))
        assert len(_cal_keys(model)) == 3 and len(fetcher.calls) == 2


@async_test
async def test_attributes_must_be_declared_for_the_feed() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher, data=binding(cal_attrs=["message"])) as h:
        assert h.gateway.calendar is None
        c = await h.client()
        await h.tick(c, 40, step=5)
        assert fetcher.calls == []


@async_test
async def test_stop_cancels_a_read_and_ignores_its_late_result() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    h = CalHarness(fetcher, data=binding(second=True))
    async with h:
        c = await h.client()
        await h.tick(c, 1)
        assert len(fetcher.calls) == 1
        feed = h.gateway.calendar
        assert feed is not None
    assert fetcher.cancelled == 1 and feed._task is None and feed._readings == {}
    fetcher.gate.set()
    await asyncio.sleep(0)
    assert feed._readings == {}


@async_test
async def test_late_result_after_leaving_home_is_discarded() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with CalHarness(fetcher) as h:
        c = await h.client()
        await h.tick(c, 1)
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        await h.tick(c, 1)
        fetcher.gate.set()
        await h.tick(c, 1)
        assert h.gateway.calendar is not None and h.gateway.calendar._readings == {}


@pytest.mark.parametrize("leave_scope", [True, False], ids=["scope", "usability"])
@async_test
async def test_reentry_reads_again_and_only_a_room_visit_keeps_the_previous_events(leave_scope: bool) -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher) as h:
        c = await h.client()
        await h.tick(c, 1)
        feed = h.gateway.calendar
        assert feed is not None and CAL in feed._readings
        fetcher.gate = asyncio.Event()
        if leave_scope:
            await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        else:
            h.ha.set_state(CAL, "unavailable")
        await h.tick(c, 1)
        assert (CAL in feed._readings) is leave_scope and CAL not in feed._attempts

        if leave_scope:
            await c.send({"type": "view", "viewId": "home", "requestId": "r-return"})
        else:
            h.ha.set_state(CAL, "off")
        msgs = await h.tick(c, 1)
        model = _apply({}, msgs) if leave_scope else h.gateway.project("home")
        assert (len(_cal_keys(model)) == 3) is leave_scope, "the first answer to Home already has the events"
        assert leave_scope or _is_original(model["item_002"])
        assert [call[0] for call in fetcher.calls] == [CAL, CAL]

        # Whatever the new read says replaces them: a failure leaves the entity's own state.
        fetcher.gate.set()
        fetcher.reply = CalendarFetchError("status")
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room-2"})
        await h.tick(c, 1)
        await c.send({"type": "view", "viewId": "home", "requestId": "r-return-2"})
        await h.tick(c, 1)
        assert _is_original(h.gateway.project("home")["item_002"]) and CAL not in feed._readings


@async_test
async def test_a_long_visit_to_a_room_comes_back_to_the_same_card_until_the_new_read_answers() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher) as h:
        c = await h.client()
        assert h.gateway.calendar is not None
        limits = h.gateway.calendar.limits
        before = _cal_keys(_apply({}, await h.tick(c, 1)))
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        await h.tick(c, 2 * limits.max_age, step=5)
        fetcher.gate = asyncio.Event()
        await c.send({"type": "view", "viewId": "home", "requestId": "r-return"})
        await h.tick(c, 1)
        assert _cal_keys(h.gateway.project("home")) == before and len(before) == 3
        await h.tick(c, limits.fetch_timeout)
        assert _is_original(h.gateway.project("home")["item_002"]), "a read without an answer ends them"


@pytest.mark.parametrize("ends", ["unusable", "reconnect", "midnight"])
@async_test
async def test_events_kept_behind_a_room_end_with_their_source_connection_and_day(ends: str) -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher) as h:
        c = await h.client()
        await h.tick(c, 1)
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        room = _apply({}, await h.tick(c, 1))
        assert _cal_keys(room) == [] and _cal_keys(h.gateway.project("rooms/shed")) == [], "never sent to a room"
        fetcher.gate = asyncio.Event()
        if ends == "unusable":
            h.ha.states[CAL] = "unavailable"
        elif ends == "reconnect":
            h.ha.go_down()
            await h.tick(c, 1)
            h.ha.up = True
            await h.tick(c, 10)
        else:
            h.wall.now += timedelta(days=1)
        await c.send({"type": "view", "viewId": "home", "requestId": "r-return"})
        await h.tick(c, 1)
        model = h.gateway.project("home")
        assert _cal_keys(model) == ["item_002"]
        assert model["item_002"]["state"] == (None if ends == "unusable" else "off")
        if ends == "unusable":  # nor once it is usable again
            h.ha.set_state(CAL, "off")
            await h.tick(c, 1)
            assert _is_original(h.gateway.project("home")["item_002"])


@pytest.mark.parametrize("leave_scope", [True, False], ids=["scope", "usability"])
@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
@async_test
async def test_inflight_result_from_before_reentry_cannot_restore_events_or_backoff(
    leave_scope: bool, fails: bool,
) -> None:
    stale: bytes | Exception = CalendarFetchError("status") if fails else body(SAMPLE)
    fetcher = FakeFetcher(stale)
    first = fetcher.gate = asyncio.Event()
    async with CalHarness(fetcher) as h:
        c = await h.client()
        await h.tick(c, 1)
        assert [call[0] for call in fetcher.calls] == [CAL]
        if leave_scope:
            await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        else:
            h.ha.set_state(CAL, "unknown")
        await h.tick(c, 1)

        fetcher.reply = body([ev("2026-12-15", "2026-12-16", "New event")])
        fetcher.gate = asyncio.Event()
        if leave_scope:
            await c.send({"type": "view", "viewId": "home", "requestId": "r-return"})
        else:
            h.ha.set_state(CAL, "off")
        await h.tick(c, 1)
        first.set()
        await h.tick(c, 1)
        feed = h.gateway.calendar
        assert feed is not None and CAL not in feed._attempts
        assert _is_original(h.gateway.project("home")["item_002"])
        assert [call[0] for call in fetcher.calls] == [CAL, CAL]

        fetcher.gate.set()
        await h.tick(c, 1)
        calendar = _cal_keys(h.gateway.project("home"))
        assert len(calendar) == 1
        assert h.gateway.project("home")[calendar[0]]["attributes"]["message"] == "New event"


@pytest.mark.parametrize("leave_scope", [True, False], ids=["scope", "usability"])
@async_test
async def test_queued_source_is_rechecked_before_starting_its_request(leave_scope: bool) -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with CalHarness(fetcher, data=binding(second=True)) as h:
        c = await h.client()
        await h.tick(c, 1)
        assert [call[0] for call in fetcher.calls] == [CAL]
        if leave_scope:
            await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        else:
            h.ha.set_state(CAL_B, "unavailable")
        await h.tick(c, 1)
        fetcher.gate.set()
        await h.tick(c, 1)
        assert [call[0] for call in fetcher.calls] == [CAL]


@async_test
async def test_only_calendar_sources_are_fed_and_both_sources_are_read() -> None:
    fetcher = FakeFetcher(body([ev("2026-12-15", "2026-12-16", "Shared")]))
    async with CalHarness(fetcher, data=binding(second=True)) as h:
        c = await h.client()
        model = _apply({}, await h.tick(c, 3))
        assert sorted(x[0] for x in fetcher.calls) == [CAL, CAL_B]
        labels = sorted(v["label"] for v in model.values() if v["group"] == "calendar")
        assert labels == ["Family", "School"] and len(set(_cal_keys(model))) == 2
        (week,) = [v["week"] for v in model.values() if "week" in v]
        assert [(row["label"], [event["title"] for event in row["events"]]) for row in week["calendars"]] == [("Family", ["Shared"]), ("School", ["Shared"])]


# --- loopback HTTP transport ----------------------------------------------------------------

Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def _serve(reply: bytes, delay: float = 0.0) -> tuple[asyncio.Server, int, list[bytes]]:
    seen: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append(await reader.readuntil(b"\r\n\r\n"))
        if delay:
            await asyncio.sleep(delay)
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], seen


def _http(status: str, payload: bytes, *headers: str) -> bytes:
    head = "\r\n".join([f"HTTP/1.1 {status}", *headers, "", ""]).encode()
    return head + payload


async def _fetch(reply: bytes, delay: float = 0.0, **kw: Any) -> tuple[bytes, list[bytes]]:
    server, port, seen = await _serve(reply, delay)
    try:
        fetcher = HttpCalendarFetcher(f"ws://127.0.0.1:{port}/api/websocket", lambda: SYNTHETIC_HA_TOKEN, **kw)
        return await fetcher.fetch(CAL, "2026-12-14T00:00:00-05:00", "2026-12-21T00:00:00-05:00"), seen
    finally:
        server.close()
        await server.wait_closed()


@async_test
async def test_http_fetch_pins_host_path_and_reads_json() -> None:
    payload = body(SAMPLE)
    got, seen = await _fetch(_http("200 OK", payload, "Content-Type: application/json", f"Content-Length: {len(payload)}"))
    assert got == payload
    request = seen[0].decode()
    first = request.split("\r\n")[0]
    assert first == (
        "GET /api/calendars/calendar.synthetic_family?start=2026-12-14T00%3A00%3A00-05%3A00"
        "&end=2026-12-21T00%3A00%3A00-05%3A00 HTTP/1.1"
    )
    assert f"Authorization: Bearer {SYNTHETIC_HA_TOKEN}" in request and "Connection: close" in request


@async_test
async def test_http_fetch_reads_to_eof_without_length() -> None:
    got, _ = await _fetch(_http("200 OK", b"[]", "Content-Type: application/json; charset=utf-8"))
    assert got == b"[]"


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (_http("302 Found", b"", "Location: http://elsewhere.invalid/"), "redirect"),
        (_http("401 Unauthorized", b"", "Content-Type: application/json"), "status"),
        (_http("200 OK", b"[]", "Content-Type: text/html"), "content_type"),
        (_http("200 OK", b"2\r\n[]\r\n0\r\n\r\n", "Content-Type: application/json", "Transfer-Encoding: chunked"), "encoding"),
        (_http("200 OK", b"[]", "Content-Type: application/json", "Content-Encoding: gzip"), "encoding"),
        (_http("200 OK", b"[]", "Content-Type: application/json", "Content-Length: 99999"), "size"),
        (_http("200 OK", b"[" + b" " * 2000 + b"]", "Content-Type: application/json"), "size"),
        (b"garbage\r\n\r\n", "status"),
    ],
)
@async_test
async def test_http_fetch_refuses_bad_replies(reply: bytes, reason: str) -> None:
    with pytest.raises(CalendarFetchError, match=f"^{reason}$"):
        await _fetch(reply, max_bytes=1024)


@async_test
async def test_http_fetch_times_out() -> None:
    with pytest.raises(CalendarFetchError, match="^timeout$"):
        await _fetch(_http("200 OK", b"[]", "Content-Type: application/json"), delay=1.0, timeout=0.05)


@async_test
async def test_http_fetch_refuses_unsafe_inputs() -> None:
    fetcher = HttpCalendarFetcher("ws://127.0.0.1:9/api/websocket", lambda: "bad token\r\nX: y")
    with pytest.raises(CalendarFetchError, match="^credential$"):
        await fetcher.fetch(CAL, "a", "b")
    with pytest.raises(CalendarFetchError, match="^entity$"):
        await fetcher.fetch("sensor.not_calendar", "a", "b")
    closed = HttpCalendarFetcher("ws://127.0.0.1:9/api/websocket", lambda: SYNTHETIC_HA_TOKEN, timeout=2)
    with pytest.raises(CalendarFetchError, match="^(transport|timeout)$"):
        await closed.fetch(CAL, "a", "b")


@pytest.mark.parametrize(
    "url",
    ["http://h/api/websocket", "ws://h/api/other", "ws://u:p@h/api/websocket", "ws://h/api/websocket?x=1", "ws:///api/websocket"],
)
def test_http_fetcher_requires_the_configured_websocket_url(url: str) -> None:
    with pytest.raises(ValueError):
        HttpCalendarFetcher(url, lambda: SYNTHETIC_HA_TOKEN)


def test_http_fetcher_derives_tls_and_port() -> None:
    f = HttpCalendarFetcher("wss://ha.invalid/api/websocket", lambda: SYNTHETIC_HA_TOKEN)
    assert (f._tls, f._port, f._ssl is not None) == (True, 443, True)
    g = HttpCalendarFetcher("ws://ha.invalid:8123/api/websocket", lambda: SYNTHETIC_HA_TOKEN)
    assert (g._tls, g._port, g._ssl) == (False, 8123, None)


def test_new_york_zone_is_used() -> None:
    assert HOME_ZONE.key == "America/New_York"
    _, start, end = window(datetime(2026, 3, 5, 17, tzinfo=UTC))
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(hours=167)

@async_test
async def test_calendar_entity_fallback_also_sanitizes_titles() -> None:
    async with CalHarness(FakeFetcher(CalendarFetchError("status"))) as harness:
        harness.ha.attributes[CAL]["message"] = "mailto:private-inbox"
        client = await harness.client()
        await harness.tick(client, 1)
        attrs = harness.gateway.project("home")["item_002"]["attributes"]
        assert "message" not in attrs and "start_time" in attrs


@async_test
async def test_state_only_calendar_uses_display_separators() -> None:
    async with CalHarness(FakeFetcher(CalendarFetchError("status"))) as harness:
        harness.ha.attributes[CAL]["message"] = SERVICE_TITLE
        client = await harness.client()
        await harness.tick(client, 1)
        attrs = harness.gateway.project("home")["item_002"]["attributes"]
        assert attrs["message"] == SERVICE_DISPLAY
