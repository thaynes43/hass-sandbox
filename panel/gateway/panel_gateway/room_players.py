"""The keys of a room's speaker or TV (``PANEL_ROOM_DETAILS``).

Part of ``room_details``: the same switch, the same rule. A player's own ``volume`` grant adds these, and
only what the player reports about itself is offered and sent:

- the track before and after, and mute
- off, for one that can be switched off. None of the TVs here can be switched on again by HA.
- louder and quieter, one step at a time, for one that takes no level: a TV that plays through a sound
  bar. HA refuses a level for it, so ``volume`` is refused here as well.
- play or pause as one key, for a TV that says only that it is ``on``, as it does for an HDMI input. This
  one also needs the ``play`` and ``pause`` grants.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from typing import Any

from panel_gateway.connected import ConnectedFeature
from panel_gateway.device_controls import _SETTLED_PLAYER, _number
from panel_gateway.policy import ActionSpec
from panel_gateway.room_details import (
    DetailCall,
    Details,
    Reported,
    _features,
    _key_action,
    _reads,
)
from panel_gateway.room_keys import key, row
from panel_gateway.room_picks import (
    order_actions,
    order_keys,
    source_action,
    source_row,
)

# HA feature bits.
_VOLUME_SET, _MUTE, _PREVIOUS, _NEXT, _TURN_OFF, _VOLUME_STEP, _PLAY_PAUSE = 4, 8, 16, 32, 256, 1024, 1 | 16384
# Neither a step nor Off depends on a settled reading.
_RUNNING = _SETTLED_PLAYER | {"buffering"}
_TRACK = frozenset({"media_title", "media_content_id", "media_position"})


def player_details(reported: Reported) -> Details:
    bits, state = _features(reported), reported.get("state")
    muted, level = reported.get("is_volume_muted"), _number(reported.get("volume_level"))
    steps = bool(bits & _VOLUME_STEP) and not bits & _VOLUME_SET
    # The middle one follows the player, and is there also while it has nothing to play or to pause.
    if state == "on" and bits & _PLAY_PAUSE == _PLAY_PAUSE:
        middle = key("key_toggle", "Play or pause", draw="toggle")
    elif state in ("playing", "buffering"):
        middle = key("pause", "Pause", draw="pause", ready=state == "playing")
    else:
        middle = key("play", "Play", draw="play", ready=state in ("paused", "idle"))
    track = state in ("playing", "paused")
    before = [key("key_previous", "Previous", draw="previous", ready=track)] if bits & _PREVIOUS else []
    after = [key("key_next", "Next", draw="next", ready=track)] if bits & _NEXT else []
    mute = [key(
        "key_mute", "Mute", draw="silent", given={"on": not muted}, on=muted, ready=state in _SETTLED_PLAYER,
    )] if bits & _MUTE and type(muted) is bool else []
    shuffle, repeat = order_keys(reported, state in _SETTLED_PLAYER)
    off = [key("key_off", "Turn off", draw="power", ready=state in _RUNNING)] if bits & _TURN_OFF else []
    # A speaker's tile has these four as well, as on the original's card. A TV's tile has its name and state.
    speaker = reported.get("device_class") != "tv" and bool(before or after or mute)
    rows = row([*before, middle, *after, *(mute if speaker else [])], tile=speaker)
    if steps:
        rows += row([
            key("key_quieter", "Quieter", draw="minus", ready=state in _RUNNING and level != 0), *([] if speaker else mute),
            key("key_louder", "Louder", draw="plus", ready=state in _RUNNING and level != 1),
        ], name=f"Volume {round(level * 100)}%" if level is not None and 0 <= level <= 1 else "Volume")
    rows += row([*([] if speaker or steps else mute), *shuffle, *repeat, *off])
    rows += source_row(reported, state in _RUNNING)
    return {"keys": rows, **({"muted": muted} if type(muted) is bool else {}), **({"steps": True} if steps else {})}


def _taken(feature: ConnectedFeature, name: str, service: str) -> ActionSpec:
    """A key whose effect the TV may never report: a sound bar turns the step into sound, and an HDMI
    device plays. Only that HA and the TV took it can be known, and the next press waits for no more."""
    return replace(
        _key_action(feature, name, {(): DetailCall("media_player", service, feature.entity)}, lambda _args, _before, _state, _reported: False),
        settled=lambda _value: True,
    )


def _skip(feature: ConnectedFeature, name: str, service: str) -> ActionSpec:
    return _key_action(
        feature, name, {(): DetailCall("media_player", service, feature.entity)},
        lambda _args, _before, _state, reported: bool(reported.keys() & _TRACK),  # another track, or this one from its start
        reads=_TRACK,
    )


def _level(action: ActionSpec) -> ActionSpec:
    def admit(args: Mapping[str, Any], value: Any) -> bool:
        return _reads(value, "steps") is not True and action.admits(args, value)

    return replace(action, admit=admit)


def with_player(feature: ConnectedFeature, granted: Collection[str]) -> tuple[ConnectedFeature, list[ActionSpec]]:
    """``feature`` with its level kept from a player that takes none, and the commands of its keys."""
    entity, level = feature.entity, feature.key + ".volume"
    actions = tuple(_level(action) if action.action_id == level else action for action in feature.actions)
    muted: Callable[[Mapping[str, Any], Any, str | None, Reported], bool] = (
        lambda args, _before, _state, reported: reported.get("is_volume_muted") is args["on"]
    )
    added = [
        _skip(feature, "key_next", "media_next_track"), _skip(feature, "key_previous", "media_previous_track"),
        _key_action(
            feature, "key_mute",
            {(on,): DetailCall("media_player", "volume_mute", entity, name="is_volume_muted", amount=on) for on in (False, True)},
            muted, args={"on": "bool"}, reads=frozenset({"is_volume_muted"}),
        ),
        # HA loses a TV that is off, and may say only that.
        _key_action(
            feature, "key_off", {(): DetailCall("media_player", "turn_off", entity)},
            lambda _args, _before, state, _reported: state in ("off", "standby", "unavailable"), timeout=5.0,
        ),
        _taken(feature, "key_louder", "volume_up"), _taken(feature, "key_quieter", "volume_down"),
        *order_actions(feature), source_action(feature),
    ]
    if "play" in granted and "pause" in granted:
        added.append(_taken(feature, "key_toggle", "media_play_pause"))
    return replace(feature, actions=actions), added
