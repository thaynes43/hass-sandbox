"""The way back Home: whole at once behind a room, bounded when Home is cold."""

from __future__ import annotations

import asyncio
import random
from dataclasses import replace
from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.calendar_feed import CalendarFetchError
from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import Harness, async_test, of_type
from tests.test_calendar_feed import CAL, SAMPLE, FakeFetcher, Wall, body
from tests.test_forecast import LAMP, WEATHER, ForecastHA, day

LOCK = "lock.synthetic_front"
ROOM, OTHER_ROOM = "rooms/shed", "rooms/front-yard"
TEMP = "sensor.synthetic_temp"
SUN = "sun.sun"
HOME = sorted([CAL, LOCK, WEATHER])


def _item(key: str, entity: str, group: str, *attributes: str) -> dict[str, Any]:
    return {"id": key, "entity": entity, "group": group, "label": "Reading", "attributes": list(attributes)}


class HomeHarness(Harness):
    """One forecast, one calendar and one lock on Home; each room has one entity of its own."""

    def __init__(self, fetcher: FakeFetcher | None = None, extra: list[dict[str, Any]] | None = None) -> None:
        views = {view: [_item(f"lamp_{n}", LAMP, "lights")] for n, view in enumerate(VIEW_IDS)}
        views["home"] = [
            _item("weather_1", WEATHER, "weather", "temperature"),
            _item("cal_1", CAL, "calendar", "message", "start_time", "end_time"),
            _item("lock_1", LOCK, "locks"),
            *(extra or []),
        ]
        views[OTHER_ROOM] = [_item("temp_1", TEMP, "sensors")]
        super().__init__(policy=load_policy({"version": 1, "views": views}))
        self.ha: ForecastHA = ForecastHA({WEATHER: "sunny", CAL: "off", LOCK: "locked", LAMP: "on", TEMP: "20", SUN: "above_horizon"})
        self.wall = Wall()
        self.fetcher = fetcher or FakeFetcher(body(SAMPLE))
        self.gateway = Gateway(
            self.config, transport=self.ha, clock=self.clock, rng=random.Random(7),
            calendar_fetcher=self.fetcher, calendar_wall=self.wall, wall=self.wall,
        )
        self.app = create_app(self.gateway)


def _scopes(h: HomeHarness) -> list[list[str]]:
    """The views' own subscriptions. The sun has one beside them, like the forecast."""
    return [ids for ids in h.ha.active_scopes() if ids != [SUN]]


async def _go(client: PanelClient, view: str, request_id: str) -> None:
    await client.send({"type": "view", "viewId": view, "requestId": request_id})


def _snapshot(messages: list[dict[str, Any]]) -> dict[str, Any]:
    (snapshot,) = of_type(messages, "snapshot")
    return snapshot


def _whole(model: dict[str, Any]) -> bool:
    return "forecast" in model["weather_1"] and "cal_1" not in model and len(
        [entry for entry in model.values() if entry["group"] == "calendar"]) == 3


@async_test
async def test_home_returns_whole_and_current_before_home_assistant_answers() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        assert _whole(_snapshot(wall.drain())["model"])
        await _go(wall, ROOM, "r-room")
        room = _snapshot(wall.drain())
        assert room["available"] and list(room["model"]) == ["lamp_1"]
        # The lock changes behind the room. The room is told nothing about it.
        h.ha.set_state(LOCK, "unlocked")
        h.ha.push_forecast(WEATHER, [day(9)])
        await h.clock.advance(0)
        assert of_type(wall.drain(), "diff") == []

        # Home Assistant now answers nothing at all.
        h.ha.hold_sub_events = h.ha.hold_unsub_acks = True
        asked, reads = len(h.ha.forecast_requests), len(h.fetcher.calls)
        await _go(wall, "home", "r-home")
        home = _snapshot(wall.drain())
        assert home["available"] is True and _whole(home["model"])
        assert home["model"]["lock_1"]["state"] == "unlocked"
        assert home["model"]["weather_1"]["forecast"][0]["date"] == "2026-12-09"

        # The room's own readings go afterwards, and Home stays exactly as it was.
        h.ha.hold_sub_events = h.ha.hold_unsub_acks = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        h.ha.release_unsub_acks()
        await h.clock.advance(0)
        assert _scopes(h) == [HOME]
        assert [m for m in wall.drain() if m["type"] != "heartbeat"] == []
        assert (len(h.ha.forecast_requests), len(h.fetcher.calls)) == (asked, reads)


@async_test
async def test_the_hours_the_night_and_todays_measured_range_survive_a_room_visit() -> None:
    async with HomeHarness() as h:
        h.ha.attributes[WEATHER] = {"temperature": 20}
        h.ha.initial = [day(14, "sunny", 21, 18, 5)]
        h.ha.hours = [{"datetime": "2026-12-14T16:00:00+00:00", "condition": "sunny", "temperature": 12}]
        wall = await h.client()
        await _go(wall, ROOM, "r-room")
        # The coldest reading of the day comes and goes while only a room is open.
        for reading in (7, 19):
            h.ha.attributes[WEATHER] = {"temperature": reading}
            h.ha.push_raw_event({"c": {WEATHER: {"+": {"a": {"temperature": reading}}}}})
            await h.clock.advance(0)
        h.ha.set_state(SUN, "below_horizon")
        await h.clock.advance(0)
        h.ha.hold_sub_events = h.ha.hold_unsub_acks = True
        wall.drain()
        await _go(wall, "home", "r-home")
        weather = _snapshot(wall.drain())["model"]["weather_1"]
        assert weather["night"] is True and weather["more"]["hours"][0]["temperature"] == 12
        assert (weather["forecast"][0]["low"], weather["forecast"][0]["high"]) == (7, 21)


