"""Daily weather forecasts over the single upstream socket: sanitising, scope and lifecycle."""

from __future__ import annotations

import json
import math
import random
from typing import Any

from panel_gateway.config import Limits
from panel_gateway.forecast import (
    MAX_DAYS,
    MAX_HOURS,
    forecast_date,
    sanitize_daily,
    sanitize_hourly,
)
from panel_gateway.upstream import Upstream
from tests.fakes import SYNTHETIC_HA_TOKEN, FakeClock, MockHA, MockHAConnection
from tests.harness import async_test

WEATHER = "weather.synthetic_home"
OTHER_WEATHER = "weather.synthetic_other"
LAMP = "light.fixture_lamp"


class ForecastHA(MockHA):
    """MockHA plus HA's ``weather/subscribe_forecast`` command. Hourly is refused until ``hours`` is set."""

    def __init__(self, states: dict[str, str] | None = None) -> None:
        super().__init__(states or {LAMP: "off", WEATHER: "sunny", OTHER_WEATHER: "cloudy"})
        self.unsupported: set[str] = set()
        self.forecast_requests: list[dict[str, Any]] = []
        self.forecast_unsubscribes: list[int] = []
        self.initial: list[Any] | None = [day(1, "sunny", 20, 10, 5)]
        self.hours: list[Any] | None = None
        self.fc_subs: dict[tuple[int, int], str] = {}  # (connection, subscription id) -> entity, daily
        self.hour_subs: dict[tuple[int, int], str] = {}
        # What HA does with an extra: "refuse" or "silent". Without either it answers.
        self.extras: dict[str, str] = {}  # "sun" or "hourly" -> behaviour

    def handle(self, conn: MockHAConnection, msg: dict[str, Any]) -> None:
        mid = msg.get("id")
        sun = msg.get("type") == "subscribe_entities" and "sun.sun" in msg["entity_ids"]
        behaviour = self.extras.get("sun" if sun else str(msg.get("forecast_type")))
        if behaviour is not None:
            (self.subscriptions.append(msg["entity_ids"]) if sun else self.forecast_requests.append(msg))
            if behaviour == "refuse":
                conn.push({"id": mid, "type": "result", "success": False, "error": {"code": "refused"}})
            return
        if conn.authed and msg.get("type") == "weather/subscribe_forecast":
            self.forecast_requests.append(msg)
            eid = msg.get("entity_id")
            kind = msg.get("forecast_type")
            if eid not in self.states or eid in self.unsupported or (kind != "daily" and self.hours is None):
                conn.push({"id": mid, "type": "result", "success": False, "error": {"code": "forecast_not_supported"}})
                return
            assert isinstance(mid, int) and isinstance(eid, str)
            (self.fc_subs if kind == "daily" else self.hour_subs)[(id(conn), mid)] = eid
            conn.push({"id": mid, "type": "result", "success": True, "result": None})
            rows = self.initial if kind == "daily" else self.hours
            conn.push({"id": mid, "type": "event", "event": {"type": kind, "forecast": rows}})
            return
        if conn.authed and msg.get("type") == "unsubscribe_events":
            key = (id(conn), msg.get("subscription"))
            if key in self.fc_subs or key in self.hour_subs:
                self.fc_subs.pop(key, None)
                self.hour_subs.pop(key, None)
                self.forecast_unsubscribes.append(msg["subscription"])
                conn.push({"id": mid, "type": "result", "success": True, "result": None})
                return
        super().handle(conn, msg)

    def live_forecast_subs(self) -> dict[str, int]:
        live = {id(c) for c in self.connections}
        return {eid: sub for (cid, sub), eid in self.fc_subs.items() if cid in live}

    def push_forecast(self, eid: str, forecast: Any, kind: str = "daily", sub: int | None = None) -> None:
        sub = self.live_forecast_subs()[eid] if sub is None else sub
        for conn in self.connections:
            conn.push({"id": sub, "type": "event", "event": {"type": kind, "forecast": forecast}})


def day(n: int, condition: str = "rainy", high: Any = 12, low: Any = 3, rain: Any = 40, **extra: Any) -> dict[str, Any]:
    return {
        "datetime": f"2026-12-{n:02d}T00:00:00+00:00",
        "condition": condition,
        "temperature": high,
        "templow": low,
        "precipitation_probability": rain,
        **extra,
    }


