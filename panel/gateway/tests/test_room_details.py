"""``PANEL_ROOM_DETAILS``: extra commands for controls a room already grants. Synthetic HA only."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.climate_facts import climate_details
from panel_gateway.connected import PROFILE_ID
from panel_gateway.device_controls import KNOWN_SHADES
from panel_gateway.lan_controls import (
    CONTROL_PROFILE_ID,
    LanControls,
    compile_lan_controls,
)
from panel_gateway.policy import ActionSpec, PolicyError
from panel_gateway.room_details import DetailCall
from panel_gateway.room_picks import PickCall
from panel_gateway.room_power import item_key
from panel_gateway.upstream import upstream_value
from tests.harness import async_test, of_type
from tests.test_answer_wire import check_keys
from tests.test_device_controls import (
    GARAGE,
    PLAYER,
    SHADE,
    THERMOSTAT,
    device_approval,
    device_binding,
    device_grant,
    intent,
)
from tests.test_entry_commands import entries
from tests.test_garage_stop import private as entry_approval
from tests.test_home_wire import _NUMBERS, _House, _whole
from tests.test_lan_controls import READER, SECOND, LanHarness, identities, statuses
from tests.test_room_device_policy import FAN, LAMP, ROOM, grant, results
from tests.test_school_wire import _ODD

NEW = {
    LAMP: ("warmth", "color", "key_effect"), SHADE: ("position", "tilt", "key_tilt_open", "key_tilt_close"),
    PLAYER: ("key_next", "key_previous", "key_mute", "key_off", "key_louder", "key_quieter", "key_toggle", "key_shuffle", "key_repeat", "key_source"),
}
LIGHT = {
    "supported_color_modes": ["color_temp", "xy"], "color_mode": "color_temp", "brightness": 128,
    "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6535, "color_temp_kelvin": 2703, "hs_color": [28.4, 65.2],
}
COVER = {"device_class": "shade", "supported_features": 255, "current_position": 40, "current_tilt_position": 0}
SPEAKER = {"supported_features": 16 | 32 | 8 | 4, "is_volume_muted": False, "volume_level": 0.3, "media_title": "Fixture"}


def private(**grants: Any) -> dict[str, Any]:
    return device_approval() | {"level_grants": [grant(LAMP)]} | grants


def compiled(*, on: bool = True, **grants: Any) -> LanControls:
    return compile_lan_controls(device_binding(), identities(), private(**grants), room_details=on)


def ids(controls: LanControls) -> set[str]:
    return set(controls.policy.actions)


def action(entity: str, name: str) -> ActionSpec:
    return compiled().policy.actions[f"{item_key(ROOM, entity)}.{name}"]


def reading(entity: str, state: str, attributes: dict[str, Any]) -> Any:
    cached = {key: value for key, raw in attributes.items() if (value := upstream_value(key, raw)) is not None}
    return compiled().policy.features[item_key(ROOM, entity)].value({entity: state}, {entity: cached})


def test_the_switch_off_is_exactly_todays_policy() -> None:
    plain = compile_lan_controls(device_binding(), identities(), private())
    off = compiled(on=False)
    assert ids(off) == ids(plain)
    assert off.policy.allowed_calls == plain.policy.allowed_calls
    assert off.policy.entity_attributes == plain.policy.entity_attributes
    assert off.policy.confirm_attributes == plain.policy.confirm_attributes
    assert {k: v.actions for k, v in off.policy.profiles.items()} == {k: v.actions for k, v in plain.policy.profiles.items()}
    for key, feature in off.policy.features.items():
        # A thermostat always says what it offers. That is a reading, and needs no switch.
        assert getattr(feature, "details", None) is (climate_details if getattr(feature, "kind", None) == "climate" else None)
        for entity, attributes in ((LAMP, LIGHT), (SHADE, COVER), (PLAYER, SPEAKER)):
            value = feature.value({entity: "on"}, {entity: attributes})
            assert value == plain.policy.features[key].value({entity: "on"}, {entity: attributes})
            assert value is not None and value.get("details", {}).keys() <= {"tile", "glance", "sheet"}  # a thermostat's words


def test_the_switch_adds_only_these_commands_to_the_granted_room_items() -> None:
    off, on = compiled(on=False), compiled()
    added = ids(on) - ids(off)
    assert added == {f"{item_key(ROOM, entity)}.{name}" for entity, names in NEW.items() for name in names}
    assert ids(off) <= ids(on)
    assert on.policy.profiles[CONTROL_PROFILE_ID].actions == ids(on)
    assert not on.policy.profiles[PROFILE_ID].actions
    assert on.lan_displays == off.lan_displays
    for name in added:
        spec = on.policy.actions[name]
        assert spec.require_context and spec.reserve_target and spec.confirm_observation is not None
        assert len({call.entity_id for call in spec.allowed_calls}) == 1
        assert not spec.confirm({}, {"state": "on"})
    for entity in (GARAGE, THERMOSTAT):
        assert not any(name.startswith(item_key(ROOM, entity)) for name in added)


@pytest.mark.parametrize(("entity", "grants"), [
    (LAMP, {"level_grants": [], "power_grants": [grant(LAMP)]}),
    (SHADE, {"device_grants": [device_grant(PLAYER, ["volume"])]}),
    *((SHADE, {"device_grants": [device_grant(SHADE, names)]}) for names in (
        ["shade_stop"], ["shade_open"], ["shade_close"], ["shade_open", "shade_stop"], ["shade_close", "shade_stop"],
    )),
    (PLAYER, {"device_grants": [device_grant(PLAYER, ["play", "pause"]), device_grant(PLAYER, ["volume"], "home")]}),
])
def test_without_the_matching_grant_the_switch_adds_nothing(entity: str, grants: dict[str, Any]) -> None:
    key = item_key(ROOM, entity)
    on = compiled(**grants)
    assert not {name for name in ids(on) if name.startswith(key)} & {f"{key}.{name}" for name in NEW[entity]}
    assert not any(name.startswith(item_key("home", PLAYER)) and name.endswith(NEW[PLAYER]) for name in ids(on))


def test_every_call_is_bounded_and_no_garage_call_is_well_formed() -> None:
    policy = compiled().policy
    data: dict[str, set[Any]] = {}
    for name in ("warmth", "color", *NEW[SHADE], *NEW[PLAYER]):
        for spec in (a for a in policy.actions.values() if a.action_id.endswith("." + name)):
            for call in spec.allowed_calls:
                assert call.well_formed
                if isinstance(call, PickCall):  # a place in the device's own list, see test_room_picks
                    continue
                assert isinstance(call, DetailCall)
                data.setdefault(f"{call.domain}.{call.service}", set()).add(str(call.service_data()))
    assert set(data) == {
        "light.turn_on", "cover.set_cover_position", "cover.set_cover_tilt_position", "cover.open_cover_tilt", "cover.close_cover_tilt",
        "media_player.media_next_track", "media_player.media_previous_track", "media_player.volume_mute",
        "media_player.turn_off", "media_player.volume_up", "media_player.volume_down",
        "media_player.media_play_pause", "media_player.shuffle_set", "media_player.repeat_set",
    }
    assert data["media_player.repeat_set"] == {f"{{'repeat': '{mode}'}}" for mode in ("off", "all", "one")}
    assert len(data["light.turn_on"]) == 101 + 72 * 11
    assert len(data["cover.set_cover_position"]) == 101
    assert data["media_player.volume_mute"] == {"{'is_volume_muted': True}", "{'is_volume_muted': False}"}
    for service in ("media_next_track", "media_previous_track", "media_play_pause", "turn_off", "volume_up", "volume_down"):
        assert data["media_player." + service] == {"None"}
    for bad in (
        DetailCall("cover", "set_cover_position", GARAGE, name="position", amount=50),
        DetailCall("cover", "set_cover_position", SHADE, name="position", amount=101),
        DetailCall("cover", "set_cover_position", SHADE, name="position", amount=True),
        DetailCall("cover", "set_cover_position", SHADE, name="tilt_position", amount=5),
        DetailCall("cover", "open_cover", SHADE),
        DetailCall("light", "turn_on", LAMP),
        DetailCall("light", "turn_on", LAMP, name="color_temp_kelvin", amount=2710),
        DetailCall("light", "turn_on", LAMP, name="hs_color", amount=(360, 100)),
        DetailCall("light", "turn_on", LAMP, name="effect", amount=1),
        DetailCall("light", "turn_on", SHADE, name="hs_color", amount=(0, 100)),
        DetailCall("media_player", "volume_mute", PLAYER, name="is_volume_muted", amount=1),
        DetailCall("media_player", "media_next_track", PLAYER, volume_level=0.5),
        DetailCall("media_player", "turn_on", PLAYER),
        DetailCall("media_player", "turn_off", LAMP),
    ):
        assert not bad.well_formed
    assert not any(entity.startswith("cover.ratgdo") for _, entity in KNOWN_SHADES)


@pytest.mark.parametrize(("entity", "name", "bad"), [
    (LAMP, "warmth", [{}, {"step": 101}, {"step": -1}, {"step": 1.0}, {"step": "1"}, {"step": True}, {"step": 1, "x": 1}, {"kelvin": 2000}]),
    (LAMP, "color", [{"hue": 1}, {"hue": 72, "saturation": 100}, {"hue": 1, "saturation": 55}, {"hue": 1, "saturation": 110},
                     {"hue": [1], "saturation": 100}, {"hue": 1.5, "saturation": 100}, {"hue": None, "saturation": 100}]),
    (SHADE, "position", [{"percent": 101}, {"percent": -1}, {"percent": 0.5}, {"percent": "50"}, {"percent": False}, []]),
    (SHADE, "tilt", [{"percent": 101}, {"percent": None}, {}]),
    (PLAYER, "key_mute", [{"on": 1}, {"on": "true"}, {}]),
    (PLAYER, "key_next", [{"on": True}, None]),
])
def test_malformed_and_out_of_range_values_never_become_a_call(entity: str, name: str, bad: list[Any]) -> None:
    spec = action(entity, name)
    for args in bad:
        with pytest.raises(PolicyError):
            spec.service_call(spec.validate_args(args))


def test_details_say_only_what_the_device_reports() -> None:
    assert reading(LAMP, "on", LIGHT)["details"] == {"warmth": {"min": 2000, "max": 6535, "value": 2703}, "color": {}}
    colored = LIGHT | {"color_mode": "xy", "hs_color": [219.6, 50.2], "color_temp_kelvin": None}
    assert reading(LAMP, "on", colored)["details"] == {
        "warmth": {"min": 2000, "max": 6535}, "color": {"hue": 220, "saturation": 50},
    }
    assert "details" not in reading(LAMP, "on", {"supported_color_modes": ["brightness"], "brightness": 128})
    # A light that is only switched says so. One that dims, or says nothing of it, does not.
    assert reading(LAMP, "off", {"supported_color_modes": ["onoff"], "color_mode": None})["details"] == {"plain": True}
    assert "plain" not in reading(LAMP, "on", LIGHT)["details"]
    assert "details" not in reading(LAMP, "on", {})
    assert "details" not in reading(LAMP, "unavailable", LIGHT)
    for broken in ("color_temp", [1], ["x" * 40], None):
        assert "details" not in reading(LAMP, "on", LIGHT | {"supported_color_modes": broken})
    assert reading(LAMP, "on", LIGHT | {"hs_color": [400, 5], "color_mode": "xy"})["details"]["color"] == {}
    shade = reading(SHADE, "open", COVER)["details"]
    assert [line.get("op") for line in shade.pop("keys")] == [None, "position"] and shade == {"position": 40, "tilt": 0}
    assert "details" not in reading(SHADE, "open", COVER | {"supported_features": 11})
    speaker = reading(PLAYER, "playing", SPEAKER)["details"]
    assert len(speaker.pop("keys")) == 1 and speaker == {"muted": False}
    # Read for the commands only: the item's own attribute list does not grow.
    assert "current_tilt_position" not in reading(SHADE, "open", COVER)["attributes"]
    assert set(reading(LAMP, "on", LIGHT)["attributes"]) <= {"brightness"}


def check_details(details: Any) -> None:
    """What a display draws of a room device as it comes, checking nothing a second time."""
    assert type(details) is dict and details
    assert set(details) <= {"warmth", "color", "plain", "position", "tilt", "muted", "steps", "keys"}
    if (warmth := details.get("warmth")) is not None:
        assert {"min", "max"} <= set(warmth) <= {"min", "max", "value"}
        # Its slider goes in steps of 50 from 2000, and has two ends.
        assert -(-(warmth["min"] - 2000) // 50) < (warmth["max"] - 2000) // 50
        _whole(warmth["min"], 2000, 7000)
        _whole(warmth["max"], 2000, 7000)
        _whole(warmth.get("value", 1000), 1000, 20000)
    if (color := details.get("color")) is not None:
        assert set(color) in (set(), {"hue", "saturation"})
        _whole(color.get("hue", 0), 0, 360)
        _whole(color.get("saturation", 0), 0, 100)
    for name in ("position", "tilt"):
        _whole(details.get(name, 0), 0, 100)
    assert details.get("plain", True) is True and details.get("steps", True) is True
    assert type(details.get("muted", True)) is bool
    if "keys" in details:
        check_keys(details["keys"])


def test_every_detail_of_a_hostile_device_is_whole_and_bounded() -> None:
    policy, seen = compiled(level_grants=[grant(LAMP), grant(FAN)]).policy, Counter[str]()
    for seed in range(2000):
        house = _House(seed)
        pick, names = house.pick, [house.rows(house.word, 12) for _ in range(3)]
        kelvin = [1000, 1500, 1990, 2000, 2010, 2040, 2203, 2703, 6535, 7000, 9000]
        entity = (LAMP, SHADE, PLAYER, FAN)[seed % 4]
        state = pick({
            LAMP: ["on", "off"], FAN: ["on", "off"], SHADE: ["open", "closed", "opening", "closing"], PLAYER: ["on", "off", "playing", "paused", "idle", "buffering"],
        }[entity], ("unavailable", "unknown", "", "odd"))
        attributes = {
            "supported_color_modes": pick([["color_temp", "xy"], ["color_temp"], ["hs"], ["onoff"], ["brightness"]]),
            "color_mode": pick(["color_temp", "xy", "hs"]), "hs_color": pick([[28.4, 65.2], [359.9, 100], [0, 0], [400, 5], [1], None]),
            **{key: pick(kelvin, _NUMBERS) for key in ("min_color_temp_kelvin", "max_color_temp_kelvin", "color_temp_kelvin")},
            "supported_features": pick([255, 2**24 - 1, 1024 | 8, 4, 0], _NUMBERS), "device_class": pick(["shade", "tv", "speaker", None]),
            "current_position": pick([0, 1, 40, 99.6, 100], (*_NUMBERS, 100.2)), "current_tilt_position": pick([0, 2, 50, 100], (*_NUMBERS, 100.2)),
            "is_volume_muted": pick([True, False], (*_ODD, *_NUMBERS), 0.2), "volume_level": pick([0, 0.25, 1], _NUMBERS),
            "effect": house.word(), "effect_list": names[0], "preset_modes": names[1], "source": house.word(), "source_list": names[2],
            "shuffle": pick([True, False]), "repeat": pick(["off", "all", "one"]),
            "preset_mode": house.word(), "direction": pick(["forward", "reverse"], (*_ODD, "odd")),
        }
        cached = {key: value for key, raw in attributes.items() if (value := upstream_value(key, raw)) is not None}
        details = policy.features[item_key(ROOM, entity)].value({entity: str(state)}, {entity: cached}).get("details")
        if details is None:
            continue
        try:
            check_details(details)
        except AssertionError as error:
            raise AssertionError(f"house {seed}, {details}: {error}") from error
        ops = [row["op"] for row in details.get("keys", ()) if "op" in row]
        seen.update([*details, *details.get("warmth", ()), *details.get("color", ()), *ops])
    assert not {
        "warmth", "min", "max", "value", "color", "hue", "saturation", "plain", "position", "tilt", "muted", "steps", "keys",
        "key_effect", "key_source", "key_mode", "key_direction",
    } - set(seen)


def test_a_command_needs_reported_support_a_real_change_and_the_reported_range() -> None:
    warmth, color = action(LAMP, "warmth"), action(LAMP, "color")
    lamp = reading(LAMP, "on", LIGHT)
    assert warmth.admits({"step": 40}, lamp)
    assert not warmth.admits({"step": 14}, lamp), "2700 K is what the lamp already shows"
    assert not warmth.admits({"step": 91}, lamp), "6550 K is past what the lamp reports"
    assert warmth.admits({"step": 14}, reading(LAMP, "off", LIGHT))
    dim = reading(LAMP, "on", {"supported_color_modes": ["brightness"]})
    assert not warmth.admits({"step": 40}, dim) and not color.admits({"hue": 1, "saturation": 100}, dim)
    shown = reading(LAMP, "on", LIGHT | {"color_mode": "hs", "hs_color": [359, 100]})
    assert not color.admits({"hue": 0, "saturation": 100}, shown)
    assert color.admits({"hue": 2, "saturation": 100}, shown)
    # In the middle of the wheel it is white, whatever the hue.
    assert color.admits({"hue": 30, "saturation": 0}, shown)
    white = reading(LAMP, "on", LIGHT | {"color_mode": "hs", "hs_color": [0, 0]})
    assert not color.admits({"hue": 30, "saturation": 0}, white) and color.admits({"hue": 30, "saturation": 10}, white)

    position, tilt = action(SHADE, "position"), action(SHADE, "tilt")
    shade = reading(SHADE, "open", COVER)
    assert position.admits({"percent": 75}, shade) and not position.admits({"percent": 40}, shade)
    down = reading(SHADE, "closed", COVER | {"current_position": 0})
    assert tilt.admits({"percent": 100}, down) and not tilt.admits({"percent": 0}, down)
    for device in ("garage", "door", "gate"):
        entry = reading(SHADE, "open", COVER | {"device_class": device})
        assert not position.admits({"percent": 75}, entry)
        assert not tilt.admits({"percent": 100}, reading(SHADE, "closed", COVER | {"device_class": device, "current_position": 0}))
        assert not position.admits({"percent": 40}, reading(SHADE, "closing", COVER | {"device_class": device}))
    # A shade on its way only passes the place it reports: a display may let go right there.
    for way in ("opening", "closing"):
        passing = reading(SHADE, way, COVER)
        assert all(position.admits({"percent": percent}, passing) for percent in (39, 40, 41, 75))
        assert not tilt.admits({"percent": 0}, passing)
    fixed = reading(SHADE, "open", COVER | {"supported_features": 11})
    assert not position.admits({"percent": 75}, fixed)

    speaker = reading(PLAYER, "playing", SPEAKER)
    assert action(PLAYER, "key_mute").admits({"on": True}, speaker) and not action(PLAYER, "key_mute").admits({"on": False}, speaker)
    assert action(PLAYER, "key_next").admits({}, speaker)
    assert not action(PLAYER, "key_next").admits({}, reading(PLAYER, "playing", SPEAKER | {"supported_features": 4}))
    for spec in (warmth, color, position, tilt, action(PLAYER, "key_next"), action(PLAYER, "key_mute")):
        for state in (None, "", "unknown", "unavailable"):
            assert not spec.permits({}, state)
    assert not action(PLAYER, "key_next").admits({}, reading(PLAYER, "idle", SPEAKER))


def harness() -> LanHarness:
    h = LanHarness(compiled())
    h.ha.states.update({LAMP: "on", SHADE: "open", PLAYER: "playing", GARAGE: "closed", THERMOSTAT: "heat"})
    h.ha.attributes = {
        **h.ha.attributes, LAMP: LIGHT, SHADE: COVER, PLAYER: SPEAKER, GARAGE: COVER | {"device_class": "garage"},
        THERMOSTAT: {"temperature": 70},
    }
    return h


async def lower(h: Any, tilt: int = 0) -> None:
    """The shade is all the way down, where it can tilt."""
    h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "closed", "a": {"current_position": 0, "current_tilt_position": tilt}, "c": "ctx-lower"}}}})
    await h.clock.advance(0)


@pytest.mark.parametrize(("entity", "name", "args", "service", "data", "noise", "proof"), [
    (LAMP, "warmth", {"step": 40}, "turn_on", {"color_temp_kelvin": 4000}, {"a": {"brightness": 200}}, {"a": {"color_temp_kelvin": 4000}}),
    (LAMP, "color", {"hue": 44, "saturation": 60}, "turn_on", {"hs_color": [220, 60]}, {"a": {"hs_color": [28.0, 65]}},
     {"a": {"color_mode": "xy", "hs_color": [217.9, 57.3]}}),
    # A white light may report any hue. It is there once it is pale.
    (LAMP, "color", {"hue": 44, "saturation": 0}, "turn_on", {"hs_color": [220, 0]}, {"a": {"hs_color": [220, 65]}},
     {"a": {"color_mode": "hs", "hs_color": [28.0, 3]}}),
    (SHADE, "position", {"percent": 75}, "set_cover_position", {"position": 75}, {"a": {"current_position": 41}}, {"s": "opening"}),
    (SHADE, "tilt", {"percent": 100}, "set_cover_tilt_position", {"tilt_position": 100}, {"a": {"current_position": 75}},
     {"a": {"current_tilt_position": 99}}),
    (PLAYER, "key_next", {}, "media_next_track", None, {"a": {"volume_level": 0.4}}, {"a": {"media_title": "Second fixture"}}),
    (PLAYER, "key_previous", {}, "media_previous_track", None, {"a": {"volume_level": 0.4}}, {"a": {"media_position": 0}}),
    (PLAYER, "key_mute", {"on": True}, "volume_mute", {"is_volume_muted": True}, {"a": {"volume_level": 0.4}}, {"a": {"is_volume_muted": True}}),
])
@async_test
async def test_each_command_sends_one_exact_call_and_waits_for_its_own_reading(
    entity: str, name: str, args: dict[str, Any], service: str, data: Any, noise: dict[str, Any], proof: dict[str, Any],
) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        if name == "tilt":
            await lower(h)
            wall.drain()
        viewer = await h.display(READER, view=ROOM)
        seen = of_type(viewer.drain(), "snapshot")[-1]
        assert not seen.get("grants")
        await viewer.send(intent(seen["epoch"], entity, name, args))
        assert statuses(viewer) == ["rejected"]
        await wall.send(intent(epoch + 1, entity, name, args, request="stale"))
        assert statuses(wall) == ["rejected"]
        assert not h.ha.service_calls

        h.ha.ack_context = "ctx-detail"
        await wall.send(intent(epoch, entity, name, args))
        await wall.send(intent(epoch, entity, name, args, request="again"))
        assert results(wall.drain()) == [("device", "accepted"), ("again", "rejected")]
        (call,) = h.ha.service_calls
        assert (call["service"], call["target"], call.get("service_data")) == (service, {"entity_id": entity}, data)
        h.ha.push_raw_event({"c": {entity: {"+": {**noise, "c": "ctx-detail"}}}})
        h.ha.push_raw_event({"c": {entity: {"+": {**proof, "c": "ctx-other"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == []
        h.ha.push_raw_event({"c": {entity: {"+": {**proof, "c": "ctx-detail"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["confirmed"]


@pytest.mark.parametrize(("state", "position", "tilt", "allowed"), [
    ("closed", 0, 0, True), ("closed", 0, 98, True), ("closing", 0, 0, True), ("open", 50, 100, True), ("open", None, 30, True),
    ("open", 40, 0, False), ("open", 100, 0, False), ("open", None, 0, False), ("opening", 100, 98, False), ("closing", 20, 98, False),
])
def test_a_shade_tilts_only_with_the_cloth_down_or_where_it_shows_that_it_can(
    state: str, position: int | None, tilt: int, allowed: bool,
) -> None:
    value = reading(SHADE, state, COVER | {"current_position": position, "current_tilt_position": tilt})
    assert action(SHADE, "tilt").admits({"percent": 60}, value) is allowed
    if position is not None:
        assert action(SHADE, "position").admits({"percent": 70}, value), "the rule is for tilt alone"


@async_test
async def test_a_shade_that_was_tilted_and_then_opened_refuses_a_tilt() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await lower(h)
        h.ha.ack_context = "ctx-tilt"
        await wall.send(intent(epoch, SHADE, "tilt", {"percent": 98}))
        h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"current_tilt_position": 98}, "c": "ctx-tilt"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["accepted", "confirmed"]
        # The library keeps the old tilt until it reads the shade again.
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "opening", "a": {"current_position": 100}, "c": "ctx-other"}}}})
        await h.clock.advance(0)
        await wall.send(intent(epoch, SHADE, "tilt", {"percent": 60}, request="late"))
        assert statuses(wall) == ["rejected"]
        assert [call["service"] for call in h.ha.service_calls] == ["set_cover_tilt_position"]


@async_test
async def test_a_moving_shade_can_be_kept_where_it_is() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, SHADE, "position", {"percent": 40}, request="rest"))
        assert statuses(wall) == ["rejected"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "closing", "a": {"current_position": 41}, "c": "ctx-other"}}}})
        await h.clock.advance(0)
        h.ha.ack_context = "ctx-keep"
        await wall.send(intent(epoch, SHADE, "position", {"percent": 40}, request="keep"))
        assert statuses(wall) == ["accepted"]
        assert [(call["service"], call["service_data"]) for call in h.ha.service_calls] == [("set_cover_position", {"position": 40})]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "a": {"current_position": 40}, "c": "ctx-keep"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["confirmed"]


@async_test
async def test_a_shade_told_twice_to_go_to_the_same_place_is_free_again_at_once() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]

        async def go(request: str, change: dict[str, Any]) -> None:
            h.ha.ack_context = f"ctx-{request}"
            await wall.send(intent(epoch, SHADE, "position", {"percent": 50}, request=request))
            assert statuses(wall) == ["accepted"]
            h.ha.push_raw_event({"c": {SHADE: {"+": {**change, "c": f"ctx-{request}"}}}})
            await h.clock.advance(0)

        await go("first", {"s": "opening", "a": {"current_position": 50}})
        assert statuses(wall) == ["confirmed"]
        # HA sends only what changed, and the position did not.
        await go("again", {"s": "open"})
        assert statuses(wall) == ["confirmed"]
        await wall.send(intent(epoch, SHADE, "position", {"percent": 75}, request="next"))
        assert statuses(wall) == ["accepted"]
        # Somewhere else, a bare state proves nothing.
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "closed", "c": "ctx-again"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == []


@async_test
async def test_a_garage_door_gets_no_position_command() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        snap = of_type(wall.drain(), "snapshot")[-1]
        for name, args in (("position", {"percent": 50}), ("tilt", {"percent": 50}), ("shade_stop", {})):
            await wall.send(intent(snap["epoch"], GARAGE, name, args))
            assert statuses(wall) == ["rejected"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"device_class": "garage"}}}}})
        await h.clock.advance(0)
        wall.drain()
        await wall.send(intent(snap["epoch"], SHADE, "position", {"percent": 75}))
        assert statuses(wall) == ["rejected"]
        assert not h.ha.service_calls


@pytest.mark.parametrize("other_display", [False, True])
@pytest.mark.parametrize(("name", "args", "service"), [
    ("shade_open", {}, "open_cover"), ("shade_close", {}, "close_cover"),
    ("position", {"percent": 75}, "set_cover_position"), ("tilt", {"percent": 100}, "set_cover_tilt_position"),
])
@async_test
async def test_stop_reaches_a_shade_that_does_not_report_the_move_the_panel_started(
    name: str, args: dict[str, Any], service: str, other_display: bool,
) -> None:
    async with harness() as h:
        first, second = await h.display(view=ROOM), await h.display(SECOND, view=ROOM)
        epochs = [of_type(display.drain(), "snapshot")[-1]["epoch"] for display in (first, second)]
        if name == "tilt":
            await lower(h)
        h.ha.apply_service_calls = False  # HA says the same state all the way
        await first.send(intent(epochs[0], SHADE, name, args, request="move"))
        assert results(first.drain()) == [("move", "accepted")]
        await second.send(intent(epochs[1], SHADE, "position", {"percent": 10}, request="another"))
        assert results(second.drain()) == [("another", "rejected")]
        stopper, epoch = (second, epochs[1]) if other_display else (first, epochs[0])
        await stopper.send(intent(epoch, SHADE, "shade_stop", {}, request="stop"))
        await h.clock.advance(0)
        answers = results(first.drain()) + results(second.drain())
        assert sorted(answers) == [("move", "interrupted"), ("stop", "accepted"), ("stop", "confirmed")]
        assert [call["service"] for call in h.ha.service_calls] == [service, "stop_cover"]
        # The shade is free again at once, and the old move never answers a second time.
        await first.send(intent(epochs[0], SHADE, "shade_open" if name == "tilt" else "shade_close", {}, request="next"))
        assert results(first.drain()) == [("next", "accepted")]
        assert results(await h.tick(first, 31)) == [("next", "error")]


@async_test
async def test_a_move_still_queued_when_another_display_stops_the_shade_never_starts() -> None:
    async with harness() as h:
        h.ha.make_group(LAMP)
        first, second = await h.display(view=ROOM), await h.display(SECOND, view=ROOM)
        epochs = [of_type(display.drain(), "snapshot")[-1]["epoch"] for display in (first, second)]
        h.ha.apply_service_calls, h.ha.hold_acks = False, True
        await first.send(intent(epochs[0], LAMP, "level", {"percent": 20}, request="held"))
        await first.send(intent(epochs[0], SHADE, "shade_close", {}, request="queued"))
        h.ha.hold_acks = False
        await second.send(intent(epochs[1], SHADE, "shade_stop", {}, request="stop"))
        assert results(second.drain()) == [("stop", "accepted"), ("stop", "confirmed")]
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(first.drain()) == [("queued", "interrupted"), ("held", "accepted")]
        assert [call["service"] for call in h.ha.service_calls] == ["turn_on", "stop_cover"]


def test_only_these_are_answered_before_an_observation() -> None:
    """That answer means that HA accepted the call. It is for those whose effect HA may never report."""
    package = Path(__file__).resolve().parents[1] / "panel_gateway"
    assert [source.name for source in sorted(package.glob("*.py")) if re.search(r"\bsettled=", source.read_text())] == ["device_controls.py", "room_picks.py", "room_players.py"]
    controls = compiled(), compile_lan_controls(entries(), identities(), entry_approval(), garage_stop=True)
    actions = [action for control in controls for action in control.policy.actions.values()]
    assert any(action.action_id.endswith(".stop_door") for action in actions)
    assert {action.action_id for action in actions if action.settled is not None} == {
        f"{item_key(ROOM, SHADE)}.shade_stop", f"{item_key(ROOM, LAMP)}.key_effect", *(f"{item_key(ROOM, PLAYER)}.{name}" for name in ("key_louder", "key_quieter", "key_toggle")),
    }
