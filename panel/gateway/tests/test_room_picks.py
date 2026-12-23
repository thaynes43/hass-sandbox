"""``PANEL_ROOM_DETAILS``: effects, a fan's modes, sources, shuffle and repeat. Synthetic HA only."""

from __future__ import annotations

from typing import Any
from zlib import crc32

import pytest

from panel_gateway.policy import PolicyError
from panel_gateway.room_picks import PickCall
from panel_gateway.room_power import item_key
from panel_gateway.upstream import upstream_value
from tests.harness import async_test, of_type
from tests.test_device_controls import PLAYER, intent
from tests.test_lan_controls import LanHarness, statuses
from tests.test_room_details import LIGHT, SPEAKER, compiled
from tests.test_room_device_policy import FAN, LAMP, ROOM, grant, results

EFFECTS = ["blink", "candle", "channel_change", "none"]
INPUTS = ["TV", "Line-in", "Fixture Queue"]
GLOW = LIGHT | {"supported_features": 44, "effect_list": EFFECTS, "effect": None}
BLADES = {
    "percentage": 33, "percentage_step": 16.66666667, "supported_features": 61,
    "preset_modes": ["normal", "breeze"], "preset_mode": "normal", "direction": "reverse",
}
SPEAKS = SPEAKER | {
    "supported_features": 8322623, "source_list": INPUTS, "source": "TV", "shuffle": False, "repeat": "off",
}
FANS: dict[str, Any] = {"level_grants": [grant(LAMP), grant(FAN)]}


def pick(names: list[str], name: str) -> dict[str, int]:
    return {"at": names.index(name), "mark": crc32(name.encode()) % 101}


def reading(entity: str, state: str, attributes: dict[str, Any]) -> Any:
    cached = {key: value for key, raw in attributes.items() if (value := upstream_value(key, raw)) is not None}
    return compiled(**FANS).policy.features[item_key(ROOM, entity)].value({entity: state}, {entity: cached})


def row(value: Any, op: str) -> dict[str, Any] | None:
    return next((line for line in value.get("details", {}).get("keys", []) if line.get("op") == op), None)


def words(value: Any, op: str) -> list[str]:
    return [key[1] for key in (row(value, op) or {"all": []})["all"]]


def harness() -> LanHarness:
    h = LanHarness(compiled(**FANS))
    h.ha.states.update({LAMP: "on", FAN: "off", PLAYER: "playing"})
    h.ha.attributes = {**h.ha.attributes, LAMP: GLOW, FAN: BLADES, PLAYER: SPEAKS}
    return h


def test_each_device_offers_its_own_names_in_plain_words() -> None:
    lamp, fan, speaker = reading(LAMP, "off", GLOW), reading(FAN, "off", BLADES), reading(PLAYER, "idle", SPEAKS)
    assert words(lamp, "key_effect") == ["None", "Blink", "Candle", "Channel change"]
    assert words(fan, "key_mode") == ["Normal", "Breeze"] and words(fan, "key_direction") == ["Forward", "Reverse"]
    assert words(speaker, "key_source") == INPUTS
    assert [(line["name"], line["now"]) for value in (lamp, fan, speaker) for line in value["details"]["keys"] if "op" in line] == [
        ("Effect", None), ("Mode", "normal"), ("Direction", "reverse"), ("Source", "TV"),
    ]
    # The names stay out of the item's own attributes.
    assert not {"effect_list", "preset_modes", "source_list", "source"} & {*lamp["attributes"], *fan["attributes"], *speaker["attributes"]}


@pytest.mark.parametrize("plain", ["none", "None", "off", "Off"])
def test_the_way_back_to_normal_light_comes_first_and_keeps_its_place_in_the_lamps_list(plain: str) -> None:
    names = ["blink", "candle", plain, "sunset"]
    keys = (row(reading(LAMP, "on", GLOW | {"effect_list": names}), "key_effect") or {})["all"]
    assert [found[0] for found in keys] == [plain, "blink", "candle", "sunset"]
    assert all(found[2]["with"] == pick(names, found[0]) for found in keys)