class Counter:
    def __init__(self) -> None:
        self.changed = 0

    def upstream_changed(self) -> None:
        self.changed += 1

    def upstream_availability(self, available: bool) -> None:
        pass


def make(
    ha: MockHA, clock: FakeClock, forecast: frozenset[str] = frozenset({WEATHER, OTHER_WEATHER}), hourly: bool = False,
) -> Upstream:
    return Upstream(
        transport=ha,
        url="ws://ha.invalid/api/websocket",
        token=lambda: SYNTHETIC_HA_TOKEN,
        entity_ids=frozenset({LAMP, WEATHER, OTHER_WEATHER}),
        allowed_calls=frozenset(),
        clock=clock,
        rng=random.Random(1),
        limits=Limits(),
        forecast_entities=forecast,
        weather_extras=hourly,
    )


async def started(
    scope: frozenset[str] = frozenset({LAMP, WEATHER}), **kw: Any
) -> tuple[FakeClock, ForecastHA, Upstream, Counter]:
    clock, ha = FakeClock(), ForecastHA()
    up = make(ha, clock, **kw)
    counter = Counter()
    up.add_listener(counter)
    await up.set_scope(scope)
    await up.start()
    await clock.advance(0)
    assert up.available
    return clock, ha, up, counter


# -- sanitising ------------------------------------------------------------------------


def test_date_is_the_producers_written_day() -> None:
    assert forecast_date("2026-12-14T00:00:00+00:00") == "2026-12-14"  # midnight UTC
    assert forecast_date("2026-12-14T00:00:00Z") == "2026-12-14"
    assert forecast_date("2026-12-14T05:00:00+00:00") == "2026-12-14"  # local midnight, US east, in UTC
    assert forecast_date("2026-12-14T00:00:00-05:00") == "2026-12-14"  # local midnight with offset
    assert forecast_date("2026-12-14T17:00:00+00:00") == "2026-12-14"  # local noon in UTC
    assert forecast_date("2026-12-14") == "2026-12-14"
    for bad in (None, 5, "", "tomorrow", "2026-13-01", "2026-12-14T25:00:00", "x" * 100):
        assert forecast_date(bad) is None


def test_rows_carry_exactly_the_allowlisted_fields() -> None:
    rows = sanitize_daily(
        {"type": "daily", "forecast": [day(1, "sunny", 20.5, -3, 0, humidity=90, wind_speed=4, summary="private text")]}
    )
    assert rows == [{"date": "2026-12-01", "condition": "sunny", "high": 20.5, "low": -3, "precipitation": 0}]


def test_an_amount_is_kept_only_when_the_source_reports_no_chance() -> None:
    rows = sanitize_daily({"type": "daily", "forecast": [
        day(1, rain=None, precipitation=0.61), day(2, rain=30, precipitation=0.61), day(3, rain=None, precipitation=0),
        day(4, rain=None, precipitation=-1), day(5, rain=None, precipitation="0.6"), day(6, rain=None, precipitation=math.nan),
    ]})
    assert rows is not None
    assert [row.get("amount") for row in rows] == [0.61, None, None, None, None, None]
    assert [row["precipitation"] for row in rows] == [None, 30, None, None, None, None]


def hour(n: int, condition: str = "cloudy", temperature: Any = 40, **extra: Any) -> dict[str, Any]:
    return {"datetime": f"2026-12-{1 + n // 24:02d}T{n % 24:02d}:00:00+00:00", "condition": condition, "temperature": temperature, **extra}


