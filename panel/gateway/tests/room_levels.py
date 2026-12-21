"""Synthetic-only OP1318 adapter over the shared exact room-level action guards.

This module remains test support. Non-synthetic grants and calls are refused here;
the production read-only policy and LAN image do not import either compiler.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from types import MappingProxyType

from panel_gateway.connected import PROFILE_ID, ConnectedFeature, load_policy
from panel_gateway.policy import Policy, PolicyError, Profile
from panel_gateway.room_levels import (
    ACTION_SUFFIX as ACTION_SUFFIX,
    ELIGIBLE as ELIGIBLE,
    LevelCall as _LevelCall,
    _level_action,
    brightness_to_percent as brightness_to_percent,
    display_percent as display_percent,
    percent_to_brightness as percent_to_brightness,
)
from panel_gateway.room_power import ROOM_VIEW_IDS as ROOM_VIEW_IDS, _grant

_SYNTHETIC = re.compile(r"^(light|fan)\.synthetic_[a-z0-9_]+$")

__all__ = ["ACTION_SUFFIX", "ELIGIBLE", "ROOM_VIEW_IDS", "LevelCall", "compile_levels", "display_percent"]


@dataclass(frozen=True)
class LevelCall(_LevelCall):
    """The shared bounded call restricted to synthetic test entities."""

    @property
    def well_formed(self) -> bool:
        return super().well_formed and _SYNTHETIC.fullmatch(self.entity_id) is not None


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
        action = _level_action(key, entity, feature.kind, LevelCall)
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
