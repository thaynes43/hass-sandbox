"""Synthetic HA responses only. No services, credentials or external I/O."""
from __future__ import annotations

import asyncio
import json
import selectors
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest

from panel_gateway import calendar_actions
from panel_gateway.calendar_actions import SERVICES, _asked, _handle
from panel_gateway.calendar_feed import CalendarFetchError
from panel_gateway.card_context import CardContext
from panel_gateway.room_power import item_key
from panel_gateway.upstream import Upstream, UpstreamError

TARGET = "calendar.family"
SOURCES = {name: (label, f"calendar.{name}") for name, (label, _) in calendar_actions._KEYS.items()}
TARGETS = frozenset(entity for _, entity in SOURCES.values())


def test_only_bind_known_home_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not calendar_actions.for_home(TARGETS, None).TARGETS
    monkeypatch.setattr(calendar_actions, "_KEYS", {"family": ("Family", item_key("home", TARGET))})
    module = calendar_actions.for_home(TARGETS, None)
    assert module.TARGETS == {TARGET}
    assert module.FIELDS == {TARGET: frozenset({"supported_features"})}
    ctx = Context(ROW)
    with pytest.raises(ValueError, match="^unavailable$"):
        asyncio.run(module.handle(ctx.card, {"op": "read"}))
    module = calendar_actions.for_home(TARGETS, ctx)
    result = asyncio.run(module.handle(ctx.card, {"op": "read"}))
    assert [source["source"] for source in result["calendars"]] == ["family"]


MONTH = {"start": "2026-03-01", "end": "2026-04-05"}
SLOT = {"start": "2026-03-08", "end": "2026-03-09"}
ROW = {**SLOT, "uid": "opaque-123", "summary": "Picnic"}
DRAFT = {**SLOT, "title": "Lunch", "location": "Park", "notes": "Bring drinks"}
SAVED = {**ROW, "summary": "Lunch", "location": "Park", "description": "Bring drinks"}


def rest_event(row: dict[str, Any]) -> dict[str, Any]:
    event = {**row}
    for field in ("start", "end"):
        if isinstance(point := row.get(field), str):
            event[field] = {"dateTime" if "T" in point else "date": point}
    return event


class FixedClockCard(CardContext):
    # Minutes added by a test. Other tests lend ``now`` to the real card, which has no such field.
    later: ClassVar = [0.0]

    @property
    def now(self) -> float:
        return datetime.fromisoformat("2026-04-01T01:00:00Z").timestamp() + FixedClockCard.later[0] * 60


class Skipping(asyncio.SelectorEventLoop):
    """Real asyncio timers without the waiting: idle time passes at once."""

    def __init__(self) -> None:
        loop = self
        self.ahead = 0.0

        class Selector(selectors.DefaultSelector):
            def select(self, timeout: float | None = None) -> Any:
                loop.ahead += timeout or 0
                return super().select(None if timeout is None else 0)

        super().__init__(Selector())

    def time(self) -> float:
        return super().time() + self.ahead


