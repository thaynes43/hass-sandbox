"""Isolated, opt-in kitchen light policy compiler (OP1344); never runtime wiring.

``compile_room_pilot(binding, lan_displays, private_pilot=None)`` takes an
already existing LAN identity map and explicit private data, never environment
variables or client input. ``None`` keeps every display read-only. An opt-in is
exactly ``{enabled: True, target: {view, key, entity}, power_grants: [...],
level_grants: [...], display_addresses: [address, address]}``. Each grant list is
independent: empty or one exact target grant, with at least one action approved.
The target must be a single kitchen-dining light in the original binding.

The result snapshots all mappings. Only the two named existing addresses receive
the pilot profile; their original stable display IDs are retained. Everyday's
actions stay empty. All view projections, bindings and service guards are reused.
No label, alias, hostname, client target or wildcard selects a light or display.

This module is excluded from the LAN image and has no runtime caller. A future
integration needs its own approval and admission tests before deliberately changing
GatewayConfig's existing prohibition on LAN action policies. It must load private
data server-side, install both returned policy and identity map atomically, retain
the sole trusted ingress/header overwrite, and keep the default branch read-only.
Compilation alone grants no live authority and verifies no physical capability.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from types import MappingProxyType

from panel_gateway.config import DisplayIdentity
from panel_gateway.connected import PROFILE_ID, ConnectedFeature, load_policy
from panel_gateway.policy import Policy, PolicyError, Profile
from panel_gateway.room_levels import compile_room_devices
from panel_gateway.room_power import _grant

ROOM = "rooms/kitchen-dining"
PILOT_PROFILE_ID = "kitchen-light-pilot"
_DISPLAY_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_PRIVATE = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_FIELDS = frozenset({"enabled", "target", "power_grants", "level_grants", "display_addresses"})


@dataclass(frozen=True)
class RoomPilot:
    policy: Policy
    lan_displays: Mapping[str, DisplayIdentity]


def _address(raw: object) -> str:
    if type(raw) is not str:
        raise PolicyError("pilot_address")
    try:
        address = IPv4Address(raw)
    except ValueError:
        raise PolicyError("pilot_address") from None
    if str(address) != raw or not any(address in network for network in _PRIVATE):
        raise PolicyError("pilot_address")
    return raw


def _identities(raw: object) -> dict[str, DisplayIdentity]:
    if not isinstance(raw, Mapping) or not raw:
        raise PolicyError("pilot_identities")
    result: dict[str, DisplayIdentity] = {}
    used: set[str] = set()
    for address, identity in raw.items():
        address = _address(address)
        if (
            type(identity) is not DisplayIdentity
            or type(identity.display_id) is not str
            or not _DISPLAY_ID.fullmatch(identity.display_id)
            or type(identity.profile_id) is not str
            or identity.profile_id != PROFILE_ID
        ):
            raise PolicyError("pilot_identity")
        if address in result or identity.display_id in used:
            raise PolicyError("pilot_identity_alias")
        result[address] = identity
        used.add(identity.display_id)
    return result


def _grants(raw: object, target: tuple[str, str, str]) -> list[dict[str, str]]:
    if type(raw) is not list or len(raw) > 1:
        raise PolicyError("pilot_grants")
    if not raw:
        return []
    if _grant(raw[0]) != target:
        raise PolicyError("pilot_grants")
    return [dict(zip(("view", "key", "entity"), target, strict=True))]


def _freeze(policy: Policy) -> Policy:
    frozen = Policy(
        MappingProxyType(dict(policy.features)),
        MappingProxyType(dict(policy.views)),
        MappingProxyType(dict(policy.profiles)),
    )
    object.__setattr__(frozen, "actions", MappingProxyType(dict(frozen.actions)))
    return frozen


def compile_room_pilot(binding: object, lan_displays: object, private_pilot: object = None) -> RoomPilot:
    """Compile explicit private approvals, preserving the default read-only policy."""
    base = load_policy(binding)
    identities = _identities(lan_displays)
    if private_pilot is None:
        return RoomPilot(_freeze(base), MappingProxyType(identities))
    if not isinstance(private_pilot, Mapping) or set(private_pilot) != _FIELDS:
        raise PolicyError("pilot_shape")
    if private_pilot["enabled"] is not True:
        raise PolicyError("pilot_enabled")
    target = _grant(private_pilot["target"])
    view, key, entity = target
    if view != ROOM:
        raise PolicyError("pilot_room")
    feature = base.features.get(key)
    if (
        key not in base.views[ROOM].features
        or not isinstance(feature, ConnectedFeature)
        or feature.entity != entity
        or feature.entities != frozenset({entity})
        or (feature.kind, feature.group) != ("light", "lights")
    ):
        raise PolicyError("pilot_target")
    # A second alias for this entity in the room makes the binding ambiguous.
    if sum(entity in base.features[k].entities for k in base.views[ROOM].features) != 1:
        raise PolicyError("pilot_target_alias")
    power = _grants(private_pilot["power_grants"], target)
    levels = _grants(private_pilot["level_grants"], target)
    if not power and not levels:
        raise PolicyError("pilot_grants")
    addresses = private_pilot["display_addresses"]
    if type(addresses) is not list or len(addresses) != 2:
        raise PolicyError("pilot_displays")
    selected = tuple(_address(address) for address in addresses)
    if len(set(selected)) != 2 or any(address not in identities for address in selected):
        raise PolicyError("pilot_displays")
    composed = compile_room_devices(binding, power, levels)
    everyday = base.profiles[PROFILE_ID]
    profiles = {
        PROFILE_ID: everyday,
        PILOT_PROFILE_ID: Profile(PILOT_PROFILE_ID, everyday.views, composed.profiles[PROFILE_ID].actions),
    }
    policy = _freeze(Policy(composed.features, composed.views, profiles))
    for address in selected:
        identities[address] = replace(identities[address], profile_id=PILOT_PROFILE_ID)
    return RoomPilot(policy, MappingProxyType(identities))