@async_test
async def test_a_room_that_still_waits_never_holds_up_the_way_back() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        wall.drain()
        h.ha.hold_sub_events = True  # the room never gets its readings
        await _go(wall, OTHER_ROOM, "r-room")
        assert of_type(wall.drain(), "snapshot") == []
        (session,) = h.gateway._sessions
        assert session.epoch is None  # nothing can be commanded meanwhile
        await _go(wall, "home", "r-home")
        home = _snapshot(wall.drain())
        assert home["requestId"] == "r-home" and home["available"] and _whole(home["model"])
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(1)
        assert of_type(wall.drain(), "snapshot") == []  # the room that was left is never answered
        assert _scopes(h) == [HOME]


@async_test
async def test_a_room_opened_while_home_is_cold_does_not_wait_for_it() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with HomeHarness(fetcher) as h:
        wall = await h.client()
        assert of_type(wall.drain(), "snapshot") == []  # Home waits for its calendar
        await _go(wall, ROOM, "r-room")
        room = _snapshot(wall.drain())
        assert room["requestId"] == "r-room" and room["available"]
        # The same while Home recovers from a lost connection, which the pump answers.
        await _go(wall, "home", "r-home")
        await h.clock.advance(1)
        assert _snapshot(wall.drain())["requestId"] == "r-home"
        h.ha.go_down()
        await h.clock.advance(0)
        h.ha.up = True
        while not h.gateway.upstream.available:
            await h.clock.advance(0.1)
        await h.clock.advance(0.2)
        assert of_type(wall.drain(), "snapshot") == []
        await _go(wall, ROOM, "r-room-2")
        room = _snapshot(wall.drain())
        assert room["requestId"] == "r-room-2" and room["available"]


@async_test
async def test_a_view_that_fails_ends_the_session_so_the_display_can_reconnect() -> None:
    async with HomeHarness() as h:
        wall = await h.client()

        async def broken(needed: frozenset[str] | None = None) -> None:
            raise RuntimeError("made up")

        h.gateway.refresh_scope = broken  # type: ignore[method-assign]
        await _go(wall, ROOM, "r-room")
        del h.gateway.refresh_scope
        await h.clock.advance(0)
        assert wall.task is not None and wall.task.done()