def test_hours_are_bounded_later_each_time_and_need_an_instant_and_a_temperature() -> None:
    rows = sanitize_hourly({"type": "hourly", "forecast": [
        hour(3, humidity=90, summary="private"), hour(3), hour(1), hour(4, "<b>", precipitation=0.05),
        hour(5, temperature=None), hour(6, temperature=math.inf), {**hour(7), "datetime": "2026-12-01T07:00:00"},
        {**hour(8), "datetime": "nope"}, "not a row", hour(9, precipitation_probability=20, precipitation=1),
    ]})
    start = 1_796_094_000_000
    assert rows == [
        {"at": start, "condition": "cloudy", "temperature": 40, "precipitation": None},
        {"at": start + 3_600_000, "condition": None, "temperature": 40, "precipitation": None, "amount": 0.05},
        {"at": start + 6 * 3_600_000, "condition": "cloudy", "temperature": 40, "precipitation": 20},
    ]
    many = sanitize_hourly({"type": "hourly", "forecast": [hour(n) for n in range(48)]})
    assert many is not None and len(many) == MAX_HOURS
    for event in (None, {"type": "daily", "forecast": [hour(1)]}, {"type": "hourly", "forecast": None}, {"type": "hourly", "forecast": []}):
        assert sanitize_hourly(event) is None


def test_invalid_fields_become_none_and_bad_rows_are_dropped() -> None:
    rows = sanitize_daily(
        {
            "type": "daily",
            "forecast": [
                day(1, "<script>", math.nan, math.inf, 101),
                day(2, 7, True, "3", -1),  # type: ignore[arg-type]
                {"datetime": "nope", "condition": "sunny"},
                "not a row",
                day(2, "sunny"),  # repeated day
                day(1, "sunny"),  # out of order
                day(3, "snowy", 1e9, None, 100.0),
            ],
        }
    )
    assert rows == [
        {"date": "2026-12-01", "condition": None, "high": None, "low": None, "precipitation": None},
        {"date": "2026-12-02", "condition": None, "high": None, "low": None, "precipitation": None},
        {"date": "2026-12-03", "condition": "snowy", "high": None, "low": None, "precipitation": 100.0},
    ]


def test_at_most_seven_days_and_non_daily_or_malformed_is_no_data() -> None:
    rows = sanitize_daily({"type": "daily", "forecast": [day(n) for n in range(1, 15)]})
    assert rows is not None and len(rows) == MAX_DAYS
    assert [r["date"] for r in rows][-1] == "2026-12-07"
    events: list[object] = [
        None,
        [],
        {"type": "hourly", "forecast": [day(1)]},
        {"type": "daily", "forecast": None},
        {"type": "daily", "forecast": {"0": day(1)}},
        {"type": "daily", "forecast": []},
        {"type": "daily", "forecast": [{"condition": "sunny"}]},
    ]
    for event in events:
        assert sanitize_daily(event) is None


# -- lifecycle on the upstream socket --------------------------------------------------------


@async_test
async def test_one_daily_subscription_per_authorised_active_weather_entity() -> None:
    clock, ha, up, counter = await started(forecast=frozenset({WEATHER, LAMP, "weather.not_allowlisted"}))
    assert [(m["entity_id"], m["forecast_type"]) for m in ha.forecast_requests] == [(WEATHER, "daily")]
    assert up.forecasts == {WEATHER: [{"date": "2026-12-01", "condition": "sunny", "high": 20, "low": 10, "precipitation": 5}]}
    assert counter.changed >= 1
    assert ha.service_calls == []
    assert not any(m.get("type") == "call_service" for m in ha.received)
    # A later scope kick that does not change the wanted set sends nothing new.
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await clock.advance(0)
    assert len(ha.forecast_requests) == 1
    await up.stop()


@async_test
async def test_unauthorised_or_inactive_weather_entity_is_never_subscribed() -> None:
    clock, ha, up, _ = await started(scope=frozenset({LAMP, OTHER_WEATHER}), forecast=frozenset({WEATHER}))
    assert ha.forecast_requests == []
    assert up.forecasts == {}
    ha.push_raw_event({"type": "daily", "forecast": [day(1)]})  # forged on the entity subscription
    await clock.advance(0)
    assert up.forecasts == {}
    await up.stop()


@async_test
async def test_latest_event_replaces_and_identical_does_not_notify() -> None:
    clock, ha, up, counter = await started()
    ha.push_forecast(WEATHER, [day(2, "pouring"), day(3, "fog")])
    await clock.advance(0)
    assert [(r["date"], r["condition"]) for r in up.forecasts[WEATHER]] == [("2026-12-02", "pouring"), ("2026-12-03", "fog")]
    before = counter.changed
    ha.push_forecast(WEATHER, [day(2, "pouring"), day(3, "fog")])
    await clock.advance(0)
    assert counter.changed == before
    await up.stop()


