"""Synthetic fixture policy shared by OP1024, OP1025 and OP1027.

Model ``{"lamp": {"on": bool}}`` maps to ``light.fixture_lamp``. Action
``lamp.set`` with args ``{"on": bool}`` calls ``light.turn_on`` or
``light.turn_off`` on that one entity. No other entity or service exists.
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

FIXTURE_LAMP = "light.fixture_lamp"
_ON = ServiceCall("light", "turn_on", FIXTURE_LAMP)
_OFF = ServiceCall("light", "turn_off", FIXTURE_LAMP)


def _project_lamp(states: Mapping[str, str]) -> dict[str, bool] | None:
    state = states.get(FIXTURE_LAMP)
    if state in ("on", "off"):
        return {"on": state == "on"}
    return None  # unknown or unavailable: the key is absent from the model


def _resolve_lamp(args: Mapping[str, Any]) -> ServiceCall:
    return _ON if args["on"] else _OFF


def _confirm_lamp(args: Mapping[str, Any], value: Any) -> bool:
    return bool(value == {"on": args["on"]})


LAMP_SET = ActionSpec(
    action_id="lamp.set",
    feature="lamp",
    args={"on": "bool"},
    resolve=_resolve_lamp,
    confirm=_confirm_lamp,
    allowed_calls=frozenset({_ON, _OFF}),
)


def fixture_policy() -> Policy:
    lamp = FeatureSpec(key="lamp", entities=frozenset({FIXTURE_LAMP}), project=_project_lamp, actions=(LAMP_SET,))
    views = {
        "home": ViewSpec("home", ("lamp",)),
        "rooms": ViewSpec("rooms", ()),
        "rooms/kitchen": ViewSpec("rooms/kitchen", ("lamp",)),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset({"lamp.set"})),
        "readonly": Profile("readonly", frozenset({"home"})),
    }
    return Policy(features={"lamp": lamp}, views=views, profiles=profiles)
