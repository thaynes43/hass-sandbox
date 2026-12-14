"""Forecast demand and projection through the connected Home gateway."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import pytest

from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.forecast import MAX_DAYS
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from tests.fakes import FakeClock, PanelClient
from tests.harness import Harness, async_test, make_config, of_type
from tests.test_forecast import LAMP, OTHER_WEATHER, WEATHER, ForecastHA, day

TEMP = "sensor.synthetic_temp"
ROOM = "rooms/shed"


def _item(key: str, entity: str, group: str, temperature: bool = True) -> dict[str, Any]:
    return {
        "id": key, "entity": entity, "group": group, "label": "Reading",
        "attributes": ["temperature"] if temperature else [],
    }


class ForecastHarness(Harness):
    def __init__(self) -> None:
        views = {
            "home": [
                _item("item_001", WEATHER, "weather"),
                _item("item_002", WEATHER, "weather", temperature=False),
                _item("item_003", WEATHER, "climate"),
                _item("item_004", OTHER_WEATHER, "weather", temperature=False),
                _item("item_005", TEMP, "weather"),
            ],
            ROOM: [
                _item("item_006", WEATHER, "sensors"),
                _item("item_007", OTHER_WEATHER, "sensors"),
                _item("item_008", TEMP, "sensors"),
            ],
            **{view: [_item(f"lamp_{n}", LAMP, "lights")] for n, view in enumerate(VIEW_IDS[2:])},
        }
        self.clock = FakeClock()
        self.ha: ForecastHA = ForecastHA({WEATHER: "sunny", OTHER_WEATHER: "cloudy", TEMP: "20", LAMP: "off"})
        self.ha.attributes[WEATHER] = {"temperature": 21}
        self.config = make_config(load_policy({"version": 1, "views": views}))
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        self.clients: list[PanelClient] = []


@async_test
async def test_home_forecast_uses_only_the_approved_feature_and_bounded_fields() -> None:
    async with ForecastHarness() as h:
        h.ha.initial = [day(n, summary="private text", humidity=92, entity_id=WEATHER) for n in range(1, 10)]
        home = await h.client()
        model = h.gateway.project("home")
        assert [(m["entity_id"], m["forecast_type"]) for m in h.ha.forecast_requests] == [(WEATHER, "daily")]
        assert [key for key, value in model.items() if "forecast" in value] == ["item_001"]
        assert model["item_001"] == {
            "label": "Reading", "group": "weather", "kind": "weather", "state": "sunny",
            "attributes": {"temperature": 21},
            "forecast": [
                {"date": f"2026-12-{n:02d}", "condition": "rainy", "high": 12, "low": 3, "precipitation": 40}
                for n in range(1, MAX_DAYS + 1)
            ],
        }
        assert model["item_002"]["attributes"] == {}
        messages = home.drain()
        assert "forecast" in json.dumps(messages)
        for private in (WEATHER, OTHER_WEATHER, TEMP, "private text", "humidity"):
            assert private not in json.dumps(messages)


@pytest.mark.parametrize("unsupported", [False, True])
@async_test
async def test_missing_or_unsupported_forecast_keeps_current_weather(unsupported: bool) -> None:
    async with ForecastHarness() as h:
        h.ha.initial = None
        if unsupported:
            h.ha.unsupported.add(WEATHER)
        home = await h.client()
        (snapshot,) = of_type(home.drain(), "snapshot")
        assert snapshot["available"]
        assert snapshot["model"]["item_001"] == {
            "label": "Reading", "group": "weather", "kind": "weather", "state": "sunny",
            "attributes": {"temperature": 21},
        }
        assert h.gateway.upstream.forecasts == {}


@async_test
async def test_room_alias_keeps_state_scope_without_demanding_forecast() -> None:
    async with ForecastHarness() as h:
        room = await h.client(view=ROOM)
        (snapshot,) = of_type(room.drain(), "snapshot")
        assert snapshot["model"]["item_006"]["state"] == "sunny"
        assert h.ha.forecast_requests == []
        initial_scopes = h.ha.subscriptions.copy()

        home = await h.client()
        sub = h.ha.live_forecast_subs()[WEATHER]
        assert "forecast" in h.gateway.project("home")["item_001"]
        assert all("forecast" not in value for value in h.gateway.project(ROOM).values())
        assert of_type(room.drain(), "diff") == []

        await home.send({"type": "view", "requestId": "to-room", "viewId": ROOM})
        assert h.ha.forecast_unsubscribes == [sub]
        assert h.ha.live_forecast_subs() == {}
        assert h.gateway.upstream.forecasts == {}
        assert "forecast" not in h.gateway.project("home")["item_001"]
        assert h.ha.subscriptions == initial_scopes
        h.ha.push_forecast(WEATHER, [day(9)], sub=sub)
        await h.clock.advance(0)
        assert h.gateway.upstream.forecasts == {}

        h.ha.initial = [day(2)]
        await home.send({"type": "view", "requestId": "to-home", "viewId": "home"})
        assert h.ha.live_forecast_subs()[WEATHER] != sub
        assert h.gateway.project("home")["item_001"]["forecast"][0]["date"] == "2026-12-02"
        assert h.ha.subscriptions == initial_scopes


@async_test
async def test_forecast_disappears_with_unusable_state_and_fresh_rows_restore_it() -> None:
    async with ForecastHarness() as h:
        home = await h.client()
        home.drain()
        h.ha.set_state(WEATHER, "unavailable")
        await h.clock.advance(0)
        (diff,) = of_type(home.drain(), "diff")
        weather = diff["changes"]["item_001"]
        assert weather["state"] is None and "forecast" not in weather

        h.ha.initial = [day(6)]
        h.ha.set_state(WEATHER, "cloudy")
        await h.clock.advance(0)
        changes = of_type(home.drain(), "diff")[-1]["changes"]
        assert changes["item_001"]["state"] == "cloudy"
        assert changes["item_001"]["forecast"][0]["date"] == "2026-12-06"


@async_test
async def test_missing_weather_waits_for_its_first_usable_state() -> None:
    async with ForecastHarness() as h:
        del h.ha.states[WEATHER]
        home = await h.client()
        (snapshot,) = of_type(home.drain(), "snapshot")
        weather = snapshot["model"]["item_001"]
        assert weather["state"] is None and "forecast" not in weather
        assert h.ha.forecast_requests == []

        h.ha.set_state(WEATHER, "sunny")
        await h.clock.advance(0)
        assert h.ha.live_forecast_subs().keys() == {WEATHER}
        changes = of_type(home.drain(), "diff")[-1]["changes"]
        assert changes["item_001"]["forecast"][0]["date"] == "2026-12-01"


@async_test
async def test_rapid_reentry_ignores_inflight_rows_even_when_entity_scope_is_unchanged() -> None:
    async with ForecastHarness() as h:
        await h.client()
        sub = h.ha.live_forecast_subs()[WEATHER]
        assert h.gateway.upstream.forecasts
        upstream = h.gateway.upstream
        scope = upstream.desired
        h.ha.initial = None
        leaving = asyncio.create_task(upstream.set_scope(scope, forecast_demand=frozenset()))
        returning = asyncio.create_task(upstream.set_scope(scope, forecast_demand=frozenset({WEATHER})))
        h.ha.push_forecast(WEATHER, [day(9)], sub=sub)
        await asyncio.gather(leaving, returning)
        await h.clock.advance(0)

        assert h.ha.forecast_unsubscribes == [sub]
        assert h.ha.live_forecast_subs()[WEATHER] != sub
        assert "forecast" not in h.gateway.project("home")["item_001"]
        assert h.gateway.upstream.forecasts == {}
