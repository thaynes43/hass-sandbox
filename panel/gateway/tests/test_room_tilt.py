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

KEYS = {"tilt_open": "open_cover_tilt", "tilt_close": "close_cover_tilt"}


def shade(state: str, position: int | None, tilt: int | None, **more: Any) -> Any:
    return reading(SHADE, state, COVER | {"current_position": position, "current_tilt_position": tilt} | more)


@pytest.mark.parametrize(("state", "position", "tilt", "allowed"), [
    # Down, half tilted, up, where only the slats of some shades turn, and on the way with an old reading.
    ("closed", 0, 0, {"tilt_open"}), ("closed", 0, 98, {"tilt_close"}), ("closed", 0, 50, set(KEYS)),
    ("open", 100, 0, {"tilt_open"}), ("open", 50, 100, {"tilt_close"}),
    ("opening", 100, 98, set(KEYS)), ("closing", 0, 0, set(KEYS)),
    ("unavailable", 0, 50, set()), ("unknown", 0, 50, set()), ("closed", 0, None, set()),
])
def test_a_tilt_key_works_at_any_height_until_the_slats_are_there(
    state: str, position: int, tilt: int | None, allowed: set[str],
) -> None:
    assert {name for name in KEYS if action(SHADE, name).admits({}, shade(state, position, tilt))} == allowed


def test_only_a_shade_that_reports_both_keys_has_them() -> None:
    assert shade("closed", 0, 50)["details"] == {"position": 0, "tilt": 50, "tilting": True}
    for lacking in ({"supported_features": 15}, {"supported_features": 255 & ~16}, {"supported_features": 255 & ~32}, {"device_class": "garage"}):
        value = shade("closed", 0, 50, **lacking)
        assert "tilting" not in value.get("details", {})
        assert not any(action(SHADE, name).admits({}, value) for name in KEYS)
    for grants in (["shade_open"], ["shade_close"], ["shade_open", "shade_stop"], ["shade_close", "shade_stop"]):
        actions = compiled(device_grants=[device_grant(SHADE, grants)]).policy.actions
        assert not any(f"{item_key(ROOM, SHADE)}.{name}" in actions for name in KEYS), "it takes the right to move it both ways"


@pytest.mark.parametrize(("name", "down", "proof"), [
    ("tilt_open", True, {"a": {"current_tilt_position": 98}}), ("tilt_close", True, {"a": {"current_tilt_position": 0}}),
    ("tilt_open", False, {"s": "closing"}), ("tilt_open", False, {"a": {"current_tilt_position": 100}}), ("tilt_open", False, {"s": "closed"}),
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


@async_test
async def test_stop_goes_out_while_a_shade_comes_down_to_tilt() -> None:
    async with harness() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, SHADE, "tilt_open", {}, request="tilt"))
        await wall.send(intent(epoch, SHADE, "tilt_close", {}, request="second"))
        await wall.send(intent(epoch, SHADE, "shade_stop", {}, request="stop"))
        await h.clock.advance(0)
        assert [call["service"] for call in h.ha.service_calls] == ["open_cover_tilt", "stop_cover"]
        assert "interrupted" in statuses(wall)
