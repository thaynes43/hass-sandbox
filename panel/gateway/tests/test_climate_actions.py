"""Offline contract vectors for the Home climate card. No HA or device IO."""

import asyncio
import json
from typing import Any

import pytest

from panel_gateway import climate_actions as climate
from panel_gateway.card_context import Refused
from panel_gateway.room_power import item_key

FIRST, SECOND = sorted(climate.TARGETS)
KEY = item_key("home", FIRST)
ATTRS = {
    "target_temp_low": 67, "target_temp_high": 73, "min_temp": 45, "max_temp": 92,
    "supported_features": 3, "target_temp_step": 0.5,
}


@pytest.fixture(autouse=True)
def nothing_sent() -> None:
    climate._sent.clear()


class Context:
    def __init__(self) -> None:
        self.entities = climate.TARGETS
        self.states = {FIRST: "auto", SECOND: "heat_cool"}
        self.attributes: dict[str, dict[str, Any]] = {entity: dict(ATTRS) for entity in self.entities}
        self.connected = True
        self.now = 1000.0
        self.calls: list[tuple[str, str, str | None, dict[str, Any]]] = []
        self.fail = False

    def valid(self) -> bool:
        return self.connected

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        assert self.valid() and not response
        self.calls.append((domain, service, target, data))
        if self.fail:
            raise ValueError("unconfirmed")
        return {"context": {"id": "test-only"}, "response": {"private": True}}

    def send(self, **body: Any) -> dict[str, Any]:
        return asyncio.run(climate.handle(self, body))

    def reading(self, key: str = KEY) -> dict[str, Any]:
        return next(row for row in self.send(op="read")["zones"] if row["key"] == key)

    def step(self, action: str = "lowUp", key: str = KEY) -> dict[str, str]:
        return {"op": "range", "key": key, "revision": self.reading(key)["range"]["revision"], "action": action}


def test_scoped_membership_no_labels_or_identifiers() -> None:
    ctx = Context()
    assert climate.TARGETS == {"climate.first_floor_ecobee", "climate.second_floor_ecobee"}
    assert climate.SERVICES == {("climate", "set_temperature"), ("climate", "set_hvac_mode")}
    assert climate.FIELDS == {target: {"min_temp", "max_temp", "target_temp_step", "supported_features", "hvac_modes"}
                              for target in climate.TARGETS}
    first = "binary_sensor.ecobee_study_sensor_occupancy"
    second = "sensor.second_floor_ecobee_temperature"
    ctx.entities |= {first, second, "sensor.unrelated", "climate.unrelated"}
    ctx.attributes[FIRST]["friendly_name"] = "private"
    assert ctx.reading()["members"] == [item_key("home", first)]
    assert ctx.reading(item_key("home", SECOND))["members"] == [item_key("home", second)]
    wire = json.dumps(ctx.send(op="read"))
    assert "private" not in wire and not any(entity in wire for entity in ctx.entities)
    ctx.entities -= {FIRST}
    assert [zone["key"] for zone in ctx.send(op="read")["zones"]] == [item_key("home", SECOND)]
    ctx.entities = frozenset()
    assert ctx.send(op="read") == {"zones": []}
    assert not ctx.calls


@pytest.mark.parametrize(("action", "pair"), [
    ("lowUp", (67.5, 73)), ("lowDown", (66.5, 73)), ("highUp", (67, 73.5)), ("highDown", (67, 72.5)),
])
@pytest.mark.parametrize("entity", [FIRST, SECOND])
def test_one_bounded_endpoint_only_ack_is_not_confirmation(action: str, pair: tuple[float, float], entity: str) -> None:
    ctx = Context()
    request = ctx.step(action, item_key("home", entity))
    assert ctx.send(**request) == {"status": "sent"}
    assert ctx.calls == [("climate", "set_temperature", entity, {"target_temp_low": pair[0], "target_temp_high": pair[1]})]
    assert ctx.attributes[entity] == ATTRS


