"""``PANEL_ROOM_DETAILS``: a room's TV, off and its volume. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.room_power import item_key
from tests.harness import async_test, of_type
from tests.test_device_controls import PLAYER, device_grant, intent
from tests.test_lan_controls import READER, LanHarness, statuses
from tests.test_room_details import SPEAKER, action, compiled, reading
from tests.test_room_details import harness as room
from tests.test_room_device_policy import ROOM, results

# As a TV reports itself that plays through a sound bar: every step, no level. Off is among them, on is not.
BAR = {"supported_features": 24377, "volume_level": 0.28, "is_volume_muted": False, "device_class": "tv"}
OWN = BAR | {"supported_features": 24377 | 4}  # its own speakers take a level
RUNNING = ("on", "playing", "paused", "idle", "buffering")


def tv(state: str = "on", attributes: dict[str, Any] = BAR) -> LanHarness:
    h = room()
    h.ha.states[PLAYER] = state
    h.ha.attributes = {**h.ha.attributes, PLAYER: attributes}
    return h


def test_a_tv_says_what_it_can_do_and_a_speaker_does_not_gain_it() -> None:
    assert reading(PLAYER, "on", BAR)["details"] == {"next": True, "previous": True, "muted": False, "off": True, "steps": True, "toggle": True}
    assert reading(PLAYER, "on", OWN)["details"] == {"next": True, "previous": True, "muted": False, "off": True, "toggle": True}
    for one in (1, 16384):
        assert "toggle" not in reading(PLAYER, "on", BAR | {"supported_features": 24377 & ~one})["details"], "it takes both"
    assert not {"off", "steps", "toggle"} & set(reading(PLAYER, "playing", SPEAKER)["details"])
    for name in ("off", "louder", "quieter", "toggle"):
        assert not action(PLAYER, name).admits({}, reading(PLAYER, "playing", SPEAKER))
        assert not action(PLAYER, name).admits({}, reading(PLAYER, "playing", BAR | {"supported_features": "24377"}))


def test_a_level_goes_only_to_a_player_that_takes_one_and_steps_only_to_one_that_does_not() -> None:
    volume, louder, quieter = (action(PLAYER, name) for name in ("volume", "louder", "quieter"))
    for state in ("on", "playing", "paused", "idle"):
        bar, own = reading(PLAYER, state, BAR), reading(PLAYER, state, OWN)
        assert not volume.admits({"percent": 40}, bar) and volume.admits({"percent": 40}, own)
        assert louder.admits({}, bar) and quieter.admits({}, bar)
        assert not louder.admits({}, own) and not quieter.admits({}, own)
        assert volume.permits({"percent": 40}, state)
        assert action(PLAYER, "mute").permits({"on": True}, state)
    assert volume.admits({"percent": 40}, reading(PLAYER, "playing", SPEAKER))
    top, bottom = (reading(PLAYER, "on", BAR | {"volume_level": level}) for level in (1.0, 0.0))
    assert not louder.admits({}, top) and quieter.admits({}, top)
    assert louder.admits({}, bottom) and not quieter.admits({}, bottom)
    silent = {key: value for key, value in BAR.items() if key != "volume_level"}
    assert louder.admits({}, reading(PLAYER, "on", silent)) and quieter.admits({}, reading(PLAYER, "on", silent))


def test_a_tv_that_is_off_or_gone_gets_no_command() -> None:
    for name in ("off", "louder", "quieter"):
        spec = action(PLAYER, name)
        assert all(spec.permits({}, state) for state in RUNNING)
        for state in ("off", "standby", "unavailable", "unknown", "", None):
            assert not spec.permits({}, state)


@pytest.mark.parametrize("state", RUNNING)
@pytest.mark.parametrize("ends", ["off", "unavailable"])
@async_test
async def test_off_is_sent_once_and_confirmed_when_the_tv_is_off_or_gone(state: str, ends: str) -> None:
    async with tv(state) as h:
        wall, viewer = await h.display(view=ROOM), await h.display(READER, view=ROOM)
        epoch, other = (of_type(display.drain(), "snapshot")[-1]["epoch"] for display in (wall, viewer))
        await viewer.send(intent(other, PLAYER, "off", {}))
        assert statuses(viewer) == ["rejected"]
        h.ha.ack_context = "ctx-off"
        await wall.send(intent(epoch, PLAYER, "off", {}))
        await wall.send(intent(epoch, PLAYER, "off", {}, request="again"))
        assert results(wall.drain()) == [("device", "accepted"), ("again", "rejected")]
        # What it still says on its way there, and what another person did, is not the answer.
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"s": "idle" if state != "idle" else "paused", "c": "ctx-off"}}}})
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"s": ends, "c": "ctx-other"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == []
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"s": "on", "c": "ctx-other"}}}})
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"s": ends, "c": "ctx-off"}}}})
        await h.clock.advance(0)
        assert statuses(wall) == ["confirmed"]
        assert [(call["service"], call["target"], call.get("service_data")) for call in h.ha.service_calls] == [
            ("turn_off", {"entity_id": PLAYER}, None),
        ]
        await wall.send(intent(epoch, PLAYER, "off", {}, request="late"))
        assert statuses(wall) == ["rejected"]


@async_test
async def test_each_step_is_one_call_and_the_next_does_not_wait_for_a_reading() -> None:
    async with tv() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        for turn, name in enumerate(("louder", "louder", "louder", "quieter")):
            h.ha.ack_context = f"ctx-{turn}"
            await wall.send(intent(epoch, PLAYER, name, {}, request=str(turn)))
            await h.clock.advance(0)
            assert results(wall.drain()) == [(str(turn), "accepted"), (str(turn), "confirmed")]
        assert [call["service"] for call in h.ha.service_calls] == ["volume_up"] * 3 + ["volume_down"]
        await wall.send(intent(epoch, PLAYER, "volume", {"percent": 40}, request="level"))
        assert statuses(wall) == ["rejected"]
        assert len(h.ha.service_calls) == 4


@async_test
async def test_a_step_without_an_answer_says_so() -> None:
    async with tv() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        h.ha.hold_acks = True
        await wall.send(intent(epoch, PLAYER, "louder", {}))
        await h.clock.advance(4)
        assert statuses(wall) == []
        await h.clock.advance(2)
        assert statuses(wall) == ["error"]


@async_test
async def test_a_tv_on_an_hdmi_input_takes_play_or_pause_as_one_key() -> None:
    for state in ("playing", "paused", "idle", "buffering", "off"):
        assert not action(PLAYER, "toggle").permits({}, state), "there Play and Pause are two commands"
    without = compiled(device_grants=[device_grant(PLAYER, ["volume", "play"])]).policy.actions
    assert f"{item_key(ROOM, PLAYER)}.off" in without and f"{item_key(ROOM, PLAYER)}.toggle" not in without
    async with tv() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, PLAYER, "toggle", {}))
        await h.clock.advance(0)
        assert statuses(wall) == ["accepted", "confirmed"]
        assert [call["service"] for call in h.ha.service_calls] == ["media_play_pause"]