@async_test
async def test_malformed_or_null_forecast_removes_data_and_keeps_states() -> None:
    clock, ha, up, counter = await started()
    before = counter.changed
    ha.push_forecast(WEATHER, None)
    await clock.advance(0)
    assert WEATHER not in up.forecasts and counter.changed == before + 1
    ha.push_forecast(WEATHER, [day(1)], kind="hourly")
    ha.push_forecast(WEATHER, "garbage")
    sub = ha.live_forecast_subs()[WEATHER]
    for conn in ha.connections:
        conn.push({"id": sub, "type": "event", "event": "not-a-dict"})
        conn.push({"id": sub, "type": "event"})
        conn.push({"id": sub, "type": "weird"})
    await clock.advance(0)
    assert up.forecasts == {}
    assert up.available and up.states[LAMP] == "off" and up.scope_ready(frozenset({LAMP, WEATHER}))
    ha.push_forecast(WEATHER, [day(4)])
    await clock.advance(0)
    assert [r["date"] for r in up.forecasts[WEATHER]] == ["2026-12-04"]
    await up.stop()


@async_test
async def test_unsupported_entity_has_no_data_is_not_retried_and_breaks_nothing() -> None:
    clock, ha = FakeClock(), ForecastHA()
    ha.unsupported.add(WEATHER)
    up = make(ha, clock)
    await up.set_scope(frozenset({LAMP, WEATHER, OTHER_WEATHER}))
    await up.start()
    await clock.advance(0)
    assert up.available and up.scope_ready(frozenset({LAMP, WEATHER, OTHER_WEATHER}))
    assert WEATHER not in up.forecasts and OTHER_WEATHER in up.forecasts
    assert ha.connect_attempts == 1
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await clock.advance(0)
    assert [m["entity_id"] for m in ha.forecast_requests].count(WEATHER) == 1
    assert up.forecasts == {}
    # Reactivation asks again: support may have changed.
    ha.unsupported.clear()
    await up.set_scope(frozenset({LAMP}))
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await clock.advance(0)
    assert WEATHER in up.forecasts
    await up.stop()


@async_test
async def test_scope_change_tears_down_and_late_messages_are_ignored() -> None:
    clock, ha, up, counter = await started()
    sub = ha.live_forecast_subs()[WEATHER]
    before = counter.changed
    await up.set_scope(frozenset({LAMP}))
    await clock.advance(0)
    assert up.forecasts == {} and counter.changed > before
    assert ha.forecast_unsubscribes == [sub] and ha.live_forecast_subs() == {}
    # Late event and late results for the torn-down subscription change nothing.
    for conn in ha.connections:
        conn.push({"id": sub, "type": "event", "event": {"type": "daily", "forecast": [day(9)]}})
        conn.push({"id": sub, "type": "result", "success": False})
        conn.push({"id": sub, "type": "result", "success": True, "result": None})
    await clock.advance(0)
    assert up.forecasts == {} and up.available and up.states == {LAMP: "off"}
    # Reactivation subscribes afresh under a new id.
    ha.initial = [day(5, "windy")]
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await clock.advance(0)
    assert ha.live_forecast_subs()[WEATHER] != sub
    assert [r["date"] for r in up.forecasts[WEATHER]] == ["2026-12-05"]
    # An empty scope tears down too.
    await up.set_scope(frozenset())
    await clock.advance(0)
    assert up.forecasts == {} and ha.live_forecast_subs() == {}
    await up.stop()


@async_test
async def test_reconnect_clears_then_resubscribes() -> None:
    clock, ha, up, _ = await started()
    assert WEATHER in up.forecasts
    for conn in list(ha.connections):
        conn.drop()
    await clock.advance(0)
    assert not up.available and up.forecasts == {}
    ha.initial = [day(6, "hail")]
    await clock.advance(2.5)
    assert up.available and up.reconnects == 1
    assert [r["condition"] for r in up.forecasts[WEATHER]] == ["hail"]
    assert len(ha.live_forecast_subs()) == 1
    assert len(ha.forecast_requests) == 2
    await up.stop()


