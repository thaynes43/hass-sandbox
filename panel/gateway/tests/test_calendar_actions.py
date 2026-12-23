"""Synthetic HA responses only. No services, credentials or external I/O."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import pytest

from panel_gateway import calendar_actions
from panel_gateway.calendar_actions import SERVICES, _handle
from panel_gateway.room_power import item_key

TARGET = "calendar.family"
SOURCES = {name: (label, f"calendar.{name}") for name, (label, _) in calendar_actions._KEYS.items()}
TARGETS = frozenset(entity for _, entity in SOURCES.values())


def test_only_bind_known_home_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not calendar_actions.for_home(TARGETS).TARGETS
    monkeypatch.setattr(calendar_actions, "_KEYS", {"family": ("Family", item_key("home", TARGET))})
    module = calendar_actions.for_home(TARGETS)
    assert module.TARGETS == {TARGET}
    assert module.FIELDS == {TARGET: frozenset({"supported_features"})}



MONTH = {"start": "2026-03-01", "end": "2026-04-01"}
SLOT = {"start": "2026-03-08", "end": "2026-03-09"}
ROW = {**SLOT, "uid": "opaque-123", "summary": "Picnic"}
DRAFT = {**SLOT, "title": "Lunch", "location": "Park", "notes": "Bring drinks"}
SAVED = {**ROW, "summary": "Lunch", "location": "Park", "description": "Bring drinks"}


class Context:
    def __init__(self, *events: dict[str, Any], flags: Any = 7) -> None:
        self.entities = frozenset({TARGET, "calendar.other"})
        self.states = {target: "off" for target in self.entities}
        self.attributes = {TARGET: {"supported_features": flags}}
        self.now = datetime.fromisoformat("2026-04-01T01:00:00Z").timestamp()
        self.active = True
        self.events = list(events)
        self.after: list[dict[str, Any]] | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: str | None = None
        self.expire = False

    def valid(self) -> bool:
        return self.active

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        assert self.active and target == TARGET and domain == "calendar"
        assert (domain, service) in SERVICES and response == (service == "get_events")
        self.calls.append((service, data))
        if self.fail == service:
            raise ValueError("private details")
        if self.expire:
            self.active = False
        if response:
            return {"response": {target: {"events": self.events}}}
        if self.after is not None:
            self.events = self.after
        return {"context": {"id": "ack-only"}}

    def run(self, **body: Any) -> dict[str, Any]:
        return asyncio.run(_handle(self, body, SOURCES))

    def request(self, op: str, index: int = 0) -> dict[str, Any]:
        view = self.run(op="read")["calendars"][0]
        revision = (view if op == "create" else view["events"][index])["revision"]
        self.calls.clear()
        return {"op": op, "source": view["source"], **MONTH, "revision": revision,
                **({"confirm": True} if op == "delete" else {"event": DRAFT})}


def test_contract_and_local_month() -> None:
    ctx = Context({**ROW, "start": "2026-03-08T06:30:00Z", "end": "2026-03-08T07:30:00Z"})
    result = ctx.run(op="read")
    assert result["today"] == "2026-03-31"
    assert result["start"] == MONTH["start"] and result["end"] == MONTH["end"]
    assert ctx.calls == [("get_events", {"start_date_time": "2026-03-01T00:00:00-05:00",
                                         "end_date_time": "2026-04-01T00:00:00-04:00"})]
    assert len(result["calendars"]) == 1
    event = result["calendars"][0]["events"][0]
    assert event["start"] == "2026-03-08T01:30:00-05:00"
    assert event["end"] == "2026-03-08T03:30:00-04:00"
    assert TARGET not in json.dumps(result) and ROW["uid"] not in json.dumps(result)
    assert SERVICES == {("calendar", name) for name in ("get_events", "create_event", "update_event", "delete_event")}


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
    ctx.entities = TARGETS
    result = ctx.run(op="read", **SLOT)
    assert [source["available"] for source in result["calendars"]] == [True, False, False]
    good, hidden = result["calendars"][0]["events"]
    assert not good["notes"] and not good["location"] and not good["edit"]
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
    assert all(service == "get_events" for service, _ in ctx.calls)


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
    {"title": None}, {"title": ""}, {"title": "x" * 121}, {"notes": "a\nb"}, {"title": "  "},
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
    assert not ctx.calls


@pytest.mark.parametrize("op", ["create", "edit", "delete"])
def test_stale_revision_or_expired_epoch_stops_before_write(op: str) -> None:
    ctx = Context(ROW)
    request = ctx.request(op)
    ctx.events = [{**ROW, "description": "Changed"}]
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run(**request)
    ctx.events = [ROW]
    ctx.expire = True
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**request)
    assert [service for service, _ in ctx.calls] == ["get_events", "get_events"]


@pytest.mark.parametrize("op", ["create", "edit", "delete"])
def test_ack_alone_does_not_confirm_or_retry(op: str) -> None:
    ctx = Context(ROW)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request(op))
    assert len(ctx.calls) == 3
    assert ctx.calls[0][0] == ctx.calls[-1][0] == "get_events"


def test_create_with_exclusive_end_and_no_uid_in_result() -> None:
    ctx = Context()
    ctx.after = [{**SAVED, "uid": None}]
    assert ctx.run(**ctx.request("create")) == {"confirmed": True}
    assert ctx.calls[1] == ("create_event", {
        "start_date": SLOT["start"], "end_date": SLOT["end"], "summary": "Lunch",
        "location": "Park", "description": "Bring drinks",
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
    ctx.events = [ROW]
    ctx.after = [event]
    assert ctx.run(**request) == {"confirmed": True}
    assert ctx.calls[-2] == ("update_event", {
        "uid": ROW["uid"], "summary": "Lunch", "description": "Bring drinks", "location": "Park",
        "start_date_time": "2026-06-10T18:00:00-04:00", "end_date_time": "2026-06-10T19:00:00-04:00",
    })
    assert ctx.calls[-1][1]["start_date_time"] == "2026-06-10T00:00:00-04:00"


def test_delete_one_occurrence_only() -> None:
    first = {**ROW, "rrule": "FREQ=DAILY", "recurrence_id": "20260308"}
    second = {**ROW, "rrule": "FREQ=DAILY", "recurrence_id": "20260309",
              "start": "2026-03-09", "end": "2026-03-10"}
    ctx = Context(first, second)
    ctx.after = [second]
    assert ctx.run(**ctx.request("delete")) == {"confirmed": True}
    assert ctx.calls[1] == ("delete_event", {"uid": ROW["uid"], "recurrence_id": "20260308"})


def test_service_failure_is_sanitized_without_fallback() -> None:
    ctx = Context(ROW)
    ctx.fail = "update_event"
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run(**ctx.request("edit"))
    assert [service for service, _ in ctx.calls] == ["get_events", "update_event"]


def test_unavailable_or_revoked_calendar_never_dispatched() -> None:
    ctx = Context(ROW)
    request = ctx.request("delete")
    ctx.attributes[TARGET]["supported_features"] = 1
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(**request)
    ctx.entities = frozenset()
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run(**request)
    assert not ctx.calls
