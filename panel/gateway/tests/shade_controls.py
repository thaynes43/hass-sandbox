"""Offline-only shade policy for gateway tests (OP1202, OP1290).

Test support, not production: built from the real ``panel_gateway.policy`` types
and fixed synthetic covers and scenes that exist only in the in-process mock HA.

Model (a key is absent unless its cover reports one of the four shown states)::

    {"kitchen" | "dining" | "one" | "two": {"state": "open" | "closed" | "opening" | "closing"}}

Each key reads ``cover.synthetic_{key}``. Actions, each one fixed call on a fixed entity::

    kitchen.tilt | .open | .close  {}            scene.turn_on   scene.synthetic_kitchen_{tilt|open|close}
    dining.tilt  | .open | .close  {}            scene.turn_on   scene.synthetic_dining_{tilt|open|close}
    one.set                        {"open": bool} cover.open_cover | close_cover  cover.synthetic_one
    two.set                        {"open": bool} cover.open_cover | close_cover  cover.synthetic_two

A group action runs a scene. A scene's HA state is only the time it last ran, so
no observation proves the shades moved: group actions never confirm, not even on a
new scene timestamp under the call's own context. They end ``accepted`` then
``error`` at the confirmation window (the protocol v1 limit noted in
``tests.room_controls``). Two rules gate a group action, each at intake and again
just before dispatch: ``eligible`` on the scene's own state (a timestamp, so an
unusable scene is refused) and ``admit`` on the group's projected value, which must
be ``open`` or ``closed``. A moving, unknown, unavailable or absent group cover makes
no call; the other group, judged on its own cover, stays usable.

An individual action is eligible only from the opposite stable state (open from
``closed``, close from ``open``) and confirms only when its own cover is observed in
the requested stable state under the call's own context.

Views: ``rooms/kitchen`` shows and controls all four; ``home`` shows none.
Profiles: ``everyday`` may use every view and action; ``readonly`` sees ``home`` only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    Policy,
    Profile,
    ServiceCall,
    ViewSpec,
)

GROUPS = ("kitchen", "dining")
SINGLES = ("one", "two")
COVERS = {key: f"cover.synthetic_{key}" for key in (*GROUPS, *SINGLES)}
SCENE_KINDS = ("tilt", "open", "close")
SCENES = {(group, kind): f"scene.synthetic_{group}_{kind}" for group in GROUPS for kind in SCENE_KINDS}
SHADE_ENTITIES = frozenset({*COVERS.values(), *SCENES.values()})

SHADE_VIEW = "rooms/kitchen"
READ_ONLY_VIEW = "home"

SHOWN_STATES = frozenset({"open", "closed", "opening", "closing"})
STABLE_STATES = frozenset({"open", "closed"})  # a group scene may run only from one of these
SCENE_LAST_ACTIVATED = "2026-01-01T00:00:00+00:00"  # a healthy synthetic scene state

GROUP_ACTIONS = tuple(f"{group}.{kind}" for group in GROUPS for kind in SCENE_KINDS)
ACTION_IDS = (*GROUP_ACTIONS, *(f"{key}.set" for key in SINGLES))

# (actionId, open or None for a scene) -> the exact HA call: (domain, service, entity_id).
EXPECTED_CALLS: dict[tuple[str, bool | None], tuple[str, str, str]] = {
    **{(f"{g}.{k}", None): ("scene", "turn_on", e) for (g, k), e in SCENES.items()},
    **{
        (f"{key}.set", is_open): ("cover", "open_cover" if is_open else "close_cover", COVERS[key])
        for key in SINGLES
        for is_open in (True, False)
    },
}


def shade_states(**overrides: str) -> dict[str, str]:
    """Initial synthetic HA states: covers closed except ``two`` open; every scene healthy.

    Keywords are model keys (``kitchen``) or scene keys (``kitchen_tilt``).
    """
    states = {entity: "closed" for entity in COVERS.values()}
    states[COVERS["two"]] = "open"
    states.update({entity: SCENE_LAST_ACTIVATED for entity in SCENES.values()})
    for key, state in overrides.items():
        states[COVERS.get(key, f"scene.synthetic_{key}")] = state
    return states


def _project(entity_id: str) -> Callable[[Mapping[str, str]], dict[str, str] | None]:
    def project(states: Mapping[str, str]) -> dict[str, str] | None:
        state = states.get(entity_id)
        return {"state": state} if state in SHOWN_STATES else None

    return project


def _group_is_stable(_args: Mapping[str, Any], value: Any) -> bool:
    """A scene may run only while its group cover is observed ``open`` or ``closed``."""
    return isinstance(value, dict) and value.get("state") in STABLE_STATES


def _is_timestamp(state: str) -> bool:
    try:
        return datetime.fromisoformat(state).tzinfo is not None
    except ValueError:
        return False


def _group_feature(group: str) -> FeatureSpec:
    def scene_action(kind: str) -> ActionSpec:
        call = ServiceCall("scene", "turn_on", SCENES[(group, kind)])
        return ActionSpec(
            action_id=f"{group}.{kind}",
            feature=group,
            args={},
            resolve=lambda _args: call,
            confirm=lambda _args, _value: False,  # no HA state proves a scene was applied
            eligible=lambda _args, state: _is_timestamp(state),
            admit=_group_is_stable,
            require_context=True,
            allowed_calls=frozenset({call}),
        )

    entities = frozenset({COVERS[group], *(SCENES[(group, kind)] for kind in SCENE_KINDS)})
    actions = tuple(scene_action(kind) for kind in SCENE_KINDS)
    return FeatureSpec(key=group, entities=entities, project=_project(COVERS[group]), actions=actions)


def _single_feature(key: str) -> FeatureSpec:
    entity_id = COVERS[key]
    open_call = ServiceCall("cover", "open_cover", entity_id)
    close_call = ServiceCall("cover", "close_cover", entity_id)
    action = ActionSpec(
        action_id=f"{key}.set",
        feature=key,
        args={"open": "bool"},
        resolve=lambda args: open_call if args["open"] else close_call,
        confirm=lambda args, value: bool(value == {"state": "open" if args["open"] else "closed"}),
        eligible=lambda args, state: state == ("closed" if args["open"] else "open"),
        require_context=True,
        allowed_calls=frozenset({open_call, close_call}),
    )
    return FeatureSpec(key=key, entities=frozenset({entity_id}), project=_project(entity_id), actions=(action,))


def shade_policy() -> Policy:
    """The offline shade policy. Profile IDs match ``tests.harness.make_config``."""
    features = {key: _group_feature(key) for key in GROUPS} | {key: _single_feature(key) for key in SINGLES}
    views = {
        READ_ONLY_VIEW: ViewSpec(READ_ONLY_VIEW, ()),
        SHADE_VIEW: ViewSpec(SHADE_VIEW, (*GROUPS, *SINGLES)),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset(ACTION_IDS)),
        "readonly": Profile("readonly", frozenset({READ_ONLY_VIEW})),
    }
    return Policy(features=features, views=views, profiles=profiles)
