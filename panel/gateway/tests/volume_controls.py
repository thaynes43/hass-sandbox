"""Offline-only two-speaker volume policy for gateway tests (OP1228).

Test support, not production: built from the real ``panel_gateway.policy`` types and
two fixed synthetic players that exist only in the in-process mock HA. Nothing outside
``tests`` imports it, and no connected binding declares a volume action.

Model (a key is absent unless its player reports one of the four shown states; ``volume``
is absent unless HA reports a numeric ``volume_level`` in 0.0..1.0, never a bool)::

    {"kitchen": {"state": "playing" | "paused" | "idle" | "buffering", "volume": 0..100},
     "den": {...}}

``volume`` is ``round(volume_level * 100)``.

Actions (each resolves to exactly one declared ``volume_set`` on its own player)::

    kitchen.volume {"from": int, "level": int}  media_player.volume_set  media_player.synthetic_kitchen
    den.volume     {"from": int, "level": int}  media_player.volume_set  media_player.synthetic_den

HA receives ``service_data == {"volume_level": level / 100}`` and nothing else. Both
args are whole percents 0..100 (booleans refused). At intake and again just before
dispatch, ``from`` must equal the player's latest shown volume, the player must be
``playing``, ``paused`` or ``idle`` (not ``buffering``, unavailable or missing a
volume), and ``level`` must be ``from`` plus or minus 5, clipped to 0..100, and differ
from it. A command confirms only on a post-dispatch observation of its own player on
the same HA connection, carrying the call's non-empty context, a settled state and a
``volume_level`` reported by that observation itself that rounds to ``level``.

Views: ``rooms/kitchen`` shows and controls both players; ``home`` shows neither.
Profiles: ``everyday`` may use every view and action; ``readonly`` sees ``home`` only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from panel_gateway.policy import (
    ActionSpec,
    Attributes,
    FeatureSpec,
    Policy,
    Profile,
    ServiceCall,
    ViewSpec,
)

KITCHEN_PLAYER = "media_player.synthetic_kitchen"
DEN_PLAYER = "media_player.synthetic_den"
PLAYERS = {"kitchen": KITCHEN_PLAYER, "den": DEN_PLAYER}
VOLUME_ENTITIES = frozenset(PLAYERS.values())

VOLUME_VIEW = "rooms/kitchen"
READ_ONLY_VIEW = "home"

VOLUME_ATTRIBUTE = "volume_level"
SHOWN_STATES = frozenset({"playing", "paused", "idle", "buffering"})
SETTLED_STATES = frozenset({"playing", "paused", "idle"})
ACTION_IDS = ("kitchen.volume", "den.volume")
STEP = 5
LEVELS = range(101)


def allowed_levels(volume: int) -> frozenset[int]:
    """The levels one step from ``volume``, clipped to 0..100, excluding ``volume`` itself."""
    return frozenset({min(100, volume + STEP), max(0, volume - STEP)} - {volume})


def volume_call(entity_id: str, level: int) -> ServiceCall:
    return ServiceCall("media_player", "volume_set", entity_id, volume_level=level / 100)


def volume_states(**overrides: str) -> dict[str, str]:
    """Initial synthetic HA states: kitchen paused, den playing. Keywords are model keys."""
    states = {KITCHEN_PLAYER: "paused", DEN_PLAYER: "playing"}
    for key, state in overrides.items():
        states[PLAYERS[key]] = state
    return states


def volume_attributes(**overrides: object) -> dict[str, dict[str, object]]:
    """Initial synthetic HA attributes: kitchen 0.35, den 0.45. ``None`` omits the attribute."""
    levels: dict[str, object] = {"kitchen": 0.35, "den": 0.45, **overrides}
    return {PLAYERS[key]: {} if level is None else {VOLUME_ATTRIBUTE: level} for key, level in levels.items()}


def percent(value: object) -> int | None:
    """A reported ``volume_level`` as a whole percent, or ``None`` if it is not a usable level."""
    if type(value) not in (int, float):
        return None
    assert isinstance(value, (int, float))
    if not math.isfinite(value) or not 0 <= value <= 1:
        return None
    return round(value * 100)


@dataclass(frozen=True)
class VolumeFeature(FeatureSpec):
    """A player's state and, when HA reports one, its volume as a whole percent."""

    entity: str = ""

    def value(self, states: Mapping[str, str], attributes: Attributes | None = None) -> dict[str, Any] | None:
        state = states.get(self.entity)
        if state not in SHOWN_STATES:
            return None
        out: dict[str, Any] = {"state": state}
        volume = percent((attributes or {}).get(self.entity, {}).get(VOLUME_ATTRIBUTE))
        if volume is not None:
            out["volume"] = volume
        return out


def _admit(args: Mapping[str, Any], value: Any) -> bool:
    if not isinstance(value, dict) or value.get("state") not in SETTLED_STATES or "volume" not in value:
        return False
    return bool(args["from"] == value["volume"] and args["level"] in allowed_levels(value["volume"]))


def _confirm(args: Mapping[str, Any], value: Any) -> bool:
    return bool(isinstance(value, dict) and value.get("state") in SETTLED_STATES and value.get("volume") == args["level"])


def _player_feature(key: str, entity_id: str) -> VolumeFeature:
    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return volume_call(entity_id, args["level"])

    action = ActionSpec(
        action_id=f"{key}.volume",
        feature=key,
        args={"from": "percent", "level": "percent"},
        resolve=resolve,
        confirm=_confirm,
        allowed_calls=frozenset(volume_call(entity_id, level) for level in LEVELS),
        require_context=True,
        admit=_admit,
        confirm_attributes=frozenset({VOLUME_ATTRIBUTE}),
    )
    return VolumeFeature(
        key=key,
        entities=frozenset({entity_id}),
        project=lambda _states: None,  # unused: ``value`` reads states and attributes itself
        actions=(action,),
        attributes=frozenset({VOLUME_ATTRIBUTE}),
        entity=entity_id,
    )


def volume_policy() -> Policy:
    """The offline volume policy. Profile IDs match ``tests.harness.make_config``."""
    features = {key: _player_feature(key, entity) for key, entity in PLAYERS.items()}
    views = {
        READ_ONLY_VIEW: ViewSpec(READ_ONLY_VIEW, ()),
        VOLUME_VIEW: ViewSpec(VOLUME_VIEW, tuple(PLAYERS)),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset(ACTION_IDS)),
        "readonly": Profile("readonly", frozenset({READ_ONLY_VIEW})),
    }
    return Policy(features=features, views=views, profiles=profiles)
