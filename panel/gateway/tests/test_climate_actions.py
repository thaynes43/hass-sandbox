"""Offline contract vectors for the thermostats of Home and of a room. No HA or device IO."""

import asyncio
from typing import Any

import pytest

from panel_gateway import climate_actions as climate
from panel_gateway.card_context import Refused
from panel_gateway.climate_facts import READS, climate_choices, climate_details
from panel_gateway.connected import VIEW_IDS
from panel_gateway.room_power import item_key
from panel_gateway.upstream import upstream_value

FIRST, SECOND = sorted(climate.TARGETS)
KEY = item_key("home", FIRST)
ATTRS = {
    "target_temp_low": 67, "target_temp_high": 73, "min_temp": 44.6, "max_temp": 95,
    "supported_features": 411, "target_temp_step": 0.5, "hvac_modes": ["heat_cool", "dry", "heat", "off", "cool"],
    "preset_modes": ["away", "sleep", "home", "away_indefinitely"], "preset_mode": "home",
    "fan_modes": ["auto", "on"], "fan_mode": "auto",
}


@pytest.fixture(autouse=True)
def nothing_sent() -> None:
    climate._sent.clear()


class Context:
    def __init__(self) -> None:
        self.entities = climate.TARGETS
        self.states = {FIRST: "heat_cool", SECOND: "heat"}
        self.attributes: dict[str, dict[str, Any]] = {
            FIRST: dict(ATTRS), SECOND: {**ATTRS, "target_temp_low": None, "target_temp_high": None, "temperature": 67.5},
        }
        self.connected = True
        self.now = 1000.0
        self.calls: list[tuple[str, str, str | None, dict[str, Any]]] = []
        self.error: ValueError | None = None

    def valid(self) -> bool:
        return self.connected

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        assert self.valid() and not response
        self.calls.append((domain, service, target, data))
        if self.error:
            raise self.error
        return {"context": {"id": "test-only"}, "response": {"private": True}}

    def send(self, view: str = "home", **body: Any) -> dict[str, Any]:
        return asyncio.run(climate.handle(self, body, view))

    def pair(self, **ends: Any) -> dict[str, Any]:
        """Ask for one end or both, and say what was sent."""
        self.send(op="target", key=KEY, mode="heat_cool", **ends)
        return self.calls[-1][-1]

    def refuses(self, answer: str, view: str = "home", **body: Any) -> None:
        before = len(self.calls)
        with pytest.raises(ValueError, match=f"^{answer}$"):
            self.send(view, **body)
        assert len(self.calls) == before


def both(low: float, high: float) -> dict[str, float]:
    return {"target_temp_low": low, "target_temp_high": high}


def test_only_the_two_thermostats_and_four_services() -> None:
    assert climate.TARGETS == {"climate.first_floor_ecobee", "climate.second_floor_ecobee"}
    assert climate.SERVICES == {("climate", name) for name in ("set_temperature", "set_hvac_mode", "set_preset_mode", "set_fan_mode")}


@pytest.mark.parametrize("value", [45, 58.5, 67.5, 80.5, 95])
@pytest.mark.parametrize("view", ["home", "rooms/primary"])
def test_one_call_crosses_any_number_of_degrees_inside_the_thermostats_own_limits(value: float, view: str) -> None:
    ctx = Context()
    body = {"op": "target", "key": item_key(view, SECOND), "mode": "heat", "temperature": value}
    assert ctx.send(view, **body) == {"status": "sent"}
    assert ctx.calls == [("climate", "set_temperature", SECOND, {"temperature": value})]


@pytest.mark.parametrize("value", [44.5, 44.6, 95.5, 67.25, -70, 10**400, float("nan"), float("inf"), True, "70", None, [70]])
def test_a_target_off_the_scale_or_the_grid_is_refused(value: object) -> None:
    ctx = Context()
    ctx.refuses("rejected", op="target", key=item_key("home", SECOND), mode="heat", temperature=value)
    ctx.refuses("rejected", op="target", key=KEY, mode="heat_cool", low=value)
    ctx.refuses("rejected", op="target", key=KEY, mode="heat_cool", low=60, high=value)


def test_whole_degrees_where_the_thermostat_has_no_finer_step() -> None:
    ctx = Context()
    del ctx.attributes[SECOND]["target_temp_step"]
    ctx.refuses("rejected", op="target", key=item_key("home", SECOND), mode="heat", temperature=70.5)
    ctx.send(op="target", key=item_key("home", SECOND), mode="heat", temperature=71)


