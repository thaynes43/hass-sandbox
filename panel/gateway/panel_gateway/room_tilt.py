"""The keys of one shade: Tilt Open, Tilt Close and three positions (``PANEL_ROOM_DETAILS``).

Part of ``room_details``: the same switch, and the same two grants as ``position`` and ``tilt``.
The tilt keys are the original's, with the services it sends. The shade's own driver knows how far
its slats turn, and a shade that is up comes down first, as it does for the original and for the
"Tilt Open" of a whole group. That is why they are commands of their own: a slide to a percentage
says nothing of coming down, so ``tilt`` stays refused there. The tile says so while it happens.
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
    _features,
    _key_action,
    _reads,
    _whole,
    shade_details,
)
from panel_gateway.room_keys import key, row

_TILTS = 16 | 32  # HA feature bits: open_tilt and close_tilt
_PLACES = (25, 50, 75)


def tilt_details(reported: Reported) -> Details:
    found = shade_details(reported)
    position, tilt = found.get("position"), found.get("tilt")
    # On its way a shade still reports the tilt and passes the place it had, so any key is a change.
    moving = reported.get("state") in _MOVING
    rows = []
    if tilt is not None and _features(reported) & _TILTS == _TILTS:
        raised = position is not None and position > 0
        # A tilt above 0 shows that a shade turns its slats where it stands.
        tell = "Coming down to tilt…" if raised and tilt == 0 and not moving else ""
        # An open shade says 98 to 100. HA reports no change for one that is told again, so nothing would confirm it.
        rows += row([
            key("key_tilt_open", "Tilt Open", draw="slats", ready=moving or tilt < 98, tell=tell),
            key("key_tilt_close", "Tilt Close", draw="shut", ready=moving or raised or tilt > 2, tell=tell),
        ], tile=True)
    if position is not None:
        here = next((str(place) for place in _PLACES if abs(place - position) <= 1 and not moving), None)
        rows += row([key(str(place), f"{place}%", given={"percent": place}) for place in _PLACES], op="position", now=here)
    return {**found, "keys": rows} if rows else found


def _tilt(feature: ConnectedFeature, name: str, service: str) -> ActionSpec:
    def confirm(_args: Mapping[str, Any], before: Any, state: str | None, reported: Reported) -> bool:
        tilt = _whole(reported.get("current_tilt_position"), 0, 100)
        return state in _MOVING or state == "closed" or (tilt is not None and tilt != _reads(before, "tilt"))

    def arrived(_args: Mapping[str, Any], state: str | None, known: Reported) -> bool:
        # Down, and the slats where the key sends them. The tilt alone proves nothing: a raised shade
        # still reports the one it had while it was down.
        tilt = _whole(known.get("current_tilt_position"), 0, 100)
        if tilt is None or state in _MOVING or known.get("current_position") not in (0, None):
            return False
        return tilt >= 98 if name == "key_tilt_open" else tilt <= 2

    return _key_action(
        feature, name, {(): DetailCall("cover", service, feature.entity)}, confirm,
        reads=frozenset({"current_tilt_position", "current_position"}), timeout=25.0, arrived=arrived,
    )


def tilt_keys(feature: ConnectedFeature) -> list[ActionSpec]:
    return [_tilt(feature, "key_tilt_open", "open_cover_tilt"), _tilt(feature, "key_tilt_close", "close_cover_tilt")]
