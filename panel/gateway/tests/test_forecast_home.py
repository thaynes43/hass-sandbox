"""Forecast demand and projection through the connected Home gateway."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from datetime import UTC, date, datetime
from typing import Any

import pytest

from panel_gateway import upstream
from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.forecast import MAX_DAYS
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from panel_gateway.weather_home import (
    air_words,
    amount_words,
    old_words,
    sun_row,
    wind_words,
)
from tests.fakes import FakeClock, PanelClient
from tests.harness import Harness, async_test, make_config, of_type
from tests.test_forecast import LAMP, OTHER_WEATHER, WEATHER, ForecastHA, day, hour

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
        self.wall = datetime(2026, 11, 30, 17, tzinfo=UTC)  # before every made-up day
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7), wall=lambda: self.wall)
        self.app = create_app(self.gateway)
        self.clients: list[PanelClient] = []


@async_test
async def test_home_forecast_uses_only_the_approved_feature_and_bounded_fields() -> None:
    async with ForecastHarness() as h:
        h.ha.initial = [day(n, summary="private text", humidity=92, entity_id=WEATHER) for n in range(1, 10)]
        home = await h.client()
        model = h.gateway.project("home")
        assert [(m["entity_id"], m["forecast_type"]) for m in h.ha.forecast_requests] == [(WEATHER, "daily"), (WEATHER, "hourly")]
        assert [key for key, value in model.items() if "forecast" in value] == ["item_001"]
        assert model["item_001"] == {
            "label": "Reading", "group": "weather", "kind": "weather", "state": "sunny",
            "attributes": {"temperature": 21},
            "forecast": [
                {"date": f"2026-12-{n:02d}", "condition": "rainy", "high": 12, "low": 3, "precipitation": 40}
                for n in range(1, MAX_DAYS + 1)
            ],
            "said": {"value": "21°", "detail": "Sunny", "tone": "idle"}, "facts": [["Temperature", "21°"]],
            "sky": {
                "value": "21°", "condition": "Sunny", "detail": "", "icon": "weather", "at": 21,
                "days": [
                    {
                        "date": f"2026-12-{n:02d}", "short": f"{date(2026, 12, n):%a}", "name": f"{date(2026, 12, n):%A}", "monthDay": f"Dec {n}",
                        "condition": "Rainy", "icon": "weather-rainy", "high": "12°", "low": "3°", "range": [3, 12], "precipitation": "40%",
                        "said": "Rainy, high 12°, low 3°, 40% chance of precipitation",
                    }
                    for n in range(1, MAX_DAYS + 1)
                ],
            },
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
            "said": {"value": "21°", "detail": "Sunny", "tone": "idle"}, "facts": [["Temperature", "21°"]],
            "sky": {"value": "21°", "condition": "Sunny", "detail": "", "icon": "weather", "at": 21, "days": []},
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
        # Home reads the sun beside its own entities, never in their subscription. A room does not read it.
        assert h.ha.subscriptions == [*initial_scopes, ["sun.sun"]]
        h.ha.push_forecast(WEATHER, [day(9)], sub=sub)
        await h.clock.advance(0)
        assert h.gateway.upstream.forecasts == {}

        h.ha.initial = [day(2)]
        await home.send({"type": "view", "requestId": "to-home", "viewId": "home"})
        assert h.ha.live_forecast_subs()[WEATHER] != sub
        assert h.gateway.project("home")["item_001"]["forecast"][0]["date"] == "2026-12-02"
        assert h.ha.subscriptions == [*initial_scopes, ["sun.sun"], ["sun.sun"]]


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


@pytest.mark.parametrize("ends", ["answer", "hours", "nothing", "refused", "unusable", "reconnect", "age"])
@async_test
async def test_the_way_back_home_has_the_last_forecast_until_the_new_one_or_its_limit(
    ends: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
        h.ha.states["sun.sun"] = "below_horizon"
        h.ha.hours = [hour(23, "partlycloudy"), hour(24)]
        home = await h.client()
        whole = h.gateway.project("home")["item_001"]
        assert whole["forecast"] and whole["night"] and whole["more"]["hours"]
        await home.send({"type": "view", "requestId": "to-room", "viewId": VIEW_IDS[2]})  # it has no weather
        await h.clock.advance(0)
        home.drain()
        assert h.ha.live_forecast_subs() == {} and h.gateway.upstream.forecasts == {}, "nothing stays subscribed"
        assert not {"forecast", "night", "more"} & h.gateway.project(ROOM)["item_006"].keys(), "never sent to a room"

        # HA takes its time with all three. Meanwhile something may end what was kept.
        h.ha.extras = dict.fromkeys(("sun", "daily", "hourly"), "refuse" if ends == "refused" else "silent")
        if ends == "unusable":
            h.ha.states[WEATHER] = "unavailable"
        elif ends == "reconnect":
            h.ha.go_down()
            await h.tick(home, 1)
            h.ha.up = True
            await h.tick(home, 10)
        elif ends == "hours":  # a room open all afternoon
            await h.tick(home, 3600, step=5)
        elif ends == "age":
            monkeypatch.setattr(upstream, "_KEPT_FORECAST", 60)
            await h.tick(home, 61, step=5)
        h.ha.attributes[WEATHER] = {"temperature": 15}
        await home.send({"type": "view", "requestId": "to-home", "viewId": "home"})
        await h.clock.advance(0)
        (snapshot,) = of_type(home.drain(), "snapshot")
        first = snapshot["model"]["item_001"]
        if ends in ("answer", "hours", "nothing"):
            assert first["attributes"] == {"temperature": 15}, "the reading itself is the new one"
            assert (first["forecast"], first["night"], first["more"]["hours"]) == (
                whole["forecast"], True, whole["more"]["hours"]), "and the card is whole from the first answer on"
            sub = next(m["id"] for m in reversed(h.ha.forecast_requests) if m["forecast_type"] == "daily")
            h.ha.push_forecast(WEATHER, None if ends == "nothing" else [day(2, "snowy")], sub=sub)
            await h.clock.advance(0)
            now = h.gateway.project("home")["item_001"]
            assert [row["condition"] for row in now.get("forecast", [])] == ([] if ends == "nothing" else ["snowy"])
            assert now["night"] is True, "each of the three waits for its own answer"
        else:
            assert not {"forecast", "night"} & h.gateway.project("home")["item_001"].keys()
        if ends == "unusable":  # nor once it is usable again
            h.ha.set_state(WEATHER, "sunny")
            await h.clock.advance(0)
            weather = h.gateway.project("home")["item_001"]
            assert weather["state"] == "sunny" and "forecast" not in weather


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


@async_test
async def test_home_weather_carries_amounts_wind_hours_night_and_credit_in_words() -> None:
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)  # 5:30 PM at the house
        h.ha.states["sun.sun"] = "below_horizon"
        h.ha.attributes["sun.sun"] = {
            "next_rising": "2026-12-02T12:00:00+00:00", "next_setting": "2026-12-02T21:30:00+00:00", "azimuth": 250,
        }
        h.ha.attributes[WEATHER] = {
            "temperature": 41, "pressure": 30.428, "pressure_unit": "inHg", "wind_speed": 7.6, "wind_bearing": 310, "wind_speed_unit": "mph", "precipitation_unit": "in",
            "attribution": "Weather forecast from met.no, delivered by the Norwegian Meteorological Institute.",
        }
        h.ha.initial = [
            day(1, "partlycloudy", 38, 27, None), day(2, "rainy", 45, 36, None, precipitation=0.61),
            day(3, "snowy", 33, 24, None, precipitation=0.4), day(4, "rainy", 40, 30, None, precipitation=0.02),
        ]
        h.ha.hours = [
            hour(23, "partlycloudy", 40), hour(24 + 5, "cloudy", 34), hour(24 + 11, "sunny", 30), hour(24 + 12, "sunny", 31, precipitation_probability=0),
            hour(24 + 14, "rainy", 33, precipitation=0.054), hour(24 + 22, "partlycloudy", 36, precipitation_probability=35),
        ]
        home = await h.client()
        weather = h.gateway.project("home")["item_001"]
        assert weather["state"] == "sunny" and weather["night"] is True and weather["attributes"] == {"temperature": 41}
        assert [row.get("amount") for row in weather["forecast"]] == [None, "0.6 in", None, None]
        assert weather["more"]["air"] == "Wind 8 mph NW · Pressure 30.43 inHg" and weather["more"]["source"] == "Forecast: MET Norway"
        assert [(row["hour"], row["condition"], row.get("precipitation")) for row in weather["more"]["hours"]] == [
            ("6 PM", "partlycloudy-night", None), ("Wed 12 AM", "cloudy", None), ("6 AM", "clear-night", None), ("7 AM", "sunny", None),
            ("9 AM", "rainy", "0.05 in"), ("5 PM", "partlycloudy-night", "35%"),
        ]
        assert [row["icon"] for row in weather["more"]["hours"][:3]] == ["weather-partlycloudy-night", "weather-cloudy", "moon"]
        assert [weather["sky"][key] for key in ("condition", "icon")] == ["Clear night", "moon"]
        assert [row.get("precipitation") for row in weather["sky"]["days"]] == [None, "0.6 in", None, None]
        assert weather["sky"]["days"][0]["dark"]["icon"] == "weather-partlycloudy-night"
        sent = json.dumps(home.drain())
        for private in ("30.428", "azimuth", "sun.sun", "Norwegian", "wind_speed", "next_rising"):
            assert private not in sent
        # Only the approved feature gets any of it.
        assert all(not {"more", "night"} & value.keys() for key, value in h.gateway.project("home").items() if key != "item_001")


@async_test
async def test_todays_range_keeps_what_was_measured_and_starts_again_at_midnight() -> None:
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 12, tzinfo=UTC)
        h.ha.attributes[WEATHER] = {"temperature": 25}
        h.ha.initial = [day(1, high=38, low=27), day(2, high=44, low=30)]
        await h.client()

        def ranges() -> list[tuple[object, object]]:
            return [(row["low"], row["high"]) for row in h.gateway.project("home")["item_001"]["forecast"]]

        assert ranges() == [(25, 38), (30, 44)]
        for temperature in (46, 33):
            h.ha.push_raw_event({"c": {WEATHER: {"+": {"a": {"temperature": temperature}}}}})
            await h.clock.advance(0)
        # By evening the source only forecasts the hours left. The day still ran from 25 to 46.
        h.ha.push_forecast(WEATHER, [day(1, high=34, low=31), day(2, high=44, low=30)])
        await h.clock.advance(0)
        assert ranges() == [(25, 46), (30, 44)]
        h.ha.push_forecast(WEATHER, [day(1, high=None, low=31), day(2, high=44, low=30)])
        await h.clock.advance(0)
        assert ranges()[0] == (25, None)  # a value the source leaves out is not filled in
        h.wall = datetime(2026, 12, 2, 5, 1, tzinfo=UTC)  # one minute past midnight at the house
        assert ranges() == [(31, None), (30, 44)]


def test_words_need_a_known_unit_and_say_nothing_for_nothing() -> None:
    assert [amount_words(v, "in", "rainy") for v in (0.04, 0.05001, 1, None, True, "2")] == [None, "0.1 in", "1.0 in", None, None, None]
    assert [amount_words(v, "mm", "rainy") for v in (0.4, 12.4)] == [None, "12 mm"]
    assert amount_words(0.4, "mm", "rainy", hourly=True) == "0.4 mm"
    assert amount_words(2, "furlong", "rainy") is None and amount_words(2, "in", "snowy") is None
    mph = {"wind_speed_unit": "mph"}
    assert wind_words({**mph, "wind_speed": 0.3, "wind_bearing": 90}) == "Calm"
    assert wind_words({**mph, "wind_speed": 12}) == "Wind 12 mph"
    assert [wind_words({**mph, "wind_speed": 5, "wind_bearing": b}) for b in (0, 11, 23, 152, 359)] == [
        "Wind 5 mph N", "Wind 5 mph N", "Wind 5 mph NNE", "Wind 5 mph SSE", "Wind 5 mph N"]
    assert wind_words({"wind_speed": 5, "wind_speed_unit": "parsec"}) is None and wind_words(mph) is None
    assert air_words({"pressure": 1013.6, "pressure_unit": "hPa"}) == "Pressure 1014 hPa"
    assert air_words({**mph, "wind_speed": 5, "pressure": 3, "pressure_unit": "bar"}) == "Wind 5 mph"
    assert air_words({"pressure": 0, "pressure_unit": "hPa"}) is None and air_words({"pressure": 30}) is None


@pytest.mark.parametrize("sun", ["answer", "missing", "refuse", "silent"])
@pytest.mark.parametrize("hourly", ["answer", "refuse", "silent"])
@async_test
async def test_the_extras_never_hold_back_or_break_a_live_home(sun: str, hourly: str) -> None:
    """The sun and the hours are extras. Whatever HA does with them, Home is live at once and stays so."""
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
        h.ha.extras = {kind: how for kind, how in (("sun", sun), ("hourly", hourly)) if how in ("refuse", "silent")}
        if sun != "missing":  # HA leaves an entity it may not show out of its first event
            h.ha.states["sun.sun"] = "below_horizon"
        h.ha.hours = [hour(23, "partlycloudy"), hour(24)]
        home = await h.client()
        # No time has passed, and Home's own request names Home's entities and nothing else.
        (snapshot,) = of_type(home.drain(), "snapshot")
        assert snapshot["available"] and snapshot["model"]["item_001"]["forecast"]
        assert h.ha.subscriptions == [sorted({WEATHER, OTHER_WEATHER, TEMP}), ["sun.sun"]]
        asked = len(h.ha.forecast_requests)
        later = await h.tick(home, 180)
        weather = h.gateway.project("home")["item_001"]
        assert weather.get("night") is (True if sun == "answer" else None)
        assert bool(weather.get("more", {}).get("hours")) is (hourly == "answer")
        # Not asked again, not reconnected, and never shown as unavailable.
        assert (asked, len(h.ha.forecast_requests), len(h.ha.subscriptions), len(h.ha.connections)) == (2, 2, 2, 1)
        assert h.gateway.upstream.reconnects == 0 and not [m for m in later if m.get("available") is False]


@async_test
async def test_the_sun_is_followed_beside_home_and_forgotten_with_it() -> None:
    async with ForecastHarness() as h:
        h.ha.states["sun.sun"] = "above_horizon"
        home = await h.client()
        h.ha.states[WEATHER] = "partlycloudy"
        assert "night" not in h.gateway.project("home")["item_001"]
        h.ha.set_state("sun.sun", "below_horizon")
        await h.clock.advance(0)
        assert h.gateway.project("home")["item_001"]["night"] is True
        h.ha.push_raw_event({"r": ["sun.sun"]})
        await h.clock.advance(0)
        assert "night" not in h.gateway.project("home")["item_001"]
        await home.send({"type": "view", "requestId": "to-room", "viewId": ROOM})
        await h.clock.advance(0)
        assert h.gateway.upstream.sun == {} and h.gateway.upstream.available
        assert not [ids for conn in h.ha.connections for ids in conn.subs.values() if "sun.sun" in ids]


def test_only_a_usable_sun_is_read() -> None:
    first = sun_row(None, {"a": {"sun.sun": {"s": "above_horizon", "a": {"next_rising": "r", "next_setting": "s", "azimuth": 9}}}})
    assert first == {"state": "above_horizon", "next_rising": "r", "next_setting": "s"}
    assert sun_row(first, {"c": {"sun.sun": {"+": {"a": {"azimuth": 10, "next_setting": "t"}}}}}) == {**first, "next_setting": "t"}
    assert sun_row(first, {"c": {"sun.sun": {"+": {"s": "below_horizon"}}}}) == {**first, "state": "below_horizon"}
    assert first["state"] == "above_horizon"  # the row handed in is not changed
    unusable: tuple[object, ...] = ({"a": {}}, {"a": {"sun.sun": {"s": "unavailable"}}}, {"a": {"sun.sun": "x"}}, {"a": None}, None)
    for event in unusable:
        assert sun_row(None, event) is None
    assert sun_row(first, {"c": {"sun.sun": {"+": {"s": "unknown"}}}}) is None and sun_row(first, {"r": ["sun.sun"]}) is None


@async_test
async def test_weather_that_stopped_updating_says_since_when_without_any_event() -> None:
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 11, 40, tzinfo=UTC)  # 6:40 AM at the house
        h.ha.initial = [day(1, high=38, low=27), day(2)]
        h.ha.hours = [hour(12, temperature=30), hour(13, temperature=32), hour(20)]  # answered between 6 and 7 AM
        home = await h.client()
        assert "old" not in h.gateway.project("home")["item_001"]
        # One refresh without an answer stays silent: 57 minutes twice, at the worst place in the hour.
        h.wall = datetime(2026, 12, 1, 13, 54, tzinfo=UTC)
        assert "old" not in h.gateway.project("home")["item_001"]
        home.drain()
        # Nothing arrives from HA. The display still hears about it, with its next minute.
        h.wall = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
        changes = [diff["changes"] for diff in of_type(await h.tick(home, 61), "diff")]
        assert [change["item_001"]["old"] for change in changes if "item_001" in change] == ["Updated 6 AM"]
        # The next answer clears it.
        h.ha.push_forecast(WEATHER, [hour(15), hour(16)], kind="hourly", sub=next(sub for _, sub in h.ha.hour_subs))
        await h.clock.advance(0)
        assert "old" not in h.gateway.project("home")["item_001"]


@async_test
async def test_without_hours_the_age_comes_from_has_own_time_of_the_entity() -> None:
    async with ForecastHarness() as h:
        h.wall = datetime(2026, 12, 1, 23, tzinfo=UTC)  # 6 PM at the house
        h.ha.initial = [day(1, high=38, low=27), day(2, high=44, low=30)]
        # Also right after a restart of the gateway, which HA answers at once with whatever it holds.
        h.ha.last_changed[WEATHER] = datetime(2026, 12, 1, 19, 12, tzinfo=UTC).timestamp()
        h.ha.attributes[WEATHER] = {"temperature": 55}
        await h.client()
        weather = h.gateway.project("home")["item_001"]
        assert weather["old"] == "Updated 2 PM"
        assert weather["forecast"][0]["high"] == 38  # an old reading does not stretch today's range
        h.ha.push_raw_event({"c": {WEATHER: {"+": {"lu": h.wall.timestamp(), "a": {"temperature": 40}}}}})
        await h.clock.advance(0)
        weather = h.gateway.project("home")["item_001"]
        assert "old" not in weather and weather["forecast"][0]["high"] == 40


def test_the_age_names_the_day_once_it_is_not_today() -> None:
    now = datetime(2026, 12, 9, 15, tzinfo=UTC)
    assert [old_words(None, datetime(2026, 12, d, h, 30, tzinfo=UTC).timestamp(), now) for d, h in ((9, 12), (9, 11), (9, 4), (3, 20), (2, 20))] == [
        None, "Updated 6 AM", "Updated Tue 11 PM", "Updated Thu 3 PM", "Updated Dec 2"]
    assert old_words(None, None, now) is None and old_words(None, 1e300, now) is None


@async_test
async def test_a_refused_sun_and_hourly_forecast_are_asked_for_once_and_leave_no_trace(caplog: pytest.LogCaptureFixture) -> None:
    """HA leaves an entity its token may not read out of the answer, and refuses a forecast it does not have."""
    caplog.set_level(logging.DEBUG)
    async with ForecastHarness() as h:
        assert "sun.sun" not in h.ha.states and h.ha.hours is None
        h.wall = datetime(2026, 12, 1, 15, tzinfo=UTC)
        home = await h.client()
        (snapshot,) = of_type(home.drain(), "snapshot")
        weather = snapshot["model"]["item_001"]
        assert snapshot["available"] and weather["forecast"] and not {"night", "more", "old"} & weather.keys()
        requests, scopes = len(h.ha.forecast_requests), len(h.ha.subscriptions)
        assert [m["forecast_type"] for m in h.ha.forecast_requests] == ["daily", "hourly"]
        sent = len(h.ha.received)
        for minute in range(30):
            h.ha.push_raw_event({"c": {WEATHER: {"+": {"a": {"temperature": 19 + minute % 3}}}}})
            await h.tick(home, 60)
        assert (len(h.ha.forecast_requests), len(h.ha.subscriptions), len(h.ha.connections)) == (requests, scopes, 1)
        assert {m["type"] for m in h.ha.received[sent:]} <= {"ping"}
        assert h.gateway.project("home")["item_001"]["forecast"] == weather["forecast"]
        said = [r.getMessage() for r in caplog.records if r.name.startswith("panel_gateway")]
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert not [text for text in said if "sun" in text or "hourly" in text or "forecast" in text]