def test_ends_move_alone_or_together_and_never_closer_than_two_degrees() -> None:
    ctx = Context()
    assert ctx.pair(low=60) == both(60, 73)
    climate._sent.clear()
    assert ctx.pair(high=90.5) == both(67, 90.5)
    assert ctx.pair(low=70, high=72) == both(70, 72)
    climate._sent.clear()
    for ends in ({"low": 71.5}, {"high": 68.5}, {"low": 74}, {"low": 70, "high": 71.5}, {"low": 72, "high": 70}):
        ctx.refuses("rejected", op="target", key=KEY, mode="heat_cool", **ends)


def test_a_target_is_for_the_mode_that_was_on_view() -> None:
    ctx = Context()
    zone = item_key("home", SECOND)
    ctx.states[SECOND] = "cool"
    ctx.refuses("conflict", op="target", key=zone, mode="heat", temperature=70)
    for mode in ("off", "unknown", "fan_only", "heat_cool"):
        ctx.states[SECOND] = mode
        ctx.refuses("rejected", op="target", key=zone, mode=mode, temperature=70)
    del ctx.states[SECOND]
    ctx.refuses("unavailable", op="target", key=zone, mode="heat", temperature=70)
    ctx.states[FIRST] = "heat"
    ctx.refuses("rejected", op="target", key=KEY, mode="heat", low=66)


@pytest.mark.parametrize("changes", [
    {"supported_features": 0}, {"supported_features": -1}, {"supported_features": True}, {"supported_features": 411.0},
    {"target_temp_step": 0.1}, {"target_temp_step": True}, {"min_temp": None}, {"max_temp": 10**400},
    {"min_temp": 95}, {"max_temp": float("nan")},
])
def test_without_plain_limits_no_target_can_be_set(changes: dict[str, object]) -> None:
    ctx = Context()
    for entity in (FIRST, SECOND):
        ctx.attributes[entity].update(changes)
        assert "target" not in climate_details(ctx.attributes[entity])
    ctx.refuses("unavailable", op="target", key=KEY, mode="heat_cool", low=66)
    ctx.refuses("unavailable", op="target", key=item_key("home", SECOND), mode="heat", temperature=70)


@pytest.mark.parametrize("changes", [
    {"target_temp_low": "67"}, {"target_temp_low": None}, {"target_temp_high": float("inf")}, {"supported_features": 1},
])
def test_no_pair_without_two_reported_ends(changes: dict[str, object]) -> None:
    ctx = Context()
    ctx.attributes[FIRST].update(changes)
    ctx.refuses("unavailable", op="target", key=KEY, mode="heat_cool", low=66)


@pytest.mark.parametrize(("op", "service", "field", "choices"), [
    ("mode", "set_hvac_mode", "hvac_mode", ["off", "heat", "cool", "heat_cool"]),
    ("preset", "set_preset_mode", "preset_mode", ["away", "sleep", "home", "away_indefinitely"]),
    ("fan", "set_fan_mode", "fan_mode", ["auto", "on"]),
])
def test_only_what_the_thermostat_offers_and_never_with_a_temperature(op: str, service: str, field: str, choices: list[str]) -> None:
    ctx = Context()
    for entity in (FIRST, SECOND):
        for value in choices:
            assert ctx.send(op=op, key=item_key("home", entity), value=value) == {"status": "sent"}
            assert ctx.calls[-1] == ("climate", service, entity, {field: value})
    bad: object
    for bad in ("dry", "vacation", "low", "", None, ["heat"], True):
        ctx.refuses("rejected", op=op, key=KEY, value=bad)
    source = field + "s"
    offered: object
    for offered in (None, [], "off,heat", ["off"], ["off", "off"], ["off", 1], ["off", "bad value"]):
        ctx.attributes[FIRST][source] = offered
        ctx.refuses("unavailable", op=op, key=KEY, value=choices[0])
    ctx.attributes[FIRST] = {**ATTRS, "supported_features": 3}
    if op != "mode":
        ctx.refuses("unavailable", op=op, key=KEY, value=choices[0])
    del ctx.states[FIRST]
    ctx.attributes[FIRST] = dict(ATTRS)
    ctx.refuses("unavailable", op=op, key=KEY, value=choices[0])