def test_a_lock_request_made_behind_a_room_shows_at_once_on_the_way_back(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = "input_select.synthetic_front_pending"
    monkeypatch.setattr(connected, "_ENTRY_LOCK_PENDING", {LOCK: helper})

    @async_test
    async def visit() -> None:
        async with HomeHarness(extra=[_item("lock_2", helper, "locks")]) as h:
            h.ha.states[helper] = "idle"
            wall = await h.client()
            assert "pending" not in _snapshot(wall.drain())["model"]["lock_1"]
            await _go(wall, ROOM, "r-room")
            assert helper in _scopes(h)[0] and list(_snapshot(wall.drain())["model"]) == ["lamp_1"]
            h.ha.push_raw_event({"c": {helper: {"+": {"s": "unlocking", "lc": int(h.wall.now.timestamp())}}}})
            await h.clock.advance(0)
            h.ha.hold_sub_events = h.ha.hold_unsub_acks = True
            await _go(wall, "home", "r-home")
            lock = _snapshot(wall.drain())["model"]["lock_1"]
            assert (lock["state"], lock["pending"]) == ("locked", "unlocking")

    visit()


@async_test
async def test_another_displays_slow_room_never_holds_home_back() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        await _go(wall, ROOM, "r-room")
        second = await h.client(request_id="r-second")
        wall.drain(), second.drain()
        h.ha.hold_sub_events = True
        await _go(second, OTHER_ROOM, "r-other")
        assert of_type(second.drain(), "snapshot") == []  # Home Assistant has not sent it yet
        await _go(wall, "home", "r-home")
        home = _snapshot(wall.drain())
        assert home["available"] and _whole(home["model"])
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        other = _snapshot(second.drain())
        assert other["available"] and other["model"]["temp_1"]["state"] == "20"
        assert of_type(wall.drain(), "snapshot") == []  # a display on Home never notices


@async_test
async def test_a_room_opens_on_its_first_readings_not_on_the_end_of_the_old_ones() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        wall.drain()
        h.ha.hold_unsub_acks = True
        await _go(wall, OTHER_ROOM, "r-room")
        assert _snapshot(wall.drain())["model"]["temp_1"]["state"] == "20"
        h.ha.hold_unsub_acks = False
        h.ha.release_unsub_acks()
        await h.clock.advance(0)
        assert _scopes(h) == [sorted([*HOME, TEMP])]


@async_test
async def test_unavailable_sources_are_dropped_behind_a_room() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        await _go(wall, ROOM, "r-room")
        wall.drain()
        h.ha.set_state(WEATHER, "unavailable")
        h.ha.set_state(CAL, "unavailable")
        h.ha.set_state(LOCK, "unavailable")
        await h.clock.advance(0)
        assert h.gateway.upstream.forecasts == {}
        await _go(wall, "home", "r-home")
        model = _snapshot(wall.drain())["model"]
        assert model["weather_1"]["state"] is None and "forecast" not in model["weather_1"]
        assert model["cal_1"]["state"] is None and model["lock_1"]["state"] is None


@async_test
async def test_nothing_outlives_the_connection_or_the_last_display() -> None:
    async with HomeHarness() as h:
        wall = await h.client()
        await _go(wall, ROOM, "r-room")
        wall.drain()
        h.ha.go_down()
        await h.clock.advance(0)
        feed = h.gateway.calendar
        assert feed is not None and feed._readings == {} and h.gateway.upstream.forecasts == {}
        assert h.gateway.upstream.subscribed == frozenset()
        await _go(wall, "home", "r-lost")
        assert _snapshot(wall.drain())["available"] is False
        h.ha.up = True
        await h.tick(wall, 4)
        assert _scopes(h) == [HOME]
        await _go(wall, ROOM, "r-room-2")
        await wall.disconnect()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == [] and h.ha.live_forecast_subs() == {}
        assert feed._readings == {} and h.gateway.scope() == frozenset()


@async_test
async def test_only_a_display_that_opened_home_and_may_see_it_keeps_it() -> None:
    async with HomeHarness() as h:
        visitor = await h.client(view=ROOM)
        assert h.ha.active_scopes() == [[LAMP]] and h.gateway.home_kept is False
        wall = await h.client(request_id="r-wall")
        await _go(wall, ROOM, "r-room")
        # Kept is not open: pictures and card actions still need Home itself.
        assert h.gateway.home_kept is True and h.gateway.home_active is False
        assert h.gateway.view_active("home") is False
        # The readings are shared upstream. Neither room is ever sent one of them.
        h.ha.set_state(LOCK, "unlocked")
        await h.clock.advance(0)
        for client in (visitor, wall):
            sent = [m for m in client.drain() if m.get("viewId", ROOM) == ROOM]
            assert "lock_1" not in str(sent) and "forecast" not in str(sent)
        # Losing Home from the display's grant ends it with the next move.
        for session in h.gateway._sessions:
            session.profile = replace(session.profile, views=session.profile.views - {"home"})
        assert h.gateway.home_kept is False
        await h.gateway.refresh_scope()
        assert h.ha.active_scopes() == [[LAMP]] and h.gateway.upstream.forecasts == {}


@async_test
async def test_a_cold_home_waits_a_moment_and_appears_once_and_whole() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with HomeHarness(fetcher) as h:
        wall = await h.client()
        await h.clock.advance(0.4)
        assert of_type(wall.drain(), "snapshot") == []
        fetcher.gate.set()
        await h.clock.advance(0)
        messages = wall.drain()
        assert _whole(_snapshot(messages)["model"]) and of_type(messages, "diff") == []

        # A restart of Home Assistant: the display keeps its notice until Home is whole again.
        fetcher.gate = asyncio.Event()
        h.ha.go_down()
        await h.clock.advance(0)
        h.ha.up = True
        while not h.gateway.upstream.available:
            await h.clock.advance(0.1)
        await h.clock.advance(0.5)
        assert of_type(wall.drain(), "snapshot") == []
        fetcher.gate.set()
        await h.clock.advance(0)
        assert _whole(_snapshot(wall.drain())["model"])


@async_test
async def test_a_slow_calendar_holds_a_cold_home_back_for_one_second_at_most() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with HomeHarness(fetcher) as h:
        wall = await h.client()
        await h.clock.advance(0.9)
        assert of_type(wall.drain(), "snapshot") == []
        await h.clock.advance(0.1)
        model = _snapshot(wall.drain())["model"]
        assert model["lock_1"]["state"] == "locked" and "cal_1" in model and "forecast" in model["weather_1"]


@async_test
async def test_a_failed_calendar_or_forecast_is_an_answer_and_ends_the_wait() -> None:
    async with HomeHarness(FakeFetcher(CalendarFetchError("status"))) as h:
        h.ha.unsupported.add(WEATHER)
        wall = await h.client()
        model = _snapshot(wall.drain())["model"]
        assert "cal_1" in model and "forecast" not in model["weather_1"]


@async_test
async def test_an_outage_during_the_wait_is_told_at_once() -> None:
    fetcher = FakeFetcher(body(SAMPLE))
    fetcher.gate = asyncio.Event()
    async with HomeHarness(fetcher) as h:
        wall = await h.client()
        h.ha.go_down()
        await h.clock.advance(0)
        messages = wall.drain()
        assert _snapshot(messages)["available"] is False