class Context:
    """Fake REST transport and HA socket behind the production card context."""

    _limits = SimpleNamespace(service_timeout=3.0)
    _conn = object()
    generation = 1

    def __init__(self, *events: dict[str, Any], flags: Any = 7) -> None:
        self.entity_ids = frozenset({TARGET, "calendar.other"})
        self.states = {target: "off" for target in self.entity_ids}
        self.attributes = {TARGET: {"supported_features": flags}}
        self.card_attributes = self.attributes
        self.desired = self.subscribed = self.entity_ids
        self.card = FixedClockCard(
            cast(Upstream, self), 1, lambda: self.active, TARGETS,
            {target: frozenset({"supported_features"}) for target in TARGETS}, SERVICES, TARGETS,
        )
        self.active = True
        self.events = list(events)
        self.after: list[dict[str, Any]] | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: str | None = None
        self.expire = False
        self.sent: dict[str, calendar_actions._Sent] = {}
        # Seconds from the write until the calendar shows it, and whether HA answers in time.
        self.delay = 0.0
        self.acks = True
        self.shows_at: float | None = None
        self.took = 0.0
        self.said = ""
        self.card.later[0] = 0.0

        self.raw: bytes | None = None
        self.reply: dict[str, Any] | None = None

    def controllable(self, target: str) -> bool:
        return self.active and target in self.entity_ids and self.states.get(target) in ("on", "off")

    async def fetch(self, entity_id: str, start: str, end: str) -> bytes:
        assert self.active and entity_id == TARGET
        self.calls.append(("GET", {"start": start, "end": end}))
        if self.fail == "GET":
            raise CalendarFetchError("private details")
        if self.expire:
            self.active = False
        if self.raw is not None:
            return self.raw
        if self.shows_at is not None and self.after is not None and asyncio.get_running_loop().time() >= self.shows_at:
            self.events = self.after
        return json.dumps([rest_event(row) for row in self.events]).encode()

    async def _request(self, conn: object, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert self.active and conn is self._conn and timeout == self._limits.service_timeout
        kind = message["type"]
        self.calls.append((kind, message))
        if self.fail == kind:
            raise UpstreamError("private details")
        if self.reply is not None:
            return self.reply
        self.shows_at = asyncio.get_running_loop().time() + self.delay
        if not self.acks:
            await asyncio.sleep(timeout)
            raise UpstreamError("timeout")
        result = {"context": {"id": "ack-only"}} if kind == "call_service" else None
        return {"type": "result", "success": True, "result": result}

    def run(self, **body: Any) -> dict[str, Any]:
        async def timed() -> dict[str, Any]:
            loop = asyncio.get_running_loop()
            began = loop.time()
            try:
                result = await _handle(self.card, body, SOURCES, self, self.sent)
                self.said = result.pop("text", "")
                return result
            finally:
                self.took = loop.time() - began

        with asyncio.Runner(loop_factory=Skipping) as runner:
            return runner.run(timed())

    def unseen(self, **body: Any) -> None:
        """The change went out and the calendar does not show it. Only a new event may promise to be sent once."""
        if body["op"] == "create":
            assert self.run(**body) == {"confirmed": False, "open": True}
        else:
            with pytest.raises(ValueError, match="^unconfirmed$"):
                self.run(**body)

    @property
    def writes(self) -> list[str]:
        return [kind for kind, _ in self.calls if kind != "GET"]

    def request(self, op: str, index: int = 0) -> dict[str, Any]:
        view = self.run(op="read")["calendars"][0]
        revision = (view if op == "create" else view["events"][index])["revision"]
        self.calls.clear()
        return {"op": op, "source": view["source"], **MONTH, "revision": revision,
                **({"confirm": True} if op == "delete" else {"event": DRAFT})}


def form_of(event: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The form as the display fills it from a row, with what someone changed in it."""
    day = "T" not in event["start"]
    repeat, every, days, ends, limit = ["KEEP", "1", "", "", ""] if event.get("rule") == "KEEP" else event.get("rule", " 1   ").split(" ")
    return {
        **{key: event[key] for key in ("title", "location", "notes")}, "allDay": day, "start": event["start"][:10],
        "end": str(date.fromisoformat(event["end"][:10]) - timedelta(days=day)),
        "from": event["start"][11:16], "to": event["end"][11:16],
        "repeat": repeat, "every": every, "days": [name for name in days.split(",") if name], "ends": ends, "limit": limit, **changes,
    }


NEW = {"title": "Lunch", "location": "", "notes": "", "start": "2026-03-10T12:00", "end": "2026-03-10T13:00"}


def test_contract_and_local_month() -> None:
    ctx = Context({**ROW, "start": "2026-03-08T06:30:00Z", "end": "2026-03-08T07:30:00Z"})
    result = ctx.run(op="read")
    assert result["today"] == "2026-03-31"
    assert result["start"] == MONTH["start"] and result["end"] == MONTH["end"]
    assert ctx.calls == [("GET", {"start": "2026-03-01T00:00:00-05:00", "end": "2026-04-05T00:00:00-04:00"})]
    assert not ctx.card.dispatched
    assert len(result["calendars"]) == 1
    event = result["calendars"][0]["events"][0]
    assert event["start"] == "2026-03-08T01:30:00-05:00"
    assert event["end"] == "2026-03-08T03:30:00-04:00"
    assert TARGET not in json.dumps(result) and ROW["uid"] not in json.dumps(result)
    assert SERVICES == {("calendar", "create_event")}


@pytest.mark.parametrize("body", [
    {"op": []}, {"op": "read", "source": TARGET}, {"op": "read", "start": True},
    {"op": "read", **MONTH, "end": "2026-02-29"}, {"op": "read", **MONTH, "end": "2026-03-01"},
    {"op": "read", **MONTH, "start": "20260301"}, {"op": "read", **MONTH, "end": "2026-04-13"},
    {"op": "read", "start": "9999-01-01", "end": "9999-01-02"},
])
def test_reject_invalid_window_before_read(body: dict[str, Any]) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**body)
    assert not ctx.calls


def test_partial_failure_and_unsafe_details() -> None:
    ctx = Context({**ROW, "description": "https://example.test/private", "location": "sensor.private"},
                  {**ROW, "uid": "other", "summary": "<script>"})
    ctx.entity_ids = TARGETS
    result = ctx.run(op="read", **SLOT)
    assert [source["available"] for source in result["calendars"]] == [True, False, False]
    good, hidden = result["calendars"][0]["events"]
    # A reader learns that something is there. Its text stays on the server.
    assert good["notes"] == good["location"] == "[not shown]"
    assert not hidden["title"] and hidden["revision"] is None
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize("row", [
    {"uid": None}, {"uid": ""}, {"uid": []}, {"uid": " x "}, {"uid": "abc\n"},
    {"uid": None, "id": "not-a-uid"}, {"rrule": "FREQ=DAILY"}, {"recurring_event_id": "series"},
    {"recurrence_id": []}, {"recurrence_id": ""}, {"recurrence_id": False},
])
def test_incomplete_or_invalid_identity_is_read_only(row: dict[str, Any]) -> None:
    event = Context({**ROW, **row}).run(op="read")["calendars"][0]["events"][0]
    assert not event["edit"] and not event["remove"] and event["revision"] is None


def test_duplicate_id_never_resolved_by_position_or_title() -> None:
    ctx = Context(ROW)
    request = ctx.request("delete")
    ctx.events.append(SAVED)
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run(**request)
    assert all(not row["revision"] for row in ctx.run(op="read")["calendars"][0]["events"])
    assert all(service == "GET" for service, _ in ctx.calls)


@pytest.mark.parametrize(("flags", "create", "edit", "remove"), [
    (1, True, False, False), (2, False, False, True), (4, False, True, False),
    (-1, False, False, False), (True, False, False, False), ("7", False, False, False),
])
def test_independent_feature_bits(flags: object, create: bool, edit: bool, remove: bool) -> None:
    view = Context(ROW, flags=flags).run(op="read")["calendars"][0]
    event = view["events"][0]
    assert (view["create"], event["edit"], event["remove"]) == (create, edit, remove)


@pytest.mark.parametrize("patch", [
    {"confirm": 1}, {"confirm": False}, {"source": TARGET}, {"source": "calendar.other"},
    {"source": []}, {"revision": True}, {"uid": "opaque-123"}, {"recurrence_id": "injected"},
    {"service": "delete_event"}, {"op": "update"}, {"event": DRAFT},
])
def test_no_direct_ids_or_unconfirmed_delete(patch: dict[str, Any]) -> None:
    ctx = Context(ROW)
    request = ctx.request("delete")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**{**request, **patch})
    assert not ctx.calls


@pytest.mark.parametrize("patch", [
    {"title": None}, {"title": ""}, {"title": "x" * 1025}, {"notes": "x" * 8193}, {"title": "  "},
    {"location": "https://example.test"}, {"rrule": "FREQ=DAILY"}, {"start": "2026-03-07T08:00"},
    {"end": "2026-03-08"}, {"start": "2026-03-08T02:30", "end": "2026-03-08T03:30"},
    {"start": "2026-11-01T01:30", "end": "2026-11-01T03:30"},
    {"start": "2026-03-08T09:00Z", "end": "2026-03-08T10:00Z"},
])
def test_bad_edit_including_dst_gaps_and_folds(patch: dict[str, Any]) -> None:
    ctx = Context(ROW)
    request = ctx.request("edit")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**{**request, "event": {**DRAFT, **patch}})
    assert not ctx.writes


@pytest.mark.parametrize("op", ["create", "edit", "delete"])
def test_stale_revision_or_expired_epoch_stops_before_write(op: str) -> None:
    ctx = Context(ROW)
    request = ctx.request(op)
    if op != "create":  # A new event has nothing to do with what else has changed.
        ctx.events = [{**ROW, "description": "Changed"}]
        with pytest.raises(ValueError, match="^conflict$"):
            ctx.run(**request)
        ctx.events = [ROW]
    ctx.expire = True
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**request)
    assert {service for service, _ in ctx.calls} == {"GET"}


@pytest.mark.parametrize("op", ["create", "edit", "delete"])
def test_ack_alone_does_not_confirm_or_retry(op: str) -> None:
    ctx = Context(ROW)
    ctx.unseen(**ctx.request(op))
    assert len(ctx.writes) == 1
    assert ctx.calls[0][0] == ctx.calls[-1][0] == "GET"


def test_create_with_exclusive_end_and_no_uid_in_result() -> None:
    ctx = Context()
    ctx.after = [{**SAVED, "uid": None}]
    assert ctx.run(**ctx.request("create")) == {"confirmed": True}
    assert ctx.calls[1] == ("call_service", {
        "type": "call_service", "domain": "calendar", "service": "create_event", "target": {"entity_id": TARGET},
        "service_data": {
            "start_date": SLOT["start"], "end_date": SLOT["end"], "summary": "Lunch",
            "location": "Park", "description": "Bring drinks",
        },
    })
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run(**ctx.request("create"))
    assert len(ctx.calls) == 1


def test_edit_moves_event_and_checks_same_uid_at_destination() -> None:
    ctx = Context(ROW)
    request = ctx.request("edit")
    request["event"] = {**DRAFT, "start": "2026-06-10T18:00", "end": "2026-06-10T19:00"}
    event = {**SAVED, "start": "2026-06-10T22:00:00Z", "end": "2026-06-10T23:00:00Z"}
    ctx.after = [{**event, "uid": "other"}]
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**request)
    ctx = Context(ROW)
    ctx.after = [event]
    assert ctx.run(**request) == {"confirmed": True}
    assert ctx.calls[-2] == ("calendar/event/update", {
        "type": "calendar/event/update", "entity_id": TARGET, "uid": ROW["uid"],
        "event": {
            "summary": "Lunch", "description": "Bring drinks", "location": "Park",
            "dtstart": "2026-06-10T18:00:00-04:00", "dtend": "2026-06-10T19:00:00-04:00",
        },
    })
    assert ctx.calls[-1][1]["start"] == "2026-06-10T00:00:00-04:00"


def test_delete_one_occurrence_only() -> None:
    first = {**ROW, "rrule": "FREQ=DAILY", "recurrence_id": "20260308"}
    second = {**ROW, "rrule": "FREQ=DAILY", "recurrence_id": "20260309",
              "start": "2026-03-09", "end": "2026-03-10"}
    ctx = Context(first, second)
    ctx.after = [second]
    assert ctx.run(**ctx.request("delete")) == {"confirmed": True}
    assert ctx.calls[1] == ("calendar/event/delete", {
        "type": "calendar/event/delete", "entity_id": TARGET, "uid": ROW["uid"], "recurrence_id": "20260308",
    })


def test_service_failure_is_sanitized_without_fallback() -> None:
    ctx = Context(ROW)
    ctx.fail = "calendar/event/update"
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request("edit"))
    assert ctx.writes == ["calendar/event/update"]


def test_unavailable_or_revoked_calendar_never_dispatched() -> None:
    ctx = Context(ROW)
    request = ctx.request("delete")
    ctx.attributes[TARGET]["supported_features"] = 1
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**request)
    ctx.entity_ids = frozenset()
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**request)
    assert not ctx.calls


def test_bad_or_missing_rest_response_never_falls_back_to_a_service() -> None:
    ctx = Context(ROW)
    request = ctx.request("delete")
    raw = json.dumps([rest_event(ROW)]).encode()
    for body in (
        raw.replace(b'"uid":', b'"uid":"other","uid":'),
        raw.replace(b'"date":', b'"dateTime":'),
        raw.replace(b'"summary":', b'"value":NaN,"summary":'),
        b'{"events":[]}', b'[null]', b'\xff', b' ' * 262_144 + raw,
    ):
        ctx.raw = body
        with pytest.raises(ValueError, match="^unavailable$"):
            ctx.run(**request)
    ctx.fail = "GET"
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**request)
    assert not ctx.card.dispatched and all(kind == "GET" for kind, _ in ctx.calls)


@pytest.mark.parametrize("sibling", [
    {}, {"rrule": "FREQ=DAILY"}, {"recurrence_id": ""}, {"recurrence_id": "occurrence-1"},
])
def test_one_ambiguous_member_prevents_writes_to_that_series(sibling: dict[str, Any]) -> None:
    ctx = Context({**ROW, "recurrence_id": "occurrence-1"})
    request = ctx.request("delete")
    ctx.events.append({**SAVED, **sibling})
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run(**request)
    assert all(row["revision"] is None for row in ctx.run(op="read")["calendars"][0]["events"])
    assert not ctx.card.dispatched


def test_delete_cannot_confirm_loss_of_the_whole_series() -> None:
    first = {**ROW, "recurrence_id": "one"}
    second = {**ROW, "recurrence_id": "two", "start": "2026-03-09", "end": "2026-03-10"}
    ctx = Context(first, second, flags=3)
    ctx.after = []
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request("delete"))
    assert ctx.writes == ["calendar/event/delete"]


def test_edit_all_day_occurrence_does_not_replace_the_series() -> None:
    markers = {"rrule": "FREQ=DAILY", "recurrence_id": "occurrence-1", "status": None}
    ctx = Context({**ROW, **markers}, flags=4)
    ctx.after = [{**SAVED, **markers}]
    assert ctx.run(**ctx.request("edit")) == {"confirmed": True}
    assert ctx.card.dispatched
    assert ctx.calls[1][1] == {
        "type": "calendar/event/update", "entity_id": TARGET, "uid": ROW["uid"], "recurrence_id": "occurrence-1",
        "event": {"dtstart": SLOT["start"], "dtend": SLOT["end"], "summary": "Lunch",
                  "description": "Bring drinks", "location": "Park"},
    }


def test_ambiguous_destination_does_not_confirm_an_edit() -> None:
    ctx = Context(ROW)
    ctx.after = [SAVED, {**SAVED, "recurrence_id": "new-occurrence"}]
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request("edit"))


@pytest.mark.parametrize("code", ["not_supported", "unauthorized", "not_allowed", "unknown_command", "not_found"])
def test_unsupported_or_forbidden_operation_is_unavailable_without_retry(code: str) -> None:
    ctx = Context(ROW)
    ctx.reply = {"type": "result", "success": False, "error": {"code": code, "message": "private"}}
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**ctx.request("edit"))
    assert [kind for kind, _ in ctx.calls] == ["GET", "calendar/event/update"]


def test_malformed_calendar_ack_never_confirms() -> None:
    ctx = Context(ROW)
    ctx.reply = {"type": "result", "success": True, "result": {"private": True}}
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request("delete"))
    assert ctx.writes == ["calendar/event/delete"]


def test_context_limits_websocket_to_the_current_declared_target_and_fields() -> None:
    ctx = Context(ROW)
    update = {"summary": "Lunch", "location": "", "description": "", "dtstart": SLOT["start"], "dtend": SLOT["end"]}
    change = ctx.card.change_calendar_event
    for call in (
        change("calendar.other", "delete", "id", None, None),
        change(TARGET, "delete", "id", "", None),
        change(TARGET, "delete", "id", None, update),
        change(TARGET, "delete", "", None, None),
        change(TARGET, "edit", "id", None, None),
        change(TARGET, "edit", "id", None, {**update, "entity_id": "calendar.other"}),
        change(TARGET, "edit", "id", None, {**update, "recurrence_range": "THISANDFUTURE"}),
        change(TARGET, "calendar/event/create", "id", None, update),
    ):
        with pytest.raises(ValueError, match="^rejected$"):
            asyncio.run(call)
    ctx.attributes[TARGET]["supported_features"] = 3
    with pytest.raises(ValueError, match="^rejected$"):
        asyncio.run(change(TARGET, "edit", "id", None, update))
    ctx.desired = frozenset()
    with pytest.raises(ValueError, match="^unavailable$"):
        asyncio.run(change(TARGET, "delete", "id", None, None))
    ctx.desired = ctx.subscribed
    ctx.generation += 1
    with pytest.raises(ValueError, match="^unavailable$"):
        asyncio.run(change(TARGET, "delete", "id", None, None))
    assert not ctx.card.dispatched and not ctx.calls


def test_exclusive_range_filters_the_extra_midnight_returned_by_holidays() -> None:
    following = dict(ROW, start=MONTH["end"], end="2026-04-06", uid=None)
    earlier = dict(ROW, start="2026-02-28", end="2026-03-01", uid=None)
    visible = dict(ROW, uid=None)
    result = Context(earlier, visible, following, flags=0).run(op="read", **MONTH)
    source = result["calendars"][0]
    assert source["available"] and not source["create"]
    assert len(source["events"]) == 1 and source["events"][0]["start"] == ROW["start"]
    assert source["events"][0]["revision"] is None


@pytest.mark.parametrize("start, end, day, when, times", [
    ("2026-03-08", "2026-03-09", "Sun, Mar 8, 2026", "All day", ("", "")),
    ("2026-03-08", "2026-03-11", "", "All day · Sun, Mar 8, 2026 – Tue, Mar 10, 2026", ("", "")),
    ("2026-03-10T09:00:00-04:00", "2026-03-10T10:30:00-04:00", "Tue, Mar 10, 2026", "9:00 AM – 10:30 AM", ("9am", "until 10:30am")),
    # The clock of the house counts, whatever zone the calendar answers in.
    ("2026-03-10T16:05:00Z", "2026-03-12T04:00:00Z", "", "Tue, Mar 10, 2026 · 12:05 PM – Thu, Mar 12, 2026 · 12:00 AM", ("12:05pm", "until 12am")),
    ("2026-03-10T09:00:00-04:00", "2026-03-10T09:00:00-04:00", "Tue, Mar 10, 2026", "9:00 AM", ("9am", "until 9am")),
    # The clock changes in between, so the zones are named.
    ("2026-03-08T06:30:00Z", "2026-03-08T07:30:00Z", "Sun, Mar 8, 2026", "1:30 AM EST – 3:30 AM EDT", ("1:30am", "until 3:30am")),
])
def test_every_event_comes_with_its_words(start: str, end: str, day: str, when: str, times: tuple[str, str]) -> None:
    page = Context({**ROW, "start": start, "end": end}).run(op="read")
    rank = 0 if len(start) == 10 else 1
    assert {source["source"]: [{key: row[key] for key in ("day", "when", "times", "rank")} for row in source["events"]] for source in page["calendars"]} == {
        "family": [{"day": day, "when": when, "times": times, "rank": rank}]}
    assert page["into"] == [("family", "Family")]


@pytest.mark.parametrize(("today", "start", "end"), [
    ("2026-12-23", "2026-11-29", "2027-01-03"), ("2026-02-10", "2026-02-01", "2026-03-01"),
    ("2026-08-31", "2026-07-26", "2026-09-06"), ("2028-02-29", "2028-01-30", "2028-03-05"),
])
def test_first_read_is_the_month_in_whole_weeks(today: str, start: str, end: str) -> None:
    view, window = _asked({"op": "read"}, date.fromisoformat(today))
    assert view == "month" and window == (date.fromisoformat(start), date.fromisoformat(end))
    assert (window[1] - window[0]).days % 7 == 0 and (window[1] - window[0]).days <= 42


def test_a_busy_calendar_loses_its_longest_notes_before_its_events() -> None:
    long = {**ROW, "description": "Made-up line\n" * 600}
    ctx = Context(*({**long, "uid": f"event-{n}"} for n in range(20)), {**ROW, "uid": "short", "description": "Made-up line"})
    view = ctx.run(op="read")["calendars"][0]
    assert view["available"] and len(view["events"]) == 21 and len(json.dumps(view)) <= 100_000
    notes = Counter(event["notes"][:12] for event in view["events"])
    assert notes["[not shown]"] > 5 and notes["Made-up line"] > 5
    assert view["events"][-1]["notes"] == "Made-up line"
    # Notes that did not fit are not lost by an edit of the title.
    hidden = view["events"][0]
    assert hidden["notes"] == "[not shown]" and hidden["edit"]
    ctx.unseen(op="edit", source="family", **MONTH, revision=hidden["revision"], scope="one", form=form_of(hidden, title="Changed"))
    kind, message = next(call for call in ctx.calls if call[0] != "GET")
    assert kind == "calendar/event/update" and message["event"]["description"] == long["description"]


def test_place_and_notes_keep_their_lines_and_lose_only_unsafe_ones() -> None:
    place = "Made-up Studio\n12 Example Street, Sampletown"
    notes = "Step one\r\n\r\n\r\nTA > pH > Hardness\nSee https://example.test/private\n<b>bold</b>\nlight.private\n" + "Long line. " * 20
    ctx = Context({**ROW, "location": place, "description": notes})
    event = ctx.run(op="read")["calendars"][0]["events"][0]
    assert event["location"] == place
    assert event["notes"].split("\n") == [
        "Step one", "", "TA › pH › Hardness", "[not shown]", "[not shown]", "[not shown]", ("Long line. " * 20).strip(),
    ]
    assert event["edit"] and event["remove"]


@pytest.mark.parametrize(("rule", "words"), [
    ("FREQ=WEEKLY", "Every week"), ("FREQ=WEEKLY;INTERVAL=3;BYDAY=TH", "Every 3 weeks on Thu"),
    ("FREQ=WEEKLY;UNTIL=20270131T000000Z;BYDAY=MO,WE", "Every week on Mon, Wed until Jan 30, 2027"), ("FREQ=YEARLY;COUNT=4", "Every year, 4 times"),
    ("FREQ=MONTHLY;BYDAY=2TU", ""), ("FREQ=WEEKLY;BYSETPOS=1", ""), ("FREQ=HOURLY", ""), ("FREQ=DAILY;INTERVAL=0", ""),
    ("<script>", ""), (None, ""), (7, ""), ("X=" * 200, ""),
])
def test_repeat_rule_in_words(rule: object, words: str) -> None:
    row = {**ROW, "rrule": rule, "recurrence_id": "one"}
    assert Context(row).run(op="read")["calendars"][0]["events"][0]["repeat"] == words


@pytest.mark.parametrize("op", ["create", "edit"])
def test_display_separators_do_not_change_input_rules(op: str) -> None:
    ctx = Context(ROW)
    request = ctx.request(op)
    request["event"] = {**DRAFT, "title": "Class > Practice > Time"}
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**request)
    assert not ctx.writes


def test_display_substitution_cannot_confirm_a_different_event() -> None:
    ctx = Context()
    ctx.after = [{**SAVED, "summary": "Class > Practice > Time"}]
    request = ctx.request("create")
    request["event"] = {**DRAFT, "title": "Class › Practice › Time"}
    ctx.unseen(**request)
    assert ctx.writes == ["call_service"]


FIRST = {**ROW, "rrule": "FREQ=DAILY", "recurrence_id": "20260308"}
SECOND = {**FIRST, "recurrence_id": "20260309", "start": "2026-03-09", "end": "2026-03-10"}
CHANGES = {
    "create": ("create", [ROW], [ROW, {**SAVED, "uid": "new"}]),
    "edit": ("edit", [ROW], [SAVED]),
    "delete": ("delete", [ROW], []),
    "edit one date": ("edit", [FIRST, SECOND], [{**FIRST, **SAVED}, SECOND]),
    "delete one date": ("delete", [FIRST, SECOND], [SECOND]),
}


def changing(name: str, delay: float) -> tuple[Context, dict[str, Any]]:
    op, before, after = CHANGES[name]
    ctx = Context(*before)
    ctx.after, ctx.delay = after, delay
    return ctx, ctx.request(op)


@pytest.mark.parametrize("acks", [True, False])
@pytest.mark.parametrize("delay", [0, 4, float("inf")])
@pytest.mark.parametrize("name", CHANGES)
def test_a_change_is_sent_once_and_awaited(name: str, delay: float, acks: bool) -> None:
    ctx, request = changing(name, delay)
    ctx.acks = acks
    if delay > 4:
        ctx.unseen(**request)
        # Well inside the 12 seconds of a card request.
        assert 8 <= ctx.took <= 10.1
    else:
        assert ctx.run(**request) == {"confirmed": True}
        # Only a deletion is still known, for a display that did not get the answer.
        assert all(change.rest for change in ctx.sent.values())
        # The first read that can see it ends the wait. Without an answer that is the first one.
        assert ctx.took == pytest.approx(max(delay, 0 if acks else 3), abs=0.2)
        assert ctx.calls[-1][0] == "GET"
    assert len(ctx.writes) == 1


def test_asking_again_for_an_unseen_event_only_reads() -> None:
    ctx, request = changing("create", float("inf"))
    ctx.unseen(**request)
    ctx.unseen(**request)
    # Another display, or the same one after a refresh, asks with another revision.
    request = {**request, "revision": "0" * 32}
    ctx.unseen(**request)
    assert ctx.writes == ["call_service"]
    ctx.shows_at = 0
    assert ctx.run(**request) == {"confirmed": True}
    assert len(ctx.writes) == 1 and not ctx.sent


@pytest.mark.parametrize("reply", [None, "unknown_error"])
@pytest.mark.parametrize("name", [name for name in CHANGES if name != "create"])
def test_an_unseen_edit_or_deletion_can_be_sent_again_at_once(name: str, reply: str | None) -> None:
    ctx, request = changing(name, float("inf"))
    # A deletion that Google refuses arrives as an unexpected error.
    if reply:
        ctx.reply = {"id": 1, "type": "result", "success": False, "error": {"code": reply, "message": "private"}}
    ctx.unseen(**request)
    # A deletion is remembered, but only to know it again once it has arrived.
    assert len(ctx.writes) == 1 and all(change.rest for change in ctx.sent.values())
    ctx.reply, ctx.delay = None, 0
    assert ctx.run(**request) == {"confirmed": True}
    assert len(ctx.writes) == 2


def test_another_event_is_not_held_back_by_an_unseen_one() -> None:
    ctx, request = changing("create", float("inf"))
    for title in ("Lunch", "Dinner"):
        ctx.unseen(**{**request, "event": {**DRAFT, "title": title}})
    assert len(ctx.writes) == 2


def test_an_unseen_event_can_be_sent_again_once_ha_has_polled_google() -> None:
    ctx, request = changing("create", float("inf"))
    for minutes, writes in ((0, 1), (15, 1), (17, 2)):
        ctx.card.later[0] = minutes
        ctx.unseen(**request)
        assert len(ctx.writes) == writes


@pytest.mark.parametrize("name", CHANGES)
def test_a_change_ha_refused_is_not_awaited_and_may_be_sent_again(name: str) -> None:
    ctx, request = changing(name, 0)
    ctx.reply = {"id": 1, "type": "result", "success": False, "error": {"code": "failed", "message": "private"}}
    with pytest.raises(ValueError, match="^refused$"):
        ctx.run(**request)
    assert ctx.calls[-1][0] != "GET" and all(change.unsent for change in ctx.sent.values()) and ctx.took < 0.2
    ctx.reply = None
    assert ctx.run(**request) == {"confirmed": True}


@pytest.mark.parametrize("error", [{"code": "unknown_error", "message": "private"}, {}, None])
def test_an_unexpected_error_can_follow_a_saved_event(error: object) -> None:
    ctx, request = changing("create", float("inf"))
    ctx.reply = {"id": 1, "type": "result", "success": False, "error": error}
    ctx.unseen(**request)
    ctx.unseen(**request)
    assert len(ctx.writes) == 1


def test_an_event_that_arrived_late_can_be_deleted_and_added_again() -> None:
    ctx, request = changing("create", float("inf"))
    ctx.unseen(**request)
    late = {**SAVED, "uid": "new"}
    ctx.events, ctx.after, ctx.delay = [ROW, late], [ROW], 0
    assert ctx.run(**ctx.request("delete", 1)) == {"confirmed": True}
    request = ctx.request("create")
    ctx.shows_at, ctx.after = None, [ROW, {**late, "uid": "newer"}]
    assert ctx.run(**request) == {"confirmed": True}
    assert ctx.writes == ["call_service"]


def test_a_failed_read_does_not_end_the_wait_but_a_closed_sheet_does() -> None:
    ctx, request = changing("create", 4)
    fetch, reads = ctx.fetch, 0

    async def unreliable(entity_id: str, start: str, end: str) -> bytes:
        nonlocal reads
        reads += 1
        if reads == 3:
            raise CalendarFetchError("transport")
        return await fetch(entity_id, start, end)

    ctx.fetch = unreliable  # type: ignore[method-assign]
    assert ctx.run(**request) == {"confirmed": True}

    ctx, request = changing("create", 4)
    fetch = ctx.fetch

    async def closing(entity_id: str, start: str, end: str) -> bytes:
        ctx.expire = bool(ctx.writes)
        return await fetch(entity_id, start, end)

    ctx.fetch = closing  # type: ignore[method-assign]
    ctx.unseen(**request)
    assert [kind for kind, _ in ctx.calls] == ["GET", "call_service", "GET"]
    # The change went out all the same, so the next display to ask still only reads.
    ctx.active, ctx.fetch = True, fetch  # type: ignore[method-assign]
    ctx.expire = False
    ctx.shows_at = 0
    assert ctx.run(**request) == {"confirmed": True}
    assert len(ctx.writes) == 1
