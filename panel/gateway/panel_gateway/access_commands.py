"""Compile explicit entry grants for the existing door and garage views.

Only a fresh endpoint permits its opposite. The optional Stop needs motion.
No toggles, service data, PINs, retries, sensor actions, or access to
general-purpose window coverings.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import PROFILE_ID, ConnectedFeature, load_policy
from panel_gateway.policy import ActionSpec, Policy, PolicyError, Profile, ServiceCall
from panel_gateway.room_power import item_key

_ALLOWED = {
    ("home", "locks", "lock"),
    ("rooms/entrance", "doors", "lock"),
    ("rooms/driveway-garage", "doors", "lock"),
    ("home", "garage", "cover"),
    ("rooms/driveway-garage", "covers", "cover"),
}


def _action(
    item: ConnectedFeature, suffix: str, service: str, initial: tuple[str, ...], result: tuple[str, ...],
) -> ActionSpec:
    call = ServiceCall(item.kind, service, item.entity)

    def admit(_: Mapping[str, Any], value: Any) -> bool:
        return isinstance(value, dict) and value.get("state") in initial and (
            item.kind == "lock" or value.get("attributes", {}).get("device_class") == "garage"
        )

    def confirm(_: Mapping[str, Any], value: Any) -> bool:
        # Motion is not proof of arrival. Never retry when HA only reports
        # an intermediate state before the confirmation window closes.
        return isinstance(value, dict) and value.get("state") in result

    return ActionSpec(
        action_id=f"{item.key}.{suffix}",
        feature=item.key,
        args=MappingProxyType({}),
        resolve=lambda _: call,
        confirm=confirm,
        allowed_calls=frozenset({call}),
        eligible=lambda _, state: state in initial,
        require_context=True,
        confirm_state=True,
        confirm_timeout=10.0 if item.kind == "lock" else 30.0,
        admit=admit,
        reserve_target=True,
    )


def compile_entry_commands(binding: object, entry_grants: object, *, garage_stop: bool = False) -> Policy:
    """Build the exact, independent door action set for composition at startup."""
    base = load_policy(binding)
    if type(entry_grants) is not list:
        raise PolicyError("entry_shape")
    features = dict(base.features)
    actions: set[str] = set()
    for raw in entry_grants:
        if type(raw) is not dict or set(raw) != {"view", "key", "entity"}:
            raise PolicyError("entry_shape")
        view, key, entity = raw["view"], raw["key"], raw["entity"]
        if any(type(value) is not str for value in (view, key, entity)):
            raise PolicyError("entry_shape")
        item = features.get(key)
        if (
            not isinstance(item, ConnectedFeature)
            or (view, item.group, item.kind) not in _ALLOWED
            or item.entity != entity
            or key != item_key(view, entity)
            or key not in base.views[view].features
            or item.entities != frozenset({entity})
            or item.actions
            or sum(entity in features[k].entities for k in base.views[view].features) != 1
        ):
            raise PolicyError("entry_target")
        choices: tuple[ActionSpec, ...]
        if item.kind == "lock":
            choices = (
                _action(item, "lock", "lock", ("unlocked",), ("locked",)),
                _action(item, "unlock", "unlock", ("locked",), ("unlocked",)),
            )
        else:
            if "device_class" not in item.attributes:
                raise PolicyError("entry_class")
            choices = (
                _action(item, "open_door", "open_cover", ("closed",), ("open",)),
                _action(item, "close_door", "close_cover", ("open",), ("closed",)),
            )
            if garage_stop is True:
                choices += (_action(item, "stop_door", "stop_cover", ("opening", "closing"), ("open", "closed")),)
        features[key] = replace(item, actions=choices)
        actions.update(a.action_id for a in choices)
    profile = Profile(PROFILE_ID, base.profiles[PROFILE_ID].views, frozenset(actions))
    return Policy(MappingProxyType(features), base.views, MappingProxyType({PROFILE_ID: profile}))
