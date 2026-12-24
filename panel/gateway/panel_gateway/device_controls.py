"""Independent exact room shade/switch and Home/room climate/media grants.

Temperature grants explicitly select the site's Fahrenheit setpoint contract:
60–80°F in half-degree steps, only while the thermostat already reports a finite
setpoint within those bounds in heat or cool. They grant no mode or range changes.
Shade targets are positively identified by the curated room cards; arbitrary covers and garage
doors never qualify. Only the exact existing shade scenes listed below may be
activated. Their confirmation proves a context-correlated activation timestamp,
never a physical shade position. No capability is inferred from a label.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import (
    _ENTITY_ID,
    MAX_ENTITY_LEN,
    PROFILE_ID,
    VIEW_IDS,
    ConnectedFeature,
    fetch_time,
    load_policy,
)
from panel_gateway.policy import ActionSpec, Policy, PolicyError, Profile, ServiceCall
from panel_gateway.room_exterior import ROOMS as EXTERIOR
from panel_gateway.room_main import ROOMS as MAIN
from panel_gateway.room_power import _power_action, item_key
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS

_GRANT_FIELDS = frozenset({"view", "key", "entity", "actions"})
_SHADE_ACTIONS = frozenset({"shade_open", "shade_close", "shade_stop"})
_MEDIA_ACTIONS = frozenset({"play", "pause", "volume"})
KNOWN_SHADES = frozenset(
    (view, entity) for rooms in (MAIN, UPSTAIRS, EXTERIOR) for view, rows in rooms.items()
    for entity, _, _ in rows if entity.startswith("cover.") and not entity.startswith("cover.ratgdo")
)
# Exact scene families from home-assistant/cards/unifi-connect/dock-bar's
# kitchen, livingroom, study-foyer, primary, kids, bbb and entrance page cards.
# Study's Office replacements match home-assistant/scripts/voice/voice_shades.yaml;
# its copied dashboard IDs are stale.
# The generated set is finite; client names, prefixes and wildcards select nothing.
_SCENE_FAMILIES = {
    "rooms/kitchen-dining": ("kitchen", "dining_room"),
    "rooms/living-room": ("family_room",),
    "rooms/study-foyer": ("office",),
    "rooms/primary": ("main_bedroom", "main_bed_bath"),
    "rooms/kids-bedrooms": ("blue_room", "pink_room"),
    "rooms/bed-bath-beyond": ("white_room", "2nd_floor_bath"),
    "rooms/entrance": ("1st_floor_bath",),
}
KNOWN_SHADE_SCENES = frozenset(
    (view, f"scene.laundry_gateway_{family}_{action}")
    for view, families in _SCENE_FAMILIES.items() for family in families for action in ("tilt_open", "open", "close")
) | frozenset(
    ("rooms/cloffice", f"scene.upstairs_gateway_cloffice_{action}")
    for action in ("tilt_open", "open", "privacy", "close")
)
# A TV on an HDMI input says ``on``.
_SETTLED_PLAYER = frozenset({"playing", "paused", "idle", "on"})


def bound_feature(base: Policy, view: object, key: object, entity: object) -> ConnectedFeature:
    """Validate one exact view/key/entity tuple against the unmodified binding."""
    if type(view) is not str or view not in VIEW_IDS or type(key) is not str or type(entity) is not str:
        raise PolicyError("device_target")
    if key != item_key(view, entity) or key not in base.views[view].features:
        raise PolicyError("device_target")
    feature = base.features[key]
    if (
        not isinstance(feature, ConnectedFeature) or feature.entity != entity
        or feature.entities != frozenset({entity}) or feature.actions
    ):
        raise PolicyError("device_target")
    if sum(entity in base.features[k].entities for k in base.views[view].features) != 1:
        raise PolicyError("device_target_alias")
    return feature


def _state(value: Any) -> object:
    state: object = value.get("state") if isinstance(value, dict) else None
    return state


def _attribute(value: Any, key: str) -> object:
    attrs = value.get("attributes") if isinstance(value, dict) else None
    attribute: object = attrs.get(key) if isinstance(attrs, dict) else None
    return attribute


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _shade_action(key: str, entity: str, name: str) -> ActionSpec:
    service, eligible, confirmed = {
        "shade_open": ("open_cover", {"closed", "closing"}, {"opening", "open"}),
        "shade_close": ("close_cover", {"open", "opening"}, {"closing", "closed"}),
        # A shade moved by a scene or its remote may report only where it ends, so HA can
        # say open or closed while it still moves. Stop is offered then too, as on the original.
        "shade_stop": ("stop_cover", {"opening", "closing", "open", "closed"}, {"open", "closed"}),
    }[name]
    call = ServiceCall("cover", service, entity)
    if name == "shade_open":
        eligible = eligible | {"open"}

    def admit(_args: Mapping[str, Any], value: Any) -> bool:
        state = _state(value)
        if state not in eligible or _attribute(value, "device_class") in {"garage", "door", "gate"}:
            return False
        if name == "shade_open" and state == "open":
            position = _number(_attribute(value, "current_position"))
            return position is not None and 0 < position < 100
        return True

    def confirm(_args: Mapping[str, Any], value: Any) -> bool:
        state = _state(value)
        if name == "shade_open":
            return state == "opening" or (state == "open" and _number(_attribute(value, "current_position")) == 100)
        return state in confirmed

    def confirm_observation(
        _args: Mapping[str, Any], initial: Any, state: str | None, attributes: Mapping[str, object],
    ) -> bool:
        if state == "opening":
            return True  # observed movement releases the reservation so Stop remains available
        position = _number(attributes.get("current_position"))
        if position == 100 and state in (None, "open"):
            return True  # a reported position can change while HA's state remains 'open'
        if state != "open":
            return False
        # Some devices skip 'opening' and send the dispatch context only on
        # the first open delta, while the reported position is still climbing.
        # A shade that was already open still needs the position proof above.
        return _state(initial) in {"closed", "closing"}

    def arrived(_args: Mapping[str, Any], state: str | None, attributes: Mapping[str, object]) -> bool:
        if name == "shade_close":
            return state == "closed"
        return state in (None, "open") and _number(attributes.get("current_position")) == 100

    return ActionSpec(
        action_id=key + "." + name, feature=key, args=MappingProxyType({}),
        resolve=lambda _args: call, confirm=confirm,
        allowed_calls=frozenset({call}), eligible=lambda _args, state: state in eligible,
        admit=admit, require_context=True, reserve_target=True,
        confirm_attributes=frozenset({"current_position"}) if name == "shade_open" else frozenset(),
        confirm_state=name == "shade_open",
        confirm_observation=confirm_observation if name == "shade_open" else None,
        arrived=arrived if name != "shade_stop" else None,
        confirm_timeout=25.0 if name in {"shade_open", "shade_close"} else None,
        settled=(lambda value: _state(value) in confirmed) if name == "shade_stop" else None,
    )


def _scene_action(key: str, entity: str) -> ActionSpec:
    call = ServiceCall("scene", "turn_on", entity)
    return ActionSpec(
        action_id=key + ".activate", feature=key, args=MappingProxyType({}), resolve=lambda _args: call,
        # ConnectedFeature only projects a scene state from a validated timestamp.
        # A new event with our HA context proves activation, never cover movement.
        confirm=lambda _args, value: isinstance(_state(value), str),
        allowed_calls=frozenset({call}), eligible=lambda _args, state: state == "unknown" or fetch_time(state) is not None,
        require_context=True, reserve_target=True, confirm_state=True, allow_unknown=True,
    )


def _temperature(value: Any) -> float | None:
    if _state(value) not in {"heat", "cool"}:
        return None
    target = _number(_attribute(value, "temperature"))
    return target if target is not None and 60 <= target <= 80 else None


@dataclass(frozen=True)
class TemperatureCall(ServiceCall):
    step: int | None = None

    @property
    def well_formed(self) -> bool:
        return (
            self.domain == "climate" and self.service == "set_temperature"
            and type(self.entity_id) is str and len(self.entity_id) <= MAX_ENTITY_LEN
            and self.entity_id.startswith("climate.") and _ENTITY_ID.fullmatch(self.entity_id) is not None
            and self.volume_level is None
            and type(self.step) is int and 0 <= self.step <= 40
        )

    def service_data(self) -> dict[str, float]:
        assert self.step is not None
        return {"temperature": 60 + self.step / 2}


def _temperature_action(key: str, entity: str) -> ActionSpec:
    calls = {step: TemperatureCall("climate", "set_temperature", entity, step=step) for step in range(41)}

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        if args["step"] not in calls:
            raise PolicyError("args_type")
        return calls[args["step"]]

    def admit(args: Mapping[str, Any], value: Any) -> bool:
        target = _temperature(value)
        return target is not None and target != 60 + args["step"] / 2

    # HA answers for an ecobee only after it has asked the cloud once, and asks again at its next poll,
    # three minutes on. A longer wait than the usual one would hold the keys and still see nothing.
    return ActionSpec(
        action_id=key + ".temperature", feature=key, args=MappingProxyType({"step": "percent"}),
        resolve=resolve, confirm=lambda args, value: _temperature(value) == 60 + args["step"] / 2,
        allowed_calls=frozenset(calls.values()), eligible=lambda _args, state: state in {"heat", "cool"},
        admit=admit, require_context=True, reserve_target=True, confirm_attributes=frozenset({"temperature"}),
    )


def _volume(value: Any) -> int | None:
    if _state(value) not in _SETTLED_PLAYER:
        return None
    volume = _number(_attribute(value, "volume_level"))
    return int(volume * 100 + 0.5) if volume is not None and 0 <= volume <= 1 else None


def _volume_level(percent: int) -> float:
    """Keep integer percentages exact when an integration truncates level * 100."""
    level = percent / 100
    return math.nextafter(level, math.inf) if int(level * 100) < percent else level


def _media_action(key: str, entity: str, name: str) -> ActionSpec:
    if name == "volume":
        calls = {percent: ServiceCall("media_player", "volume_set", entity, volume_level=_volume_level(percent)) for percent in range(101)}

        def admit(args: Mapping[str, Any], value: Any) -> bool:
            current = _volume(value)
            return current is not None and current != args["percent"]

        return ActionSpec(
            action_id=key + ".volume", feature=key, args=MappingProxyType({"percent": "percent"}),
            resolve=lambda args: calls[args["percent"]], confirm=lambda args, value: _volume(value) == args["percent"],
            allowed_calls=frozenset(calls.values()), eligible=lambda _args, state: state in _SETTLED_PLAYER,
            admit=admit, require_context=True, reserve_target=True, confirm_attributes=frozenset({"volume_level"}),
        )
    # A player that buffers first has taken the Play, and the panel shows the state that it reports.
    service, eligible, wanted = (
        ("media_play", {"paused", "idle"}, {"playing", "buffering"}) if name == "play" else ("media_pause", {"playing"}, {"paused"})
    )
    call = ServiceCall("media_player", service, entity)
    return ActionSpec(
        action_id=key + "." + name, feature=key, args=MappingProxyType({}), resolve=lambda _args: call,
        confirm=lambda _args, value: _state(value) in wanted, allowed_calls=frozenset({call}),
        eligible=lambda _args, state: state in eligible, require_context=True, reserve_target=True,
        # A speaker or a TV can be slow to start. HA drops a call's context after 5 s, so what it reports
        # later can no longer be told from another person's Play, and a longer wait would see nothing.
        confirm_timeout=5.0 if name == "play" else None,
    )


def compile_device_controls(binding: object, grants: object) -> Policy:
    """Compile only independently requested capabilities of exact bound items."""
    base = load_policy(binding)
    if type(grants) is not list:
        raise PolicyError("device_grants")
    features = dict(base.features)
    granted: set[str] = set()
    seen: set[str] = set()
    for raw in grants:
        if type(raw) is not dict or set(raw) != _GRANT_FIELDS:
            raise PolicyError("device_grant_shape")
        view, key, entity = raw["view"], raw["key"], raw["entity"]
        feature = bound_feature(base, view, key, entity)
        names = raw["actions"]
        if type(names) is not list or not names or any(type(name) is not str for name in names):
            raise PolicyError("device_actions")
        if key in seen or len(set(names)) != len(names):
            raise PolicyError("device_duplicate")
        seen.add(key)
        pair = (feature.kind, feature.group)
        permitted: frozenset[str] = frozenset()
        if view != "home" and pair == ("cover", "covers") and (view, entity) in KNOWN_SHADES:
            permitted = _SHADE_ACTIONS
        elif view != "home" and pair == ("scene", "scenes") and (view, entity) in KNOWN_SHADE_SCENES:
            permitted = frozenset({"scene_activate"})
        elif view != "home" and pair == ("switch", "switches"):
            permitted = frozenset({"switch_power"})
        elif pair == ("climate", "climate"):
            permitted = frozenset({"temperature"})
        elif feature.kind == "media_player" and feature.group == ("music" if view == "home" else "media"):
            permitted = _MEDIA_ACTIONS
        if not set(names) <= permitted:
            raise PolicyError("device_kind")
        actions = []
        for name in names:
            if name in _SHADE_ACTIONS:
                action = _shade_action(key, entity, name)
            elif name == "scene_activate":
                action = _scene_action(key, entity)
            elif name == "switch_power":
                action = replace(_power_action(key, entity), reserve_target=True)
            elif name == "temperature":
                action = _temperature_action(key, entity)
            else:
                action = _media_action(key, entity, name)
            if not action.confirm_attributes <= feature.attributes:
                raise PolicyError("device_attributes")
            actions.append(action)
            granted.add(action.action_id)
        features[key] = replace(feature, actions=tuple(actions))
    profile = Profile(PROFILE_ID, base.profiles[PROFILE_ID].views, frozenset(granted))
    policy = Policy(MappingProxyType(features), base.views, MappingProxyType({PROFILE_ID: profile}))
    object.__setattr__(policy, "actions", MappingProxyType(dict(policy.actions)))
    return policy
