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


def keys(value: Any) -> dict[str, tuple[str, bool]]:
    """Every offered key by its command: its word, and whether it can be pressed."""
    return {key[0]: (key[1], "off" not in (key[2] if len(key) > 2 else {})) for line in value["details"]["keys"] for key in line["all"]}


def pressable(state: str, attributes: dict[str, Any]) -> set[str]:
    return {name for name, (_word, ready) in keys(reading(PLAYER, state, attributes)).items() if ready}


def rows(value: Any) -> list[tuple[str | None, list[str]]]:
    return [(line.get("name"), [key[1] for key in line["all"]]) for line in value["details"]["keys"]]


def test_a_tv_offers_what_it_can_do_and_a_speaker_does_not_gain_it() -> None:
    assert rows(reading(PLAYER, "on", BAR)) == [
        (None, ["Previous", "Play or pause", "Next"]), ("Volume 28%", ["Quieter", "Mute", "Louder"]), (None, ["Turn off"]),
    ]
    assert rows(reading(PLAYER, "on", OWN)) == [(None, ["Previous", "Play or pause", "Next"]), (None, ["Mute", "Turn off"])]
    assert rows(reading(PLAYER, "playing", SPEAKER)) == [(None, ["Previous", "Pause", "Next", "Mute"])]
    for one in (1, 16384):
        assert "key_toggle" not in keys(reading(PLAYER, "on", BAR | {"supported_features": 24377 & ~one})), "it takes both"
    for name in ("key_off", "key_louder", "key_quieter", "key_toggle"):
        assert not action(PLAYER, name).admits({}, reading(PLAYER, "playing", SPEAKER))
        assert not action(PLAYER, name).admits({}, reading(PLAYER, "playing", BAR | {"supported_features": "24377"}))
    assert [reading(PLAYER, "on", BAR | {"is_volume_muted": muted})["details"].get("muted") for muted in (True, False, None)] == [True, False, None]


def test_a_speakers_tile_has_what_the_originals_card_has_and_a_tv_keeps_its_name() -> None:
    def on_tile(attributes: dict[str, Any]) -> list[list[str]]:
        return [[key[1] for key in line["all"]] for line in reading(PLAYER, "paused", attributes)["details"]["keys"] if line.get("tile")]

    assert on_tile(SPEAKER) == [["Previous", "Play", "Next", "Mute"]] == on_tile(SPEAKER | {"device_class": "speaker"})
    assert on_tile(BAR) == on_tile(OWN) == []
    # One that takes only a level has nothing beside Play, which its tile has already.
    assert on_tile({"supported_features": 4, "volume_level": 0.3}) == []


@pytest.mark.parametrize(("state", "middle", "can"), [
    ("playing", "pause", {"pause", "key_previous", "key_next"}), ("paused", "play", {"play", "key_previous", "key_next"}),
    ("idle", "play", {"play"}), ("on", "key_toggle", {"key_toggle"}), ("buffering", "pause", set()), ("off", "play", set()),
])
def test_the_middle_key_follows_the_player_and_stays_in_its_place(state: str, middle: str, can: set[str]) -> None:
    (first, *_) = reading(PLAYER, state, BAR)["details"]["keys"]
    assert [key[0] for key in first["all"]] == ["key_previous", middle, "key_next"]
    assert pressable(state, BAR) & {"play", "pause", "key_toggle", "key_previous", "key_next"} == can


def test_a_level_goes_only_to_a_player_that_takes_one_and_steps_only_to_one_that_does_not() -> None:
    volume, louder, quieter = (action(PLAYER, name) for name in ("volume", "key_louder", "key_quieter"))
    for state in ("on", "playing", "paused", "idle"):
        bar, own = reading(PLAYER, state, BAR), reading(PLAYER, state, OWN)
        assert not volume.admits({"percent": 40}, bar) and volume.admits({"percent": 40}, own)
        assert louder.admits({}, bar) and quieter.admits({}, bar)
        assert not louder.admits({}, own) and not quieter.admits({}, own)
        assert volume.permits({"percent": 40}, state)
        assert action(PLAYER, "key_mute").admits({"on": True}, bar) and action(PLAYER, "key_mute").admits({"on": True}, own)
    assert volume.admits({"percent": 40}, reading(PLAYER, "playing", SPEAKER))
    steps = {"key_louder", "key_quieter"}
    assert pressable("on", BAR | {"volume_level": 1.0}) & steps == {"key_quieter"}
    assert pressable("on", BAR | {"volume_level": 0.0}) & steps == {"key_louder"}
    for level in (None, "loud", 5.0, float("nan")):
        silent = reading(PLAYER, "on", BAR | {"volume_level": level})
        assert rows(silent)[1][0] == "Volume" and louder.admits({}, silent) and quieter.admits({}, silent)


