"""Explicit private LAN controls, compiled before gateway startup.

The original binding and existing address map are required. An opt-in document has
``{enabled: True, display_addresses: [...], power_grants: [...],
level_grants: [...]}``, with optional independent ``device_grants`` and
``entry_grants`` lists; no action list implies another. Only named existing
addresses receive the control profile. Everyday and every other address remain
read-only. ``None`` keeps all addresses read-only.

Install the result's policy, identity map and result itself together in
``GatewayConfig``. The config guard accepts this compiler's immutable pair, never
an arbitrary LAN action policy. This does not establish ingress trust: the private
runtime must still have a sole ingress that overwrites forwarding headers.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from types import MappingProxyType

from panel_gateway.config import DisplayIdentity
from panel_gateway.connected import PROFILE_ID, ConnectedFeature, load_policy
from panel_gateway.device_controls import compile_device_controls
from panel_gateway.policy import ActionSpec, Policy, PolicyError, Profile
from panel_gateway.room_levels import compile_room_devices, display_percent
from panel_gateway.room_power import _grant, item_key

CONTROL_PROFILE_ID = "lan-room-controls"
_DISPLAY_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_PRIVATE = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_FIELDS = frozenset({"enabled", "display_addresses", "power_grants", "level_grants"})
_OPTIONAL = frozenset({"device_grants", "entry_grants", "refresh_room_sources"})
_COMPILED = object()


def fan_percentages(raw_step: object) -> tuple[int, ...] | None:
    """HA's finite speed count as integer setpoints, including off (six: 0,16,…,100)."""
    if isinstance(raw_step, bool) or not isinstance(raw_step, (int, float)) or not math.isfinite(raw_step):
        return None
    if not 1 <= raw_step <= 100:
        return None
    count = int(100 / raw_step + 0.5)
    if not 1 <= count <= 100 or not math.isclose(raw_step, 100 / count, rel_tol=1e-6, abs_tol=0.00005):
        return None
    return (0, *(100 * i // count for i in range(1, count + 1)))


def _fan_levels(policy: Policy) -> Policy:
    """Require live step metadata only for LAN fan levels; isolated policies stay unchanged."""
    features = dict(policy.features)
    for key, feature in policy.features.items():
        if not isinstance(feature, ConnectedFeature) or (feature.kind, feature.group) != ("fan", "fans"):
            continue
        actions = []
        for action in feature.actions:
            if action.action_id == key + ".level":
                original = action

                def admit(args: Mapping[str, object], value: object, original: ActionSpec = original) -> bool:
                    if not isinstance(value, dict) or not isinstance(value.get("attributes"), dict):
                        return False
                    percentages = fan_percentages(value["attributes"].get("percentage_step"))
                    return (
                        percentages is not None and args["percent"] in percentages
                        and display_percent("fan", value) in percentages and original.admits(args, value)
                    )

                action = replace(action, admit=admit)
                feature = replace(feature, attributes=feature.attributes | {"percentage_step"})
            actions.append(action)
        features[key] = replace(feature, actions=tuple(actions))
    return Policy(features, policy.views, policy.profiles)


@dataclass(frozen=True, init=False)
class LanControls:
    policy: Policy
    lan_displays: Mapping[str, DisplayIdentity]
    _seal: object

    def __init__(self) -> None:
        raise TypeError("use compile_lan_controls")

    def matches(self, policy: Policy, lan_displays: Mapping[str, DisplayIdentity]) -> bool:
        """Require the exact immutable compiler result, including its identity map."""
        return getattr(self, "_seal", None) is _COMPILED and self.policy is policy and self.lan_displays is lan_displays


def _address(raw: object) -> str:
    if type(raw) is not str:
        raise PolicyError("controls_address")
    try:
        address = IPv4Address(raw)
    except ValueError:
        raise PolicyError("controls_address") from None
    if str(address) != raw or not any(address in network for network in _PRIVATE):
        raise PolicyError("controls_address")
    return raw


def _identities(raw: object) -> dict[str, DisplayIdentity]:
    if not isinstance(raw, Mapping) or not raw:
        raise PolicyError("controls_identities")
    result: dict[str, DisplayIdentity] = {}
    used: set[str] = set()
    for raw_address, identity in raw.items():
        address = _address(raw_address)
        if (
            type(identity) is not DisplayIdentity
            or type(identity.display_id) is not str
            or not _DISPLAY_ID.fullmatch(identity.display_id)
            or type(identity.profile_id) is not str
            or identity.profile_id != PROFILE_ID
        ):
            raise PolicyError("controls_identity")
        if address in result or identity.display_id in used:
            raise PolicyError("controls_identity_alias")
        result[address] = identity
        used.add(identity.display_id)
    return result


def _result(policy: Policy, identities: dict[str, DisplayIdentity]) -> LanControls:
    frozen = Policy(
        MappingProxyType(dict(policy.features)), MappingProxyType(dict(policy.views)),
        MappingProxyType(dict(policy.profiles)),
    )
    object.__setattr__(frozen, "actions", MappingProxyType(dict(frozen.actions)))
    result = object.__new__(LanControls)
    object.__setattr__(result, "policy", frozen)
    object.__setattr__(result, "lan_displays", MappingProxyType(identities))
    object.__setattr__(result, "_seal", _COMPILED)
    return result


def _compose(left: Policy, right: Policy) -> Policy:
    features = dict(left.features)
    for key, feature in right.features.items():
        if feature.actions:
            actions = features[key].actions + feature.actions
            if len({action.action_id for action in actions}) != len(actions):
                raise PolicyError("controls_duplicate")
            features[key] = replace(features[key], actions=actions)
    everyday = left.profiles[PROFILE_ID]
    profile = replace(everyday, actions=everyday.actions | right.profiles[PROFILE_ID].actions)
    return Policy(features, left.views, {PROFILE_ID: profile})


# Only the four independently verified replacements in the installed binding.
# Do not substitute a target on the basis of a label, area or caller input.
_REPLACEMENTS = {
    ("rooms/back-yard", "binary_sensor.westford_spa_transport_connection"):
        ("binary_sensor.back_yard_westford_spa_transport_connection", "sensors"),
    **{
        ("rooms/study-foyer", f"scene.laundry_gateway_study_{verb}"):
            (f"scene.laundry_gateway_office_{verb}", "scenes")
        for verb in ("open", "tilt_open", "close")
    },
}
_SCENE_NAMES = {
    "kitchen": "Kitchen", "dining_room": "Dining", "family_room": "Living room", "office": "Study",
    "main_bedroom": "Bedroom", "main_bed_bath": "Bathroom", "blue_room": "Blue room", "pink_room": "Pink room",
    "white_room": "White room", "2nd_floor_bath": "Kids bath", "1st_floor_bath": "Bathroom", "cloffice": "Cloffice",
}


def _refresh_sources(binding: object) -> object:
    """Copy validated input. Revalidate its new exact keys before compiling any grants."""
    if not isinstance(binding, dict):
        raise PolicyError("controls_sources")
    views = {view: [dict(row) for row in items] for view, items in binding["views"].items()}
    for (view, old), (new, group) in _REPLACEMENTS.items():
        rows = [row for row in views[view] if row["entity"] in (old, new)]
        if len(rows) != 1 or rows[0]["group"] != group or rows[0]["id"] != item_key(view, rows[0]["entity"]):
            raise PolicyError("controls_sources")
        rows[0].update(entity=new, id=item_key(view, new))
    for rows in views.values():
        for row in rows:
            if row["group"] != "scenes":
                continue
            name = row["entity"].removeprefix("scene.laundry_gateway_").removeprefix("scene.upstairs_gateway_")
            for verb, label in (("_tilt_open", "Tilt"), ("_open", "Open"), ("_close", "Close"), ("_privacy", "Privacy")):
                if name.endswith(verb) and (room := _SCENE_NAMES.get(name.removesuffix(verb))):
                    row["label"] = f"{room} · {label}"
                    break
    return {"version": binding["version"], "views": views}


def compile_lan_controls(
    binding: object, lan_displays: object, control_doc: object = None, *, garage_stop: bool = False,
    room_details: bool = False,
) -> LanControls:
    """Compile independent exact grants for selected, already admitted LAN displays."""
    base = load_policy(binding)
    identities = _identities(lan_displays)
    if control_doc is None:
        return _result(base, identities)
    if type(control_doc) is not dict or not _FIELDS <= set(control_doc) or set(control_doc) - (_FIELDS | _OPTIONAL):
        raise PolicyError("controls_shape")
    if control_doc["enabled"] is not True:
        raise PolicyError("controls_enabled")
    if "refresh_room_sources" in control_doc:
        if control_doc["refresh_room_sources"] is not True:
            raise PolicyError("controls_sources")
        binding = _refresh_sources(binding)
        base = load_policy(binding)
    addresses = control_doc["display_addresses"]
    if type(addresses) is not list or not addresses or len(addresses) > len(identities):
        raise PolicyError("controls_displays")
    selected = tuple(_address(address) for address in addresses)
    if len(set(selected)) != len(selected) or any(address not in identities for address in selected):
        raise PolicyError("controls_displays")
    power, levels = control_doc["power_grants"], control_doc["level_grants"]
    composed = _fan_levels(compile_room_devices(binding, power, levels))
    if "device_grants" in control_doc:
        composed = _compose(composed, compile_device_controls(binding, control_doc["device_grants"]))
    if "entry_grants" in control_doc:
        from panel_gateway.access_commands import compile_entry_commands

        entries = compile_entry_commands(binding, control_doc["entry_grants"], garage_stop=garage_stop)
        composed = _compose(composed, entries)
    if not composed.actions:
        raise PolicyError("controls_grants")
    if room_details:
        from panel_gateway.room_details import add_room_details

        composed = add_room_details(composed)
    # Duplicate aliases in one room make the exact entity selection ambiguous.
    # The same entity in a different room remains a distinct, independently granted key.
    for raw in [*power, *levels]:
        view, _, entity = _grant(raw)
        if sum(entity in base.features[key].entities for key in base.views[view].features) != 1:
            raise PolicyError("controls_target_alias")
    everyday = base.profiles[PROFILE_ID]
    profiles = {
        PROFILE_ID: everyday,
        CONTROL_PROFILE_ID: Profile(CONTROL_PROFILE_ID, everyday.views, composed.profiles[PROFILE_ID].actions),
    }
    for address in selected:
        identities[address] = replace(identities[address], profile_id=CONTROL_PROFILE_ID)
    return _result(Policy(composed.features, composed.views, profiles), identities)
