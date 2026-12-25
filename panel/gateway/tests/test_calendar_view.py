"""The LAN calendar viewer has a separate read-only route and no card grants."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from panel_gateway import calendar_actions
from panel_gateway.card_context import CardContext
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.room_power import item_key
from tests.fakes import settle
from tests.harness import async_test, of_type
from tests.test_calendar_actions import (
    DRAFT,
    MONTH,
    SAVED,
    SLOT,
    SOURCES,
    TARGET,
    TARGETS,
    FixedClockCard,
    rest_event,
)
from tests.test_calendar_feed import (
    CAL_ATTRS,
    SERVICE_DISPLAY,
    SERVICE_TITLE,
    UNSAFE_SERVICE_TITLES,
    FakeFetcher,
    body,
)
from tests.test_card_http import Cards, module
from tests.test_lan_controls import FIRST, READER, SECOND, approval, identities
from tests.test_room_device_policy import LAMP, ROOM, binding

PATH = "/assets/calendar-view"


def request(**fields: Any) -> bytes:
    return json.dumps({"name": "calendar", "body": {"op": "read", **fields}}).encode()


def calendars(
    monkeypatch: pytest.MonkeyPatch, fetcher: FakeFetcher, *, room_only: str = "",
) -> Cards:
    monkeypatch.setattr(CardContext, "now", FixedClockCard.now)
    monkeypatch.setattr(calendar_actions, "_KEYS", {
        key: (label, item_key("home", entity)) for key, (label, entity) in SOURCES.items()
    })
    data = binding()
    entities = TARGETS | {"calendar.unmapped"}
    for entity in sorted(entities):
        view = ROOM if entity == room_only else "home"
        data["views"][view].append({
            "id": item_key(view, entity), "entity": entity, "label": "Fixture",
            "group": "calendar" if view == "home" else "sensors", "attributes": CAL_ATTRS,
        })
    compiled = compile_lan_controls(data, identities(), approval())
    cards = Cards(result=compiled, calendar=calendar_actions.for_home(entities, fetcher))
    for entity in entities:
        cards.ha.states[entity] = "off"
        cards.ha.attributes[entity] = {"supported_features": 7}
    return cards


def test_calendar_view_needs_an_explicit_reader() -> None:
    for r in (Cards(), Cards(calendar=module())):
        assert not any(getattr(route, "path", None) == PATH for route in r.app.routes)


@async_test
async def test_read_context_inherits_no_service_target_or_private_field_grants(monkeypatch: pytest.MonkeyPatch) -> None:
    async def inspect(ctx: CardContext, payload: dict[str, Any]) -> dict[str, Any]:
        assert not ctx.entities and not ctx.attributes and not ctx.states
        assert not ctx._services and not ctx._targets and not ctx._fields
        with pytest.raises(ValueError, match="rejected"):
            await ctx.call("light", "turn_on", LAMP, {})
        with pytest.raises(ValueError, match="rejected"):
            await ctx.change_calendar_event(TARGET, "delete", "id", None, None)
        return {}

    card = module()  # The action handler has private fields, a light target and service grants.
    monkeypatch.setattr(card, "read_view", inspect, raising=False)
    async with Cards(calendar=card) as r:
        _, epoch = await r.display_epoch(READER)
        assert (await r.request(epoch, address=READER, path=PATH, raw=request())).status_code == 200
        assert not r.ha.service_calls


@async_test
async def test_viewer_and_wall_get_the_same_minimal_page_only_on_the_read_route(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = FakeFetcher(body([rest_event({**SAVED, "recurrence_id": "private-occurrence"})]))
    async with calendars(monkeypatch, fetcher) as r:
        _, guest = await r.display_epoch(READER)
        _, wall = await r.display_epoch()
        for ip, epoch, raw in ((READER, guest, request()), (READER, guest, request(**MONTH)), (FIRST, wall, request(**MONTH))):
            reply = await r.request(epoch, address=ip, path=PATH, raw=raw)
            page = reply.json()
            assert page["view"] == ("dates" if raw == request(**MONTH) else "month") and len(page.pop("days")) == 35
            for key in ("view", "label", "at", "last", "fresh", "near"):
                page.pop(key, None)
            assert page == {**MONTH, "today": "2026-03-31", "calendars": [
                {"source": key, "label": label, "available": True, "create": False, "revision": None, "events": [{
                    **SLOT, "title": "Lunch", "day": "Sun, Mar 8, 2026", "when": "All day", "times": ["", ""],
                        "rank": 2 if key == "maintenance" else 0, "recurring": True, "repeat": "", "location": "", "notes": "",
                    "revision": None, "edit": False, "remove": False,
                }]} for key, (label, _) in SOURCES.items()
            ]}
            assert fetcher.calls == [
                (entity, "2026-03-01T00:00:00-05:00", "2026-04-05T00:00:00-04:00")
                for _, entity in SOURCES.values()
            ]
            fetcher.calls.clear()
        assert (await r.request(guest, address=READER, raw=request())).status_code == 403
        assert (await r.request(guest, address=READER, raw=b"invalid")).status_code == 403
        assert not fetcher.calls
        source = (await r.request(wall, raw=request())).json()["calendars"][0]
        event = source["events"][0]
        assert source["create"] and source["revision"] and event["revision"] and event["edit"] and event["remove"]
        assert event["location"] == "Park" and event["notes"] == "Bring drinks"
        assert not r.ha.service_calls


@async_test
async def test_month_display_separators_never_make_a_hidden_title_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Unique IDs and normal, editable events prove that the title policy is the only restriction.
    rows = [
        rest_event({**SAVED, "uid": f"event-{index}", "summary": title})
        for index, title in enumerate((SERVICE_TITLE, *UNSAFE_SERVICE_TITLES))
    ]
    fetcher = FakeFetcher(body([*rows, rest_event(SAVED)]))
    async with calendars(monkeypatch, fetcher) as r:
        _, guest = await r.display_epoch(READER)
        _, wall = await r.display_epoch()
        viewer = await r.request(guest, address=READER, path=PATH, raw=request())
        controller = await r.request(wall, raw=request())
        for reply, can_write in ((viewer, False), (controller, True)):
            assert reply.status_code == 200
            events = reply.json()["calendars"][0]["events"]
            expected = [SERVICE_DISPLAY] + [""] * len(UNSAFE_SERVICE_TITLES) + ["Lunch"]
            assert [event["title"] for event in events] == expected
            for event in events[1:-1]:
                assert event["revision"] is None and not event["edit"] and not event["remove"]
            # A title whose separators only look different is written back as it was, so it can be changed.
            for event in (events[0], events[-1]):
                assert event["edit"] is can_write
                assert event["remove"] is can_write
        assert not r.ha.service_calls


@async_test
async def test_only_strict_calendar_reads_can_reach_the_fetcher(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = FakeFetcher()
    async with calendars(monkeypatch, fetcher) as r:
        _, epoch = await r.display_epoch(READER)
        for raw in (
            request(op="create"), request(op="edit"), request(op="delete", confirm=True),
            request(source="family"), request(service="create_event"), request(target=TARGET),
            request(start=MONTH["start"]), request(start=None, end=MONTH["end"]),
            request(start=MONTH["start"], end="2026-04-13"), request(start="2099-01-01", end="2099-01-02"),
            b'{"name":"board","body":{"op":"read"}}', b'{"name":"calendar","body":{"op":"delete","op":"read"}}',
            b'{"name":"calendar","body":{"op":"read"},"extra":true}',
        ):
            reply = await r.request(epoch, address=READER, path=PATH, raw=raw)
            assert reply.status_code in {400, 422}
        assert (await r.request(epoch, address=READER, path=PATH, raw=b"x" * 65537)).status_code == 413
        assert not fetcher.calls and not r.ha.service_calls


@async_test
async def test_live_same_origin_home_required_even_for_viewers(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = FakeFetcher()
    async with calendars(monkeypatch, fetcher) as r:
        client, epoch = await r.display_epoch(READER)
        _, room = await r.display_epoch(SECOND, ROOM)
        for attempt in (
            r.request(epoch, address=FIRST, path=PATH, raw=request()),
            r.request(room, address=SECOND, path=PATH, raw=request()),
            r.request(epoch, address=READER, path=PATH, raw=request(), origin=None),
            r.request(epoch, address=READER, path=PATH, raw=request(), sec_fetch_site="cross-site"),
            r.request(epoch, address=READER, path=PATH, raw=request(), extra=[("x-panel-epoch", str(epoch))]),
            r.request(epoch, address=READER, path=PATH, raw=request(), method="GET"),
            r.request(epoch, address=READER, path=PATH + "?x", raw=request()),
        ):
            assert (await attempt).status_code in {400, 403, 405}
        fetcher.gate = asyncio.Event()
        pending = asyncio.create_task(r.request(epoch, address=READER, path=PATH, raw=request()))
        await settle()
        assert len(fetcher.calls) == 1
        assert (await r.request(epoch, address=READER, path=PATH, raw=request())).status_code == 429
        # The controller path stays usable during an unrelated viewer's slow read.
        _, controller = await r.display_epoch(FIRST)
        assert (await r.request(controller, raw=request(op="invalid"))).status_code == 422
        await client.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
        fetcher.gate.set()
        assert (await pending).status_code == 403
        assert (await r.request(epoch, address=READER, path=PATH, raw=request())).status_code == 403
        assert len(fetcher.calls) == 1 and not r.ha.service_calls


@async_test
async def test_a_change_that_waits_on_one_wall_leaves_the_calendar_open_on_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calendar_actions, "_PAUSES", (0,))
    fetcher = FakeFetcher()
    async with calendars(monkeypatch, fetcher) as r:
        first, epoch = await r.display_epoch(FIRST)
        _, other = await r.display_epoch(SECOND)
        page = (await r.request(epoch, raw=request())).json()
        source = next(row for row in page["calendars"] if row["create"])
        add = json.dumps({"name": "calendar", "body": {
            "op": "create", "source": source["source"], "revision": source["revision"],
            "start": page["start"], "end": page["end"], "event": DRAFT,
        }}).encode()
        r.ha.hold_acks = True
        waiting = asyncio.create_task(r.request(epoch, raw=add))
        await settle()
        assert len(r.ha.service_calls) == 1
        # Both walls read, at the same time too. Only another change has to wait its turn.
        fetcher.gate = asyncio.Event()
        reads = [asyncio.create_task(r.request(at, address=address, raw=request()))
                 for at, address in ((other, SECOND), (other, SECOND), (epoch, FIRST))]
        await settle()
        fetcher.gate.set()
        assert [(await read).status_code for read in reads] == [200] * 3
        assert (await r.request(other, address=SECOND, raw=add)).status_code == 429
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await waiting).json()["confirmed"] is False
        # The other wall asks for the same event. It is looked for, not sent.
        assert (await r.request(other, address=SECOND, raw=add)).json()["confirmed"] is False
        assert len(r.ha.service_calls) == 1

        # A wall that closes the calendar and opens it again reads while its old request still ends.
        r.ha.hold_acks = True
        late = asyncio.create_task(r.request(epoch, raw=add.replace(b"Lunch", b"Dinner")))
        await settle()
        assert len(r.ha.service_calls) == 2
        await first.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
        await first.send({"type": "view", "viewId": "home", "requestId": "return"})
        await settle()
        again = of_type(first.drain(), "snapshot")[-1]["epoch"]
        assert (await r.request(again, raw=request())).status_code == 200
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await late).json()["confirmed"] is False


@async_test
async def test_shared_room_subscription_and_retained_state_grant_no_access(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = FakeFetcher()
    async with calendars(monkeypatch, fetcher, room_only=TARGET) as r:
        _, epoch = await r.display_epoch(READER)
        await r.display_epoch(SECOND, ROOM)
        assert TARGET in r.gateway.upstream.subscribed
        result = (await r.request(epoch, address=READER, path=PATH, raw=request())).json()
        assert [row["source"] for row in result["calendars"]] == ["holidays", "maintenance"]
        assert {entity for entity, _, _ in fetcher.calls} == TARGETS - {TARGET}
        r.ha.go_down()
        await settle()
        assert (await r.request(epoch, address=READER, path=PATH, raw=request())).status_code == 403
        assert len(fetcher.calls) == 2 and not r.ha.service_calls