def test_a_long_list_folds_behind_its_name_and_a_short_one_does_not() -> None:
    long = reading(PLAYER, "on", SPEAKS | {"source_list": [f"App {n}" for n in range(40)]})
    assert row(long, "key_source") is not None and row(long, "key_source")["fold"] is True  # type: ignore[index]
    assert "fold" not in (row(reading(PLAYER, "on", SPEAKS), "key_source") or {})


@pytest.mark.parametrize(("entity", "op", "attributes"), [
    (LAMP, "key_effect", GLOW | {"supported_features": 40}), (LAMP, "key_effect", GLOW | {"effect_list": None}),
    (LAMP, "key_effect", GLOW | {"effect_list": []}), (LAMP, "key_effect", GLOW | {"effect_list": "candle"}),
    (FAN, "key_mode", BLADES | {"supported_features": 61 & ~8}), (FAN, "key_direction", BLADES | {"supported_features": 61 & ~4}),
    (FAN, "key_direction", BLADES | {"direction": None}), (PLAYER, "key_source", SPEAKS | {"supported_features": 8322623 & ~2048}),
])
def test_a_device_that_does_not_report_it_has_no_such_row(entity: str, op: str, attributes: dict[str, Any]) -> None:
    assert row(reading(entity, "on", attributes), op) is None


def test_a_source_waits_until_the_player_runs() -> None:
    def able(state: str) -> int:
        return sum(len(key) == 3 and "off" not in key[2] for key in (row(reading(PLAYER, state, SPEAKS), "key_source") or {"all": []})["all"])

    assert [able(state) for state in ("on", "playing", "paused", "idle", "buffering", "off", "standby")] == [3, 3, 3, 3, 3, 0, 0]


def test_shuffle_turns_over_and_repeat_goes_on_to_the_next() -> None:
    def order(**changes: Any) -> list[tuple[str, Any, Any]]:
        (_, second, *_) = reading(PLAYER, "playing", SPEAKS | changes)["details"]["keys"]
        return [(key[1], key[2].get("with"), key[2].get("on")) for key in second["all"]]

    assert order() == [("Shuffle", {"on": True}, False), ("Repeat", {"at": 1}, False)]
    assert order(shuffle=True, repeat="all") == [("Shuffle", {"on": False}, True), ("Repeat", {"at": 2}, True)]
    assert order(repeat="one") == [("Shuffle", {"on": True}, False), ("Repeat one", {"at": 0}, True)]
    for changes in ({"supported_features": 8322623 & ~(32768 | 262144)}, {"shuffle": None, "repeat": "often"}):
        assert [line.get("op") for line in reading(PLAYER, "playing", SPEAKS | changes)["details"]["keys"]] == [None, "key_source"]


def test_only_plain_names_are_kept_each_once_and_not_without_end() -> None:
    assert upstream_value("source_list", ["TV", "TV", "", "a\nb", "x" * 61, 7, None, "Größe"]) == "TV\nGröße"
    assert str(upstream_value("effect_list", [str(n) for n in range(200)])).split("\n") == [str(n) for n in range(64)]
    for raw in (None, "TV", {"TV": 1}, [], [""]):
        assert upstream_value("preset_modes", raw) is None


def test_a_call_has_no_name_without_the_devices_own_list() -> None:
    call = PickCall("media_player", "select_source", PLAYER, name="source", at=1)
    assert call.well_formed and call.data_for({"source_list": "TV\nLine-in"}) == {"source": "Line-in"}
    for reported in ({}, {"source_list": "TV"}, {"source_list": None}):
        with pytest.raises(PolicyError):
            call.data_for(reported)
    with pytest.raises(PolicyError):
        call.service_data()
    for wrong in (
        PickCall("media_player", "select_source", PLAYER, name="media_id", at=1), PickCall("media_player", "select_source", PLAYER, name="source", at=64),
        PickCall("media_player", "play_media", PLAYER, name="source", at=1), PickCall("light", "turn_on", PLAYER, name="effect", at=1),
        PickCall("media_player", "select_source", PLAYER, name="source", at=-1),
    ):
        assert not wrong.well_formed


