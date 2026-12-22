"""Explicit room light/fan level grants and composed power/level policy (OP1344).

The private LAN compiler reuses this source only for explicit address and
capability grants. The connected loader remains read-only and grants no actions.

``compile_levels(binding, grants)`` adds only explicitly granted ``<key>.level``
actions, with exactly ``{"percent": int 0..100}``. ``compile_room_devices(binding,
power_grants, level_grants)`` composes that with explicitly granted ``<key>.set``
actions, with exactly ``{"on": bool}``, for light/lights and fan/fans items only.
Each grant is the existing exact ``{view, key, entity}`` contract. Neither grant
implies the other. Keys bind one room view and the complete entity ID, and every
allowed service call has that one fixed entity. No wildcard or client target is
accepted.

Levels retain the OP1318 contract: off is 0; on lights need integer brightness
1..255; on fans need integer percentage 1..100. Missing, unknown, malformed or
unchanged readings refuse at intake and dispatch. Zero turns off without data;
positive levels use fixed light brightness or fan percentage payloads. Confirmation
requires the call's HA context and the requested reading from that event itself.
The gateway rejects stale epochs and disconnected or unavailable sessions.

Both actions in the composed policy reserve the exact entity across sessions of
one gateway until confirmation or failure. This cannot serialize independent
gateway processes or other HA controllers. Grants prove authority, not physical
support for dimming, fan speed steps or a particular integration's HA context.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import (
    _ENTITY_ID,
    MAX_ENTITY_LEN,
    PROFILE_ID,
    ConnectedFeature,
    load_policy,
)
from panel_gateway.policy import (
    ActionSpec,
    ArgKind,
    Policy,
    PolicyError,
    Profile,
    ServiceCall,
)
from panel_gateway.room_power import ROOM_VIEW_IDS, _grant, compile_power

ACTION_SUFFIX = ".level"
ELIGIBLE = frozenset({("light", "lights"), ("fan", "fans")})
_ARGS: Mapping[str, ArgKind] = MappingProxyType({"percent": "percent"})
_DATA_KEY = {("light", "turn_on"): ("brightness", 255), ("fan", "set_percentage"): ("percentage", 100)}

__all__ = ["ACTION_SUFFIX", "ELIGIBLE", "ROOM_VIEW_IDS", "LevelCall", "compile_levels", "compile_room_devices", "display_percent"]


def _int_in(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def brightness_to_percent(brightness: int) -> int:
    """``Math.round(brightness * 100 / 255)`` in exact integer arithmetic, at least 1."""
    return max(1, (200 * brightness + 255) // 510)


def percent_to_brightness(percent: int) -> int:
    """``Math.round(percent * 255 / 100)`` in exact integer arithmetic."""
    return (510 * percent + 100) // 200


@dataclass(frozen=True)
class LevelCall(ServiceCall):
    """One exact light/fan call with a bounded brightness or percentage."""

    level: int | None = None

    @property
    def well_formed(self) -> bool:
        if (
            self.volume_level is not None
            or type(self.entity_id) is not str
            or len(self.entity_id) > MAX_ENTITY_LEN
            or not _ENTITY_ID.fullmatch(self.entity_id)
            or type(self.domain) is not str
            or self.domain not in {"light", "fan"}
            or type(self.service) is not str
        ):
            return False
        if self.entity_id.split(".", 1)[0] != self.domain:
            return False
        if self.service == "turn_off":
            return self.level is None
        spec = _DATA_KEY.get((self.domain, self.service))
        return spec is not None and _int_in(self.level, 1, spec[1])

    def service_data(self) -> dict[str, int] | None:  # type: ignore[override]
        if self.level is None:
            return None
        return {_DATA_KEY[(self.domain, self.service)][0]: self.level}


def display_percent(kind: str, value: object) -> int | None:
    """The level a display shows for a projected item value, or ``None`` (unavailable)."""
    if not isinstance(value, dict):
        return None
    state = value.get("state")
    if state == "off":
        return 0
    if state != "on":
        return None
    attrs = value.get("attributes")
    attrs = attrs if isinstance(attrs, dict) else {}
    if kind == "light":
        brightness = attrs.get("brightness")
        return brightness_to_percent(brightness) if type(brightness) is int and 1 <= brightness <= 255 else None
    if kind == "fan":
        percentage = attrs.get("percentage")
        return percentage if type(percentage) is int and 1 <= percentage <= 100 else None
    return None


def _level_call(
    domain: str, entity: str, percent: int, call_type: type[LevelCall] = LevelCall,
) -> LevelCall:
    if percent == 0:
        return call_type(domain, "turn_off", entity)
    if domain == "light":
        return call_type("light", "turn_on", entity, level=percent_to_brightness(percent))
    return call_type("fan", "set_percentage", entity, level=percent)


def _level_action(
    key: str, entity: str, kind: str, call_type: type[LevelCall] = LevelCall,
) -> ActionSpec:
    calls = {p: _level_call(kind, entity, p, call_type) for p in range(101)}
    attribute = "brightness" if kind == "light" else "percentage"

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return calls[args["percent"]]

    def eligible(args: Mapping[str, Any], state: str) -> bool:
        return state in ("on", "off")

    def admit(args: Mapping[str, Any], value: Any) -> bool:
        current = display_percent(kind, value)
        return current is not None and current != args["percent"]  # no action for no change

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(display_percent(kind, value) == args["percent"])

    return ActionSpec(
        action_id=key + ACTION_SUFFIX,
        feature=key,
        args=_ARGS,
        resolve=resolve,
        confirm=confirm,
        allowed_calls=frozenset(calls.values()),
        eligible=eligible,
        require_context=True,
        reserve_target=True,
        admit=admit,
        confirm_attributes=frozenset({attribute}),
    )


def compile_levels(binding: object, grants: object) -> Policy:
    """The connected policy for ``binding`` with exactly the granted room level actions."""
    base = load_policy(binding)
    if type(grants) is not list:
        raise PolicyError("grant_shape")
    features = dict(base.features)
    granted: list[str] = []
    for raw in grants:
        view, key, entity = _grant(raw)
        if key in granted:
            raise PolicyError("grant_duplicate")
        if key not in base.views[view].features:
            raise PolicyError("grant_unbound")
        feature = features[key]
        if not isinstance(feature, ConnectedFeature) or feature.entity != entity:
            raise PolicyError("grant_entity")
        if feature.entities != frozenset({entity}) or feature.actions:
            raise PolicyError("grant_entity")
        if (feature.kind, feature.group) not in ELIGIBLE:
            raise PolicyError("grant_kind")
        action = _level_action(key, entity, feature.kind)
        if not action.confirm_attributes <= feature.attributes:
            raise PolicyError("grant_kind")  # the binding does not expose the level reading
        features[key] = replace(feature, actions=(action,))
        granted.append(key)
    everyday = base.profiles[PROFILE_ID]
    profile = Profile(PROFILE_ID, everyday.views, frozenset(k + ACTION_SUFFIX for k in granted))
    policy = Policy(
        features=MappingProxyType(features),
        views=MappingProxyType(dict(base.views)),
        profiles=MappingProxyType({PROFILE_ID: profile}),
    )
    object.__setattr__(policy, "actions", MappingProxyType(dict(policy.actions)))
    return policy


def compile_room_devices(binding: object, power_grants: object, level_grants: object) -> Policy:
    """Compose independent exact light/fan grants; reserve power and levels together."""
    power = compile_power(binding, power_grants)
    levels = compile_levels(binding, level_grants)
    features = dict(power.features)
    for key, feature in power.features.items():
        if feature.actions and (
            not isinstance(feature, ConnectedFeature) or (feature.kind, feature.group) not in ELIGIBLE
        ):
            raise PolicyError("grant_kind")
        actions = tuple(replace(action, reserve_target=True) for action in feature.actions)
        actions += levels.features[key].actions
        if actions:
            features[key] = replace(feature, actions=actions)
    everyday = power.profiles[PROFILE_ID]
    profile = Profile(PROFILE_ID, everyday.views, everyday.actions | levels.profiles[PROFILE_ID].actions)
    policy = Policy(
        features=MappingProxyType(features),
        views=MappingProxyType(dict(power.views)),
        profiles=MappingProxyType({PROFILE_ID: profile}),
    )
    object.__setattr__(policy, "actions", MappingProxyType(dict(policy.actions)))
    return policy
