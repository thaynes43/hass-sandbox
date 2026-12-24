"""``PANEL_ROOM_DETAILS``: Tilt Open and Tilt Close of one shade. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.room_power import item_key
from tests.harness import async_test, of_type
from tests.test_device_controls import SHADE, device_grant, intent
from tests.test_lan_controls import statuses
from tests.test_room_details import COVER, action, compiled, harness, lower, reading
from tests.test_room_device_policy import ROOM

KEYS = {"key_tilt_open": "open_cover_tilt", "key_tilt_close": "close_cover_tilt"}


def shade(state: str, position: int | None, tilt: int | None, **more: Any) -> Any:
    return reading(SHADE, state, COVER | {"current_position": position, "current_tilt_position": tilt} | more)


@pytest.mark.parametrize(("state", "position", "tilt", "allowed"), [
    # Down, half tilted, up, where only the slats of some shades turn, and on the way with an old reading.
    ("closed", 0, 0, {"key_tilt_open"}), ("closed", 0, 98, {"key_tilt_close"}), ("closed", 0, 50, set(KEYS)),
    # Up, both bring it down first, also where it already counts as shut.
    ("open", 100, 0, set(KEYS)), ("open", 50, 100, {"key_tilt_close"}),
    ("opening", 100, 98, set(KEYS)), ("closing", 0, 0, set(KEYS)),
    ("unavailable", 0, 50, set()), ("unknown", 0, 50, set()), ("closed", 0, None, set()),
])
def test_a_tilt_key_works_at_any_height_until_the_slats_are_there(
    state: str, position: int, tilt: int | None, allowed: set[str],
) -> None:
    assert {name for name in KEYS if action(SHADE, name).admits({}, shade(state, position, tilt))} == allowed


def tilts(value: Any) -> list[Any]:
    return [line for line in value.get("details", {}).get("keys", []) if line.get("tile")]


def test_only_a_shade_that_reports_both_keys_has_them() -> None:
    (line,) = tilts(shade("closed", 0, 50))
    assert [key[:2] for key in line["all"]] == [["key_tilt_open", "Tilt Open"], ["key_tilt_close", "Tilt Close"]]
    for lacking in ({"supported_features": 15}, {"supported_features": 255 & ~16}, {"supported_features": 255 & ~32}, {"device_class": "garage"}):
        value = shade("closed", 0, 50, **lacking)
        assert not tilts(value)
        assert not any(action(SHADE, name).admits({}, value) for name in KEYS)
    for grants in (["shade_open"], ["shade_close"], ["shade_open", "shade_stop"], ["shade_close", "shade_stop"]):
        actions = compiled(device_grants=[device_grant(SHADE, grants)]).policy.actions
        assert not any(f"{item_key(ROOM, SHADE)}.{name}" in actions for name in KEYS), "it takes the right to move it both ways"


@pytest.mark.parametrize(("state", "position", "tilt", "tells"), [
    ("open", 100, 0, True), ("open", 40, 0, True), ("open", 50, 60, False), ("closed", 0, 0, False), ("opening", 60, 0, False),
])
def test_a_key_that_brings_the_shade_down_first_has_the_words_for_it(state: str, position: int, tilt: int, tells: bool) -> None:
    ((*_, line),) = [tilts(shade(state, position, tilt))]
    assert {key[2].get("tell") for key in line["all"]} == {"Coming down to tilt…" if tells else None}


@pytest.mark.parametrize(("state", "position", "now"), [
    ("open", 50, "50"), ("open", 26, "25"), ("open", 40, None), ("closing", 50, None), ("closed", 0, None),
])
def test_three_positions_are_one_choice(state: str, position: int, now: str | None) -> None:
    (line,) = [line for line in shade(state, position, 0)["details"]["keys"] if line.get("op") == "position"]
    assert line["now"] == now
    assert line["all"] == [[str(place), f"{place}%", {"with": {"percent": place}}] for place in (25, 50, 75)]


@pytest.mark.parametrize(("name", "down", "proof"), [
    ("key_tilt_open", True, {"a": {"current_tilt_position": 98}}), ("key_tilt_close", True, {"a": {"current_tilt_position": 0}}),
    ("key_tilt_open", False, {"s": "closing"}), ("key_tilt_open", False, {"a": {"current_tilt_position": 100}}), ("key_tilt_open", False, {"s": "closed"}),
])
@async_test
async def test_a_tilt_key_is_one_call_and_its_own_reading_confirms_it(name: str, down: bool, proof: dict[str, Any]) -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        if down:
            await lower(h, 50)
            wall.drain()
        h.ha.ack_context = "ctx-tilt"
        await wall.send(intent(epoch, SHADE, name, {}))
        (call,) = h.ha.service_calls
        assert (call["service"], call["target"], call.get("service_data")) == (KEYS[name], {"entity_id": SHADE}, None)
        for context, told in (("ctx-other", proof), ("ctx-tilt", {"a": {"current_position": 7}})):
            h.ha.push_raw_event({"c": {SHADE: {"+": {**told, "c": context}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["accepted"], "somebody else's reading, or one of another kind, proves nothing"
        h.ha.push_raw_event({"c": {SHADE: {"+": {**proof, "c": "ctx-tilt"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["confirmed"]


def test_a_tilt_key_reads_all_that_its_arrival_is_judged_by() -> None:
    # Without the height a raised shade would count as down.
    for name in KEYS:
        assert action(SHADE, name).confirm_attributes == {"current_tilt_position", "current_position"}


@async_test
async def test_stop_goes_out_while_a_shade_comes_down_to_tilt() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, SHADE, "key_tilt_open", {}, request="tilt"))
        await wall.send(intent(epoch, SHADE, "key_tilt_close", {}, request="second"))
        await wall.send(intent(epoch, SHADE, "shade_stop", {}, request="stop"))
        await h.clock.advance(0)
        assert [call["service"] for call in h.ha.service_calls] == ["open_cover_tilt", "stop_cover"]
        assert "interrupted" in statuses(wall)