def test_fractional_source_moves_one_grid_position_and_keeps_other_endpoint() -> None:
    ctx = Context()
    del ctx.attributes[FIRST]["target_temp_step"]
    ctx.attributes[FIRST].update(target_temp_low=67.2, target_temp_high=73.4)
    assert ctx.reading()["range"]["choices"] == {"lowUp": 68, "lowDown": 67, "highUp": 74, "highDown": 73}
    ctx.send(**ctx.step())
    assert ctx.calls[0][-1] == {"target_temp_low": 68, "target_temp_high": 73.4}


@pytest.mark.parametrize(("changes", "blocked"), [
    ({"target_temp_low": 60, "target_temp_high": 80}, ["lowDown", "highUp"]),
    ({"min_temp": 67, "max_temp": 73}, ["lowDown", "highUp"]),
    ({"target_temp_high": 69}, ["lowUp", "highDown"]),
])
def test_limits_and_separation_checked_again_on_submit(changes: dict[str, int], blocked: list[str]) -> None:
    ctx = Context()
    ctx.attributes[FIRST].update(changes)
    for action in blocked:
        assert action not in ctx.reading()["range"]["choices"]
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**ctx.step(action))
    assert not ctx.calls


@pytest.mark.parametrize("changes", [
    {"supported_features": 1}, {"supported_features": -1}, {"supported_features": True},
    {"supported_features": 2.0}, {"target_temp_step": 0.1}, {"target_temp_step": True},
    {"target_temp_low": "67"}, {"target_temp_low": 59.5}, {"target_temp_high": 81},
    {"target_temp_low": None}, {"target_temp_high": 68.5}, {"target_temp_high": 66},
    {"target_temp_low": float("nan")}, {"target_temp_high": float("inf")}, {"max_temp": 10**400},
    {"min_temp": None}, {"max_temp": 72}, {"temperature": 68}, {"target_temp_low": []},
])
def test_unsupported_ambiguous_or_invalid_cache_is_read_only(changes: dict[str, object]) -> None:
    ctx = Context()
    request = ctx.step()
    ctx.attributes[FIRST].update(changes)
    assert ctx.reading()["range"] is None
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    assert not ctx.calls


@pytest.mark.parametrize("mode", ["unknown", "unavailable", "off", "heat", "cool", "fan_only", ""])
def test_no_range_writes_without_an_active_pair(mode: str) -> None:
    ctx = Context()
    request = ctx.step()
    ctx.states[FIRST] = mode
    assert ctx.reading()["range"] is None
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    assert not ctx.calls


def test_recheck_both_endpoints_mode_limits_zone_mapping_and_epoch() -> None:
    ctx = Context()
    request = ctx.step()
    for name, value in [("target_temp_high", 74), ("target_temp_low", 68), ("target_temp_step", 1), ("min_temp", 61)]:
        ctx.attributes[FIRST] = {**ATTRS, name: value}
        with pytest.raises(ValueError, match="^conflict$"):
            ctx.send(**request)
    ctx.attributes[FIRST] = dict(ATTRS)
    ctx.states[FIRST] = "heat_cool"
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**request)
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**{**request, "key": item_key("home", SECOND)})
    ctx.states[FIRST] = "auto"
    ctx.entities -= {FIRST}
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**request)
    ctx.entities = climate.TARGETS
    ctx.connected = False
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(op="read")
    assert not ctx.calls


def test_closed_payloads_and_no_retries() -> None:
    ctx = Context()
    request = ctx.step()
    invalid: list[Any] = [None, True, 1, [], {}, "malformed"]
    malformed: list[dict[str, Any]] = [
        {}, {"op": "read", "key": KEY}, {"op": ["read"]}, {"op": "range"},
        *({k: v for k, v in request.items() if k != field} for field in request),
        *({**request, field: value} for field in request for value in invalid),
        {**request, "key": FIRST}, {**request, "key": item_key("rooms/primary", SECOND)},
        {**request, "service": "turn_off"}, {**request, "low": 66}, {**request, "action": "off"},
        {**request, "entity_id": SECOND}, {**request, "revision": request["revision"] + "\n"},
    ]
    for bad in malformed:
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**bad)
    assert not ctx.calls
    ctx.fail = True
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.send(**request)
    assert len(ctx.calls) == 1


