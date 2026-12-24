"""Compile explicit entry grants for the existing door and garage views.

Only a fresh endpoint permits its opposite. The optional Stop needs motion. With it, a door
that stands half open may also be opened, and one on its way may be sent the other way.
A lock that jammed, does not say where it stands, or did not do what it was last
asked permits both Lock and Unlock. One that HA cannot reach permits neither: HA
drops a call to it without a word. A command that was held up on its way from the
display is refused, because that display may have said that the link was lost. No
toggles, service data, PINs, retries, sensor actions, or access to general-purpose
window coverings.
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

# A lock that may stand either way can be sent either way.
_UNSURE = ("jammed", "open", "unknown")


def _action(
    item: ConnectedFeature, suffix: str, service: str, initial: tuple[str, ...], result: tuple[str, ...],
    motion: str | None = None, also: tuple[str, ...] = (),
) -> ActionSpec:
    call = ServiceCall(item.kind, service, item.entity)
    lock = item.kind == "lock"

    def admit(_: Mapping[str, Any], value: Any) -> bool:
        if not isinstance(value, dict):
            return False
        if lock:
            # An unknown state is no reading, so the item has none and says so. Where the last
            # request failed, the lock may be asked for the state it reports as well.
            state = "unknown" if value.get("unknown") is True else value.get("state")
            return state in initial or (state in result and value.get("pending") == "error")
        # The second way comes from the item itself, so a display offers exactly what this permits.
        return (value.get("state") in initial or value.get("also") == suffix) and value.get("attributes", {}).get("device_class") == "garage"

    def confirm(_: Mapping[str, Any], value: Any) -> bool:
        # Motion is not proof of arrival. Never retry when HA only reports
        # an intermediate state before the confirmation window closes.
        return isinstance(value, dict) and value.get("state") in result

    def arrived(_args: Mapping[str, Any], state: str | None, attributes: Mapping[str, object]) -> bool:
        # HA calls a door that rests half way open as well.
        half = service == "open_cover" and attributes.get("current_position") not in (None, 100)
        return state in result and not half

    return ActionSpec(
        action_id=f"{item.key}.{suffix}",
        feature=item.key,
        args=MappingProxyType({}),
        resolve=lambda _: call,
        confirm=confirm,
        allowed_calls=frozenset({call}),
        # ``admit`` also knows whether the last request failed, and decides.
        eligible=lambda _, state: state in (*initial, *also) or (lock and state in result),
        require_context=True,
        confirm_state=True,
        confirm_timeout=10.0 if lock else 30.0,
        admit=admit,
        reserve_target=True,
        allow_unknown=lock,
        same_state=lock,
        timely=True,
        # A door reports its own way there. A lock reports only where it stands, and that can take
        # longer than HA keeps the context of the call.
        arrived=arrived if lock or motion else None,
        motion=motion,
        confirm_attributes=frozenset({"current_position"}) & item.attributes if motion else frozenset(),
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
                _action(item, "lock", "lock", ("unlocked", *_UNSURE), ("locked",)),
                _action(item, "unlock", "unlock", ("locked", *_UNSURE), ("unlocked",)),
            )
        else:
            if "device_class" not in item.attributes:
                raise PolicyError("entry_class")
            free = garage_stop is True
            choices = (
                _action(item, "open_door", "open_cover", ("closed",), ("open",), "opening", ("open", "closing") if free else ()),
                _action(item, "close_door", "close_cover", ("open",), ("closed",), "closing", ("opening",) if free else ()),
            )
            if free:
                choices += (_action(item, "stop_door", "stop_cover", ("opening", "closing"), ("open", "closed")),)
        features[key] = replace(item, actions=choices)
        actions.update(a.action_id for a in choices)
    profile = Profile(PROFILE_ID, base.profiles[PROFILE_ID].views, frozenset(actions))
    return Policy(MappingProxyType(features), base.views, MappingProxyType({PROFILE_ID: profile}))