def test_closed_payloads_and_no_retries() -> None:
    ctx = Context()
    target: dict[str, Any] = {"op": "target", "key": KEY, "mode": "heat_cool", "low": 66}
    choice: dict[str, Any] = {"op": "fan", "key": KEY, "value": "on"}
    odd: list[Any] = [None, 1, [], {}, "x"]
    malformed: list[dict[str, Any]] = [
        {}, {"op": "read"}, {"op": ["read"]}, {"op": "target"}, {"op": "range", "key": KEY, "value": "lowUp"},
        *({k: v for k, v in body.items() if k != field} for body in (target, choice) for field in body),
        *({**body, field: value} for body in (target, choice) for field in ("op", "key") for value in odd),
        {**target, "mode": None}, {**target, "mode": ["heat_cool"]},
        {**target, "temperature": 70}, {**target, "entity_id": SECOND}, {**target, "service": "turn_off"},
        {**choice, "mode": "heat_cool"}, {**choice, "temperature": 70}, {**choice, "op": "target"},
        {**choice, "key": FIRST}, {**choice, "key": KEY + "\n"},
        # A key of one view is none in another.
        {**choice, "key": item_key("rooms/primary", FIRST)},
    ]
    for bad in malformed:
        ctx.refuses("rejected", **bad)
    ctx.refuses("rejected", "rooms/primary", **choice)
    assert "rooms/primary" in VIEW_IDS
    ctx.error = ValueError("unconfirmed")
    for body in (target, choice):
        with pytest.raises(ValueError, match="^unconfirmed$"):
            ctx.send(**body)
    assert len(ctx.calls) == 2


def test_nothing_goes_out_without_the_grant_or_the_link() -> None:
    ctx = Context()
    body: dict[str, Any] = {"op": "target", "key": KEY, "mode": "heat_cool", "low": 66}
    ctx.entities -= {FIRST}
    ctx.refuses("rejected", **body)
    ctx.entities = climate.TARGETS
    ctx.connected = False
    ctx.refuses("unavailable", **body)


@pytest.mark.parametrize("answer", ["sent", "unconfirmed"])
def test_a_change_to_one_end_keeps_the_other_end_that_is_not_reported_yet(answer: str) -> None:
    ctx = Context()
    ctx.error = ValueError("unconfirmed") if answer == "unconfirmed" else None

    def ask(**ends: float) -> dict[str, float]:
        try:
            return ctx.pair(**ends)
        except ValueError as exc:
            assert ctx.error is exc
            return ctx.calls[-1][-1]

    assert ask(low=69) == both(69, 73)
    assert ask(high=80) == both(69, 80)
    # The same end again replaces what was asked before.
    assert ask(low=62) == both(62, 80)
    # By the reading 64 would be too close to nothing. With the end that was sent it is judged against that one.
    assert ask(high=64) == both(62, 64)
    ctx.refuses("rejected", op="target", key=KEY, mode="heat_cool", low=63)


def test_a_sent_end_is_forgotten_once_the_thermostat_reports_or_has_had_time_to() -> None:
    ctx = Context()
    ctx.pair(low=69)
    # It reported the change, and somebody set it back since.
    ctx.attributes[FIRST]["target_temp_low"] = 69
    assert ctx.pair(high=74) == both(69, 74)
    ctx.attributes[FIRST]["target_temp_low"] = 67
    assert ctx.pair(high=75) == both(67, 75)
    # It never reported it: two polls later the change was not taken.
    ctx.now += 299
    assert ctx.pair(low=66) == both(66, 75)
    ctx.now += 300
    assert ctx.pair(low=65) == both(65, 73)


@pytest.mark.parametrize(("error", "answer"), [
    (ValueError("unavailable"), "unavailable"),  # It never left.
    (Refused("unconfirmed"), "rejected"),  # Home Assistant would not take it.
])
def test_an_end_that_was_not_taken_is_not_carried_along(error: ValueError, answer: str) -> None:
    ctx = Context()
    ctx.pair(high=75)
    ctx.error = error
    for body in ({"op": "target", "mode": "heat_cool", "low": 70}, {"op": "mode", "value": "off"}):
        with pytest.raises(ValueError, match=f"^{answer}$"):
            ctx.send(key=KEY, **body)
    ctx.error = None
    assert ctx.pair(high=76) == both(67, 76)
    assert ctx.pair(low=66) == both(66, 76), "the end that was sent before still is"


@pytest.mark.parametrize("reported", [
    {"target_temp_high": 75}, {"target_temp_high": 74}, {"target_temp_low": 68}, {"target_temp_high": None}, "heat", "unavailable",
])
def test_any_other_reading_settles_a_pair_even_if_the_old_one_comes_back(reported: dict[str, Any] | str) -> None:
    ctx = Context()
    ctx.pair(high=75)
    states, attributes = dict(ctx.states), dict(ctx.attributes)
    if isinstance(reported, str):
        states[FIRST] = reported
    else:
        attributes[FIRST] = {**attributes[FIRST], **reported}
    climate.on_report(states, attributes)
    climate.on_report(ctx.states, ctx.attributes)
    assert ctx.pair(low=66) == both(66, 73)