def mode_request(ctx: Context, action: str, entity: str = FIRST) -> dict[str, str]:
    key = item_key("home", entity)
    return {"op": "mode", "key": key, "revision": ctx.reading(key)["modes"]["revision"], "action": action}


@pytest.mark.parametrize("entity", [FIRST, SECOND])
@pytest.mark.parametrize("action", ["heat", "cool", "auto", "heat_cool", "off"])
def test_mode_uses_exact_advertised_choice_and_never_sets_temperature(entity: str, action: str) -> None:
    ctx = Context()
    ctx.states[entity] = "heat" if action == "off" else "off"
    ctx.attributes[entity] = {"hvac_modes": ["heat_cool", "dry", "heat", "off", "cool", "auto"]}
    modes = ctx.reading(item_key("home", entity))["modes"]
    assert modes == {
        "mode": ctx.states[entity], "revision": modes["revision"], "targets": [None, None, None],
        "choices": ["off", "heat", "cool", "auto", "heat_cool"],
    }
    assert ctx.send(**mode_request(ctx, action, entity)) == {"status": "sent"}
    assert ctx.calls == [("climate", "set_hvac_mode", entity, {"hvac_mode": action})]


@pytest.mark.parametrize("offered", [
    None, [], "off,auto", ["off"], ["auto", "dry"], ["off", "heat_cool"], ["auto", "off", 1],
    ["auto", "off", "off"], ["auto", "off", []], ["auto", "off", "bad value"],
])
def test_missing_malformed_or_inconsistent_capabilities_hide_only_modes(offered: object) -> None:
    ctx = Context()
    ctx.attributes[FIRST]["hvac_modes"] = offered
    assert ctx.reading()["modes"] is None
    assert ctx.reading()["range"] is not None
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**{**ctx.step(), "op": "mode", "action": "off"})
    assert not ctx.calls


def test_recheck_mode_capabilities_targets_floor_grant_and_epoch_at_dispatch() -> None:
    ctx = Context()
    for entity in ctx.entities:
        ctx.states[entity] = "heat_cool"
        ctx.attributes[entity]["hvac_modes"] = ["heat_cool", "heat", "off", "fan_only"]
    request = mode_request(ctx, "heat")
    overrides: dict[str, Any]
    for overrides in (
        {"action": "auto"}, {"action": "heat_cool"}, {"action": "fan_only"}, {"action": "cool"},
        {"action": "lowUp"}, {"action": []}, {"temperature": 70}, {"op": "range"}, {"key": FIRST},
    ):
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**{**request, **overrides})
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**{**request, "key": item_key("home", SECOND)})
    ctx.states[FIRST] = "off"
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**request)
    ctx.states[FIRST] = "unavailable"
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    ctx.states[FIRST] = "heat_cool"
    ctx.attributes[FIRST]["target_temp_low"] = 66
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**request)
    ctx.attributes[FIRST]["target_temp_low"] = 67
    ctx.attributes[FIRST]["hvac_modes"] = ["heat_cool", "off"]
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**request)
    ctx.entities -= {FIRST}
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**request)
    ctx.connected = False
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    assert not ctx.calls


def pair(ctx: Context) -> tuple[float, float]:
    data = ctx.calls[-1][-1]
    return data["target_temp_low"], data["target_temp_high"]