@async_test
async def test_unavailable_entity_resubscribes_and_gets_fresh_forecast_on_recovery() -> None:
    clock, ha, up, _ = await started()
    sub = ha.live_forecast_subs()[WEATHER]
    assert WEATHER in up.forecasts
    ha.set_state(WEATHER, "unavailable")
    await clock.advance(0)
    assert WEATHER not in up.forecasts
    assert ha.forecast_unsubscribes == [sub]
    assert ha.live_forecast_subs() == {}
    ha.push_forecast(WEATHER, [day(9)], sub=sub)
    await clock.advance(0)
    assert WEATHER not in up.forecasts

    ha.initial = [day(7)]
    ha.set_state(WEATHER, "rainy")
    ha.push_forecast(WEATHER, [day(9)], sub=sub)
    await clock.advance(0)
    assert ha.live_forecast_subs()[WEATHER] != sub
    assert [r["date"] for r in up.forecasts[WEATHER]] == ["2026-12-07"]
    await up.stop()


@async_test
async def test_slow_forecast_result_never_delays_scope_ack() -> None:
    clock, ha = FakeClock(), ForecastHA()
    original = ha.handle
    held: list[tuple[MockHAConnection, dict[str, Any]]] = []

    def holding(conn: MockHAConnection, msg: dict[str, Any]) -> None:
        if msg.get("type") == "weather/subscribe_forecast":
            held.append((conn, msg))
            return
        original(conn, msg)

    ha.handle = holding  # type: ignore[method-assign]
    up = make(ha, clock)
    await up.start()
    await clock.advance(0)
    await up.set_scope(frozenset({LAMP, WEATHER}))  # returns although HA has not answered the forecast
    assert up.scope_ready(frozenset({LAMP, WEATHER})) and up.forecasts == {}
    await clock.advance(30)  # no timeout or reconnect follows an unanswered forecast
    assert up.available and ha.connect_attempts == 1
    for conn, msg in held:
        original(conn, msg)
    await clock.advance(0)
    assert WEATHER in up.forecasts
    await up.stop()


@async_test
async def test_stop_and_restart_leave_nothing_behind() -> None:
    clock, ha, up, _ = await started()
    await up.stop()
    await clock.advance(0)
    assert up._task is None
    text = json.dumps(up.forecasts)
    assert SYNTHETIC_HA_TOKEN not in text
    await up.start()
    await clock.advance(0)
    assert len(ha.live_forecast_subs()) == 1 and WEATHER in up.forecasts
    await up.stop()


@async_test
async def test_hours_have_their_own_subscription_and_leave_with_the_days() -> None:
    clock, ha = FakeClock(), ForecastHA()
    ha.hours = [hour(1), hour(2)]
    up = make(ha, clock, hourly=True)
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await up.start()
    await clock.advance(0)
    assert [(m["entity_id"], m["forecast_type"]) for m in ha.forecast_requests] == [(WEATHER, "daily"), (WEATHER, "hourly")]
    assert len(up.hourly[WEATHER]) == 2 and len(up.forecasts[WEATHER]) == 1
    # Each answers only for itself: hours on the daily subscription clear the days and nothing else.
    ha.push_forecast(WEATHER, [hour(5)], kind="hourly")
    await clock.advance(0)
    assert WEATHER not in up.forecasts and len(up.hourly[WEATHER]) == 2
    ha.push_forecast(WEATHER, [day(4)])
    await up.set_scope(frozenset({LAMP}))
    await clock.advance(0)
    assert up.hourly == {} and up.forecasts == {} and ha.hour_subs == {} and len(ha.forecast_unsubscribes) == 2
    await up.stop()


@async_test
async def test_a_source_without_hours_keeps_its_days_and_is_not_asked_again() -> None:
    clock, ha = FakeClock(), ForecastHA()
    up = make(ha, clock, hourly=True)
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await up.start()
    await clock.advance(0)
    assert up.hourly == {} and len(up.forecasts[WEATHER]) == 1 and len(ha.forecast_requests) == 2
    await up.set_scope(frozenset({LAMP, WEATHER}))
    await clock.advance(0)
    assert len(ha.forecast_requests) == 2
    await up.stop()
