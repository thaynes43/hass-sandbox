"""What a room's TV can do beyond play, pause and a volume in percent (``PANEL_ROOM_DETAILS``).

Part of ``room_details``: the same switch, the same rule. A player's own ``volume`` grant adds
these, and only what the player reports about itself is offered and sent:

- ``off``, for one that can be switched off. None of the TVs here can be switched on again by HA.
- ``louder`` and ``quieter``, one step at a time, for one that takes no level: a TV that plays
  through a sound bar. HA refuses a level for it, so ``volume`` is refused here as well.
- ``toggle``, Play or Pause for a TV that says only that it is ``on``, as it does for an HDMI
  input. This one also needs the ``play`` and ``pause`` grants.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import replace
from typing import Any

from panel_gateway.connected import ConnectedFeature
from panel_gateway.device_controls import _SETTLED_PLAYER, _attribute, _number
from panel_gateway.policy import ActionSpec
from panel_gateway.room_details import (
    DetailCall,
    Details,
    Reported,
    _action,
    _features,
    _reads,
    speaker_details,
)

# HA feature bits.
_VOLUME_SET, _TURN_OFF, _VOLUME_STEP, _PLAY_PAUSE = 4, 256, 1024, 1 | 16384
# Neither a step nor Off depends on a settled reading.
_RUNNING = _SETTLED_PLAYER | {"buffering"}


def player_details(reported: Reported) -> Details:
    bits = _features(reported)
    found = speaker_details(reported)
    if bits & _TURN_OFF:
        found["off"] = True
    if bits & _VOLUME_STEP and not bits & _VOLUME_SET:
        found["steps"] = True
    if bits & _PLAY_PAUSE == _PLAY_PAUSE:
        found["toggle"] = True
    return found


def _off(feature: ConnectedFeature) -> ActionSpec:
    return _action(
        feature, "off", {}, {(): DetailCall("media_player", "turn_off", feature.entity)}, _RUNNING, frozenset(),
        lambda _args, value: _reads(value, "off") is True,
        # HA loses a TV that is off, and may say only that.
        lambda _args, _before, state, _reported: state in ("off", "standby", "unavailable"),
        5.0,
    )


def _taken(feature: ConnectedFeature, name: str, service: str, states: frozenset[str], admit: Callable[[Any], bool]) -> ActionSpec:
    """A key whose effect the TV may never report: a sound bar turns the step into sound, and an HDMI
    device plays. Only that HA and the TV took it can be known, and the next press waits for no more."""
    return replace(_action(
        feature, name, {}, {(): DetailCall("media_player", service, feature.entity)}, states, frozenset(),
        lambda _args, value: admit(value), lambda _args, _before, _state, _reported: False,
    ), settled=lambda _value: True)


def _step(feature: ConnectedFeature, name: str, service: str, end: int) -> ActionSpec:
    return _taken(
        feature, name, service, _RUNNING,
        lambda value: _reads(value, "steps") is True and _number(_attribute(value, "volume_level")) != end,
    )


def _level(action: ActionSpec) -> ActionSpec:
    return replace(action, admit=lambda args, value: _reads(value, "steps") is not True and action.admits(args, value))


def with_player(feature: ConnectedFeature, granted: Collection[str]) -> tuple[ConnectedFeature, list[ActionSpec]]:
    """``feature`` with its level kept from a player that takes none, and the added commands."""
    level = feature.key + ".volume"
    actions = tuple(_level(action) if action.action_id == level else action for action in feature.actions)
    added = [_off(feature), _step(feature, "louder", "volume_up", 1), _step(feature, "quieter", "volume_down", 0)]
    if "play" in granted and "pause" in granted:
        added.append(_taken(feature, "toggle", "media_play_pause", frozenset({"on"}), lambda value: _reads(value, "toggle") is True))
    return replace(feature, actions=actions), added