def test_a_reading_that_stays_or_is_not_followed_settles_nothing() -> None:
    ctx = Context()
    ctx.pair(high=75)
    climate.on_report(ctx.states, {**ctx.attributes, FIRST: {**ctx.attributes[FIRST], "fan_mode": "on"}})
    climate.on_report({SECOND: "cool"}, {})
    assert ctx.pair(low=66) == both(66, 75)


def test_presets_are_read_in_the_form_that_fans_and_thermostats_share() -> None:
    """One attribute name on two kinds of device can only be kept one way. The fan's side is in ``test_room_picks``."""
    def presets(raw: object) -> list[str]:
        return climate_choices({"supported_features": 16, "preset_modes": upstream_value("preset_modes", raw)}).get("preset", [])

    assert presets(["away", "home", "sleep"]) == ["home", "away", "sleep"]
    assert presets(["home", "away", "home"]) == ["home", "away"]
    assert presets(["home", "Not a word", "away"]) == [], "no guess at what one could choose"
    for raw in ("home", ["home"], [], None, 7, {"home": "away"}):
        assert presets(raw) == []


def test_the_details_say_what_the_original_says_and_nothing_malformed() -> None:
    assert climate_details({}) == {}
    assert climate_details({
        **ATTRS, "climate_mode": "Home", "equipment_running": "auxHeat1,fan", "fan_min_on_time": 5,
        "active_sensors": ["Study Sensor", "First Floor"], "available_sensors": ["Study Sensor (0f0f)"], "fan": "on",
    }) == {
        "keys": [
            {"op": "mode", "name": "Mode", "now": None, "all": [["off", "Off"], ["heat", "Heat"], ["cool", "Cool"], ["heat_cool", "Heat/Cool"]]},
            {"op": "preset", "name": "Preset", "now": "home",
             "all": [["home", "Home"], ["away", "Away"], ["sleep", "Sleep"], ["away_indefinitely", "Away indefinitely"]]},
            {"op": "fan", "name": "Fan", "now": "auto", "all": [["auto", "Auto"], ["on", "On"]]},
        ],
        "target": {"min": 45, "max": 95, "step": 0.5, "one": True, "two": True},
        "rows": [
            ["Preset", "Home"], ["Fan", "Auto"], ["Program", "Home"], ["Running now", "Heat, Fan"], ["Fan at least", "5 minutes an hour"],
            ["Sensors in use", "Study Sensor, First Floor"], ["Can be set to", "45° to 95°"],
        ],
    }
    # A held temperature is a preset that nobody can choose. It is said, not offered.
    held = climate_details({**ATTRS, "preset_mode": "temp"})
    assert held["keys"][1]["now"] == "temp" and "temp" not in dict(held["keys"][1]["all"])
    assert held["rows"][0] == ["Preset", "Holding a temperature"]
    assert climate_details({"equipment_running": ""}) == {"rows": [["Running now", "Nothing"]]}
    assert climate_details({"equipment_running": "compCool1,ventilator,humidifier2"}) == {"rows": [["Running now", "Cooling, Ventilator, Humidifier 2"]]}
    # The ends of the scale lie on its own grid.
    for low, high, step, ends in ((45.2, 92.9, 1, (46, 92)), (44.6, 95, 0.5, (45, 95)), (7.5, 35, 0.5, (7.5, 35))):
        scale = climate_details({"supported_features": 1, "min_temp": low, "max_temp": high, "target_temp_step": step})["target"]
        assert (scale["min"], scale["max"], scale["one"], scale["two"]) == (*ends, True, False)
    odds: list[dict[str, Any]] = [
        {"climate_mode": 7}, {"climate_mode": ""}, {"climate_mode": "x" * 81}, {"equipment_running": "fan, <b>"},
        {"climate_mode": " "}, {"climate_mode": "Ho\u202eme"}, {"active_sensors": ["Study", "  "]},
        {"equipment_running": None}, {"fan_min_on_time": -1}, {"fan_min_on_time": True}, {"active_sensors": "Study"},
        {"active_sensors": []}, {"active_sensors": ["Study", 3]}, {"active_sensors": ["a\nb"]}, {"active_sensors": ["a", "a"]},
        {"preset_mode": "Bad One"}, {"fan_mode": None}, {"hvac_modes": ["off", "off"]},
    ]
    for odd in odds:
        assert climate_details(odd) == {}, odd
    assert READS >= {"min_temp", "max_temp", "climate_mode", "equipment_running", "active_sensors"}
