"""Explicitly granted room level actions over the connected binding, test-only (OP1318).

Test support, not runtime: this module lives under ``tests/``, nothing in
``panel_gateway`` imports it, and the image never copies ``tests/``. It proves the
level contract offline, against the real gateway, with synthetic entities only.

``compile_levels(binding, grants)`` validates ``binding`` with the unchanged
``connected.load_policy`` and then adds one ``<key>.level`` action, args exactly
``{"percent": int 0..100}``, to each granted room item. The views, the plain model
projection and the single ``everyday`` profile (which holds exactly the granted
action IDs) are otherwise unchanged. ``load_policy`` alone still grants nothing.

``grants`` follows ``room_power``: a list of plain dicts, each exactly
``{"view", "key", "entity"}`` with string values, where ``view`` is a ``rooms/<slug>``
view, ``key`` is ``item_<24 lower hex>`` for that view and entity, ``entity`` is the
entity the binding holds for that key, and the item is ``light/lights`` or
``fan/fans``. The entity must also be synthetic (``<domain>.synthetic_...``): the
data-carrying calls below exist only for synthetic targets. Anything else, including
a duplicate, raises ``PolicyError`` with a fixed reason that never echoes an input.

Level, as a display would show it (``display_percent``):

* known ``off``: 0, whatever brightness or percentage HA still retains;
* ``on`` light: ``Math.round(brightness * 100 / 255)``, at least 1, from an integer
  brightness 1..255;
* ``on`` fan: an integer percentage 1..100;
* anything else (no reading, 0 while on, out of range, a bool or float, any other
  state): unavailable, ``None``. Unavailable never admits a command.

Each action resolves exactly:

* ``percent == 0``: ``<domain>.turn_off``, no data;
* light ``percent > 0``: ``light.turn_on`` with ``brightness = Math.round(percent * 255 / 100)``;
* fan ``percent > 0``: ``fan.set_percentage`` with ``percentage = percent``.

Each allowed call is its own declared ``LevelCall`` (101 per item), so the allowlist
is exact and nothing a display sends is forwarded. Intake and dispatch both refuse
unless HA's latest raw state is ``on`` or ``off`` and the cached level is known and
differs from the target: no action for no change. Confirmation needs an observation
correlated by the call's own context (``require_context``) whose own event reports
the requested level: ``off`` for 0, otherwise ``on`` with a brightness or percentage
that displays as the requested percent. The cache never confirms.

Blocked, and why:

* Runtime ``ServiceCall`` carries data only for ``media_player.volume_set``; brightness
  and percentage need ``LevelCall``, a test-only subclass. A runtime level action
  needs a reviewed runtime change.
* A level change reserves its target across sessions of one gateway until
  confirmation or failure. Disconnect releases the reservation. This cannot
  serialize independent gateway processes or external controllers.
* A light that quantises brightness can report a value displaying as another percent;
  that confirms ``error``, never a false ``confirmed``.
* Nothing here proves a physical device supports dimming or speed steps.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import PROFILE_ID, ConnectedFeature, load_policy
from panel_gateway.policy import (
    ActionSpec,
    ArgKind,
    Policy,
    PolicyError,
    Profile,
    ServiceCall,
)
from panel_gateway.room_power import ROOM_VIEW_IDS, _grant

ACTION_SUFFIX = ".level"
ELIGIBLE = frozenset({("light", "lights"), ("fan", "fans")})
_SYNTHETIC = re.compile(r"^(light|fan)\.synthetic_[a-z0-9_]+$")
_ARGS: Mapping[str, ArgKind] = MappingProxyType({"percent": "percent"})
_DATA_KEY = {("light", "turn_on"): ("brightness", 255), ("fan", "set_percentage"): ("percentage", 100)}

__all__ = ["ACTION_SUFFIX", "ELIGIBLE", "ROOM_VIEW_IDS", "LevelCall", "compile_levels", "display_percent"]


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
    """A test-only service call with one bounded level, only for synthetic lights and fans."""

    level: int | None = None

    @property
    def well_formed(self) -> bool:
        if self.volume_level is not None or not _SYNTHETIC.fullmatch(self.entity_id):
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


def _level_call(domain: str, entity: str, percent: int) -> LevelCall:
    if percent == 0:
        return LevelCall(domain, "turn_off", entity)
    if domain == "light":
        return LevelCall("light", "turn_on", entity, level=percent_to_brightness(percent))
    return LevelCall("fan", "set_percentage", entity, level=percent)


def _level_action(key: str, entity: str, kind: str) -> ActionSpec:
    calls = {p: _level_call(kind, entity, p) for p in range(101)}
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
        if not _SYNTHETIC.fullmatch(entity):
            raise PolicyError("grant_entity")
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
