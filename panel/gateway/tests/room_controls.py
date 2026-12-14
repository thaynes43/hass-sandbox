"""Offline-only room control policy for gateway tests (OP1179).

Test support, not production: built from the real ``panel_gateway.policy`` types
and four fixed synthetic targets that exist only in the in-process mock HA.

Model (a key is absent when its target is unavailable or unknown)::

    {"lamp": {"on": bool}, "switch": {"on": bool}, "fan": {"on": bool}, "scene": {"available": True}}

Actions (each resolves to exactly one declared service call on its own target)::

    lamp.set     {"on": bool}  light.turn_on  | light.turn_off   light.synthetic_room_lamp
    switch.set   {"on": bool}  switch.turn_on | switch.turn_off  switch.synthetic_room_outlet
    fan.set      {"on": bool}  fan.turn_on    | fan.turn_off     fan.synthetic_room_fan
    scene.activate {}          scene.turn_on                     scene.synthetic_room_evening

Views: ``rooms/kitchen`` shows and controls all four; ``home`` and ``rooms`` show
none of them, so a command sent from there is refused as outside the view.
Profiles: ``everyday`` may use every view and action; ``readonly`` sees ``home`` only
and holds no action.

A scene has no state that proves it was applied: HA records only when it was last
activated. ``scene.activate`` therefore never confirms. The display receives
``accepted`` and then ``error`` once the confirmation window ends. That is a protocol
limit: protocol v1 has no terminal status for "sent, cannot be confirmed".
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    Policy,
    Profile,
    ServiceCall,
    ViewSpec,
)

ROOM_LAMP = "light.synthetic_room_lamp"
ROOM_SWITCH = "switch.synthetic_room_outlet"
ROOM_FAN = "fan.synthetic_room_fan"
ROOM_SCENE = "scene.synthetic_room_evening"
ROOM_ENTITIES = frozenset({ROOM_LAMP, ROOM_SWITCH, ROOM_FAN, ROOM_SCENE})

ROOM_VIEW = "rooms/kitchen"
READ_ONLY_VIEW = "home"

# States HA reports that the gateway never treats as controllable (upstream._NOT_CONTROLLABLE).
_NO_STATE = frozenset({"unavailable", "unknown"})

# A synthetic scene timestamp: HA's scene state is the time it was last activated.
SCENE_LAST_ACTIVATED = "2026-01-01T00:00:00+00:00"


def room_states(**overrides: str) -> dict[str, str]:
    """Initial synthetic HA states: everything off, the scene activated once.

    Keyword names are the model keys (``lamp``, ``switch``, ``fan``, ``scene``).
    """
    states = {ROOM_LAMP: "off", ROOM_SWITCH: "off", ROOM_FAN: "off", ROOM_SCENE: SCENE_LAST_ACTIVATED}
    by_key = {"lamp": ROOM_LAMP, "switch": ROOM_SWITCH, "fan": ROOM_FAN, "scene": ROOM_SCENE}
    for key, state in overrides.items():
        states[by_key[key]] = state
    return states


def _power_feature(key: str, entity_id: str) -> FeatureSpec:
    domain = entity_id.split(".", 1)[0]
    on = ServiceCall(domain, "turn_on", entity_id)
    off = ServiceCall(domain, "turn_off", entity_id)

    def project(states: Mapping[str, str]) -> dict[str, bool] | None:
        state = states.get(entity_id)
        if state in ("on", "off"):
            return {"on": state == "on"}
        return None  # unknown, unavailable or missing: the key is absent

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return on if args["on"] else off

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(value == {"on": args["on"]})

    action = ActionSpec(
        action_id=f"{key}.set",
        feature=key,
        args={"on": "bool"},
        resolve=resolve,
        confirm=confirm,
        allowed_calls=frozenset({on, off}),
    )
    return FeatureSpec(key=key, entities=frozenset({entity_id}), project=project, actions=(action,))


_SCENE_ON = ServiceCall("scene", "turn_on", ROOM_SCENE)


def _project_scene(states: Mapping[str, str]) -> dict[str, bool] | None:
    state = states.get(ROOM_SCENE)
    if state is None or state in _NO_STATE:
        return None
    return {"available": True}


def _resolve_scene(_: Mapping[str, Any]) -> ServiceCall:
    return _SCENE_ON


def _never_confirm(_: Mapping[str, Any], __: Any) -> bool:
    """No HA state proves a scene was applied, so a scene command never confirms."""
    return False


SCENE_ACTIVATE = ActionSpec(
    action_id="scene.activate",
    feature="scene",
    args={},
    resolve=_resolve_scene,
    confirm=_never_confirm,
    allowed_calls=frozenset({_SCENE_ON}),
)

ACTION_IDS = ("lamp.set", "switch.set", "fan.set", "scene.activate")

# (actionId, args) -> the exact HA call it must produce: (domain, service, entity_id).
EXPECTED_CALLS: dict[tuple[str, bool | None], tuple[str, str, str]] = {
    ("lamp.set", True): ("light", "turn_on", ROOM_LAMP),
    ("lamp.set", False): ("light", "turn_off", ROOM_LAMP),
    ("switch.set", True): ("switch", "turn_on", ROOM_SWITCH),
    ("switch.set", False): ("switch", "turn_off", ROOM_SWITCH),
    ("fan.set", True): ("fan", "turn_on", ROOM_FAN),
    ("fan.set", False): ("fan", "turn_off", ROOM_FAN),
    ("scene.activate", None): ("scene", "turn_on", ROOM_SCENE),
}

def room_policy() -> Policy:
    """The offline room control policy. Profile IDs match ``tests.harness.make_config``."""
    features = {
        "lamp": _power_feature("lamp", ROOM_LAMP),
        "switch": _power_feature("switch", ROOM_SWITCH),
        "fan": _power_feature("fan", ROOM_FAN),
        "scene": FeatureSpec(
            key="scene", entities=frozenset({ROOM_SCENE}), project=_project_scene, actions=(SCENE_ACTIVATE,)
        ),
    }
    views = {
        READ_ONLY_VIEW: ViewSpec(READ_ONLY_VIEW, ()),
        "rooms": ViewSpec("rooms", ()),
        ROOM_VIEW: ViewSpec(ROOM_VIEW, ("lamp", "switch", "fan", "scene")),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset(ACTION_IDS)),
        "readonly": Profile("readonly", frozenset({READ_ONLY_VIEW})),
    }
    return Policy(features=features, views=views, profiles=profiles)