def test_mute_sends_what_it_says_and_a_newer_reading_refuses_the_older_key() -> None:
    mute = action(PLAYER, "key_mute")
    loud, muted = (reading(PLAYER, "playing", SPEAKER | {"is_volume_muted": state}) for state in (False, True))
    assert mute.admits({"on": True}, loud) and not mute.admits({"on": False}, loud)
    assert mute.admits({"on": False}, muted) and not mute.admits({"on": True}, muted)
    assert not mute.admits({"on": True}, reading(PLAYER, "playing", SPEAKER | {"supported_features": 4}))
    assert not mute.admits({"on": True}, reading(PLAYER, "buffering", SPEAKER))


def test_a_tv_that_is_off_or_gone_gets_no_command() -> None:
    for name in ("key_off", "key_louder", "key_quieter"):
        spec = action(PLAYER, name)
        assert all(spec.admits({}, reading(PLAYER, state, BAR)) for state in RUNNING)
        for state in ("off", "standby", "unavailable", "unknown"):
            assert not spec.admits({}, reading(PLAYER, state, BAR))
        assert not any(spec.permits({}, state) for state in ("unavailable", "unknown", "", None))


@pytest.mark.parametrize("state", RUNNING)
@pytest.mark.parametrize("ends", ["off", "unavailable"])
@async_test
async def test_off_is_sent_once_and_confirmed_when_the_tv_is_off_or_gone(state: str, ends: str) -> None:
    async with tv(state) as h:
        wall, viewer = await h.display(view=ROOM), await h.display(READER, view=ROOM)
        epoch, other = (of_type(display.drain(), "snapshot")[-1]["epoch"] for display in (wall, viewer))
        await viewer.send(intent(other, PLAYER, "key_off", {}))
        assert statuses(viewer) == ["rejected"]
        h.ha.ack_context = "ctx-off"
        await wall.send(intent(epoch, PLAYER, "key_off", {}))
        await wall.send(intent(epoch, PLAYER, "key_off", {}, request="again"))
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
        await wall.send(intent(epoch, PLAYER, "key_off", {}, request="late"))
        assert statuses(wall) == ["rejected"]


@async_test
async def test_each_step_is_one_call_and_the_next_does_not_wait_for_a_reading() -> None:
    async with tv() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        for turn, name in enumerate(("key_louder", "key_louder", "key_louder", "key_quieter")):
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
        await wall.send(intent(epoch, PLAYER, "key_louder", {}))
        await h.clock.advance(4)
        assert statuses(wall) == []
        await h.clock.advance(2)
        assert statuses(wall) == ["error"]


@async_test
async def test_a_tv_on_an_hdmi_input_takes_play_or_pause_as_one_key() -> None:
    for state in ("playing", "paused", "idle", "buffering", "off"):
        assert not action(PLAYER, "key_toggle").admits({}, reading(PLAYER, state, BAR)), "there Play and Pause are two commands"
    without = compiled(device_grants=[device_grant(PLAYER, ["volume", "play"])]).policy.actions
    assert f"{item_key(ROOM, PLAYER)}.key_off" in without and f"{item_key(ROOM, PLAYER)}.key_toggle" not in without
    async with tv() as h:
        wall = await h.display(view=ROOM)
        epoch = of_type(wall.drain(), "snapshot")[-1]["epoch"]
        await wall.send(intent(epoch, PLAYER, "key_toggle", {}))
        await h.clock.advance(0)
        assert statuses(wall) == ["accepted", "confirmed"]
        assert [call["service"] for call in h.ha.service_calls] == ["media_play_pause"]
