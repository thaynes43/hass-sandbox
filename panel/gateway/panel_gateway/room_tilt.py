"""Tilt Open and Tilt Close for one shade (``PANEL_ROOM_DETAILS``).

Part of ``room_details``: the same switch, and the same two grants as ``position`` and ``tilt``.
These are the original's keys, with the services it sends. The shade's own driver knows how far
its slats turn, and a shade that is up comes down first, as it does for the original and for the
"Tilt Open" of a whole group. That is why they are commands of their own: a slide to a percentage
says nothing of coming down, so ``tilt`` stays refused there.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from panel_gateway.connected import ConnectedFeature
from panel_gateway.policy import ActionSpec
from panel_gateway.room_details import (
    _MOVING,
    DetailCall,
    Details,
    Reported,
    _action,
    _features,
    _reads,
    _state,
    _whole,
    shade_details,
)

_TILTS = 16 | 32  # HA feature bits: open_tilt and close_tilt


def tilt_details(reported: Reported) -> Details:
    found = shade_details(reported)
    if "tilt" in found and _features(reported) & _TILTS == _TILTS:
        found["tilting"] = True
    return found


def _key(feature: ConnectedFeature, name: str, service: str, end: int) -> ActionSpec:
    def admit(_args: Mapping[str, Any], value: Any) -> bool:
        # An open shade says 98 to 100. HA reports no change for one that is told again, so nothing
        # would confirm it. On its way a shade still reports the tilt it had, which proves nothing.
        tilt = _reads(value, "tilt")
        return _reads(value, "tilting") is True and type(tilt) is int and (_state(value) in _MOVING or abs(tilt - end) > 2)

    def confirm(_args: Mapping[str, Any], before: Any, state: str | None, reported: Reported) -> bool:
        tilt = _whole(reported.get("current_tilt_position"), 0, 100)
        return state in _MOVING or state == "closed" or (tilt is not None and tilt != _reads(before, "tilt"))

    return _action(
        feature, name, {}, {(): DetailCall("cover", service, feature.entity)},
        frozenset({"open", "closed", "opening", "closing"}), frozenset({"current_tilt_position"}), admit, confirm, 25.0,
    )


def tilt_keys(feature: ConnectedFeature) -> list[ActionSpec]:
    return [_key(feature, "tilt_open", "open_cover_tilt", 100), _key(feature, "tilt_close", "close_cover_tilt", 0)]