@pytest.mark.parametrize("answer", ["sent", "unconfirmed"])
def test_a_change_to_one_end_keeps_the_other_end_that_is_not_reported_yet(answer: str) -> None:
    ctx = Context()
    ctx.fail = answer == "unconfirmed"

    def press(action: str) -> None:
        if ctx.fail:
            with pytest.raises(ValueError, match="^unconfirmed$"):
                ctx.send(**ctx.step(action))
        else:
            assert ctx.send(**ctx.step(action)) == {"status": "sent"}

    press("lowUp")
    assert pair(ctx) == (67.5, 73)
    # The reading, its choices and its revision stay what the thermostat reports.
    assert (ctx.reading()["range"]["low"], ctx.reading()["range"]["choices"]["lowUp"]) == (67, 67.5)
    press("highDown")
    assert pair(ctx) == (67.5, 72.5)
    # The same key again asks for the same, and another key of that end replaces it.
    press("highDown")
    assert pair(ctx) == (67.5, 72.5)
    press("lowDown")
    assert pair(ctx) == (66.5, 72.5)
    # The other thermostat has its own.
    ctx.fail = False
    ctx.send(**ctx.step("highUp", item_key("home", SECOND)))
    assert pair(ctx) == (67, 73.5)


def test_a_sent_end_is_forgotten_once_the_thermostat_reports_or_has_had_time_to() -> None:
    ctx = Context()
    ctx.send(**ctx.step("lowUp"))
    # It reported the change, and somebody set it back since.
    ctx.attributes[FIRST]["target_temp_low"] = 67.5
    ctx.reading()
    ctx.attributes[FIRST]["target_temp_low"] = 67
    ctx.send(**ctx.step("highDown"))
    assert pair(ctx) == (67, 72.5)
    # It never reported it: two polls later the change was not taken.
    ctx.now += 299
    ctx.send(**ctx.step("lowUp"))
    assert pair(ctx) == (67.5, 72.5)
    ctx.now += 300
    ctx.send(**ctx.step("lowDown"))
    assert pair(ctx) == (66.5, 73)


@pytest.mark.parametrize(("error", "answer"), [
    (ValueError("unavailable"), "unavailable"),  # It never left.
    (Refused("unconfirmed"), "rejected"),  # Home Assistant would not take it.
])
def test_an_end_that_was_not_taken_is_not_carried_along(error: ValueError, answer: str) -> None:
    ctx = Context()
    ctx.attributes[FIRST]["hvac_modes"] = ["off", "auto"]
    ctx.send(**ctx.step("highUp"))

    async def fail(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise error

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ctx, "call", fail)
        for request in (ctx.step("lowUp"), mode_request(ctx, "off")):
            with pytest.raises(ValueError, match=f"^{answer}$"):
                ctx.send(**request)
    ctx.send(**ctx.step("highDown"))
    assert pair(ctx) == (67, 72.5)
    ctx.send(**ctx.step("lowDown"))
    assert pair(ctx) == (66.5, 72.5), "the end that was sent before still is"


def test_no_key_brings_the_ends_closer_than_the_reading_or_the_pair_that_was_sent_allows() -> None:
    ctx = Context()
    ctx.attributes[FIRST].update(target_temp_low=70, target_temp_high=72.5)
    ctx.send(**ctx.step("lowUp"))
    assert pair(ctx) == (70.5, 72.5)
    # By the reading 72 would do. With the end that was sent it is too close, so that key has nothing to offer.
    assert set(ctx.reading()["range"]["choices"]) == {"lowDown", "lowUp", "highUp"}

    # The other way round, the display checks each offer against the reading alone.
    climate._sent.clear()
    ctx.send(**ctx.step("highUp"))
    assert pair(ctx) == (70, 73)
    assert set(ctx.reading()["range"]["choices"]) == {"lowDown", "lowUp", "highDown", "highUp"}
    ctx.attributes[FIRST]["target_temp_high"] = 72
    climate._sent.clear()
    ctx.send(**ctx.step("highUp"))
    assert "lowUp" not in ctx.reading()["range"]["choices"]