@pytest.mark.parametrize(("entity", "op", "args", "service", "data", "proof"), [
    (FAN, "key_mode", pick(["normal", "breeze"], "breeze"), "set_preset_mode", {"preset_mode": "breeze"}, {"preset_mode": "breeze"}),
    (FAN, "key_direction", {"at": 0}, "set_direction", {"direction": "forward"}, {"direction": "forward"}),
    (PLAYER, "key_source", pick(INPUTS, "Line-in"), "select_source", {"source": "Line-in"}, {"source": "Line-in"}),
    (PLAYER, "key_shuffle", {"on": True}, "shuffle_set", {"shuffle": True}, {"shuffle": True}),
    (PLAYER, "key_repeat", {"at": 1}, "repeat_set", {"repeat": "all"}, {"repeat": "all"}),
])
@async_test
async def test_a_choice_sends_the_devices_own_name_and_waits_until_it_is_so(
    entity: str, op: str, args: dict[str, Any], service: str, data: dict[str, Any], proof: dict[str, Any],
) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        h.ha.ack_context = "ctx-pick"
        await wall.send(intent(epoch, entity, op, args))
        assert statuses(wall) == ["accepted"]
        (call,) = h.ha.service_calls
        assert (call["service"], call["target"], call["service_data"]) == (service, {"entity_id": entity}, data)
        h.ha.push_raw_event({"c": {entity: {"+": {"a": {"volume_level": 0.4, "percentage": 50}, "c": "ctx-pick"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == []
        h.ha.push_raw_event({"c": {entity: {"+": {"a": proof, "c": "ctx-pick"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["confirmed"]


@pytest.mark.parametrize("name", ["candle", "none"])
@async_test
async def test_an_effect_is_done_when_home_assistant_took_it(name: str) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, LAMP, "key_effect", pick(EFFECTS, name)))
        assert statuses(wall) == ["accepted", "confirmed"]
        assert [(call["service"], call["service_data"]) for call in h.ha.service_calls] == [("turn_on", {"effect": name})]


@pytest.mark.parametrize("args", [
    {"at": 1, "mark": (crc32(b"Line-in") + 1) % 101}, {"at": 3, "mark": 0}, {"at": 100, "mark": 0}, {"at": 1}, {},
    pick(INPUTS, "TV"),  # where it is already
])
@async_test
async def test_a_place_without_its_name_sends_nothing(args: dict[str, int]) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, PLAYER, "key_source", args))
        assert statuses(wall) == ["rejected"] and not h.ha.service_calls


@async_test
async def test_a_list_that_changes_before_the_press_arrives_is_refused() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"a": {"source_list": ["TV", "Fixture Queue", "Line-in"]}}}}})
        await h.clock.advance(0)
        await wall.send(intent(epoch, PLAYER, "key_source", pick(INPUTS, "Line-in")))
        assert statuses(wall) == ["rejected"] and not h.ha.service_calls


@pytest.mark.parametrize(("listed", "source", "answers"), [
    (INPUTS, "Line-in", [("move", "confirmed")]),
    # A list that changed meanwhile has another name in that place, or none.
    (["Line-in", "TV", "Fixture Queue"], "Line-in", []), (["Line-in"], "Line-in", []),
    (["Line-in", "TV", "Fixture Queue"], "TV", []),
])
@async_test
async def test_a_tv_that_takes_longer_than_five_seconds_arrives_at_its_source(
    listed: list[str], source: str, answers: list[tuple[str, str]],
) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        h.ha.ack_context = "ctx-call"
        await wall.send(intent(epoch, PLAYER, "key_source", pick(INPUTS, "Line-in"), request="move"))
        assert results(await h.tick(wall, 6)) == [("move", "accepted")]
        for change in ({"source": "Fixture Queue"}, {"volume_level": 0.4}, {"source_list": listed}):
            h.ha.push_raw_event({"c": {PLAYER: {"+": {"a": change, "c": "ctx-later"}}}})
            assert results(await h.tick(wall, 1)) == []
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"a": {"source": source}, "c": "ctx-later"}}}})
        await h.clock.advance(0)
        assert results(wall.drain()) == answers
        assert results(await h.tick(wall, 15)) == ([] if answers else [("move", "error")])
