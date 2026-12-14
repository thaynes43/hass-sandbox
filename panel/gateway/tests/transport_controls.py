"""Offline-only two-speaker transport policy for gateway tests (OP1191).

Test support, not production: built from the real ``panel_gateway.policy`` types
and two fixed synthetic players that exist only in the in-process mock HA.

Model (a key is absent unless its player reports one of the four shown states)::

    {"kitchen": {"state": "playing" | "paused" | "idle" | "buffering"}, "den": {"state": ...}}

Actions (each resolves to exactly one declared call on its own player)::

    kitchen.playback {"playing": bool}  media_player.media_play | media_pause  media_player.synthetic_kitchen
    den.playback     {"playing": bool}  media_player.media_play | media_pause  media_player.synthetic_den

A play confirms only when its own player is observed ``playing``, a pause only when
it is observed ``paused``, each under the call's own context (the gateway's
correlation). ``buffering`` or ``idle`` confirms neither. Both players use the explicit
initial state and strict context requirements from OP1189.

Views: ``rooms/kitchen`` shows and controls both players; ``home`` shows neither.
Profiles: ``everyday`` may use every view and action; ``readonly`` sees ``home`` only.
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

KITCHEN_PLAYER = "media_player.synthetic_kitchen"
DEN_PLAYER = "media_player.synthetic_den"
PLAYERS = {"kitchen": KITCHEN_PLAYER, "den": DEN_PLAYER}
TRANSPORT_ENTITIES = frozenset(PLAYERS.values())

TRANSPORT_VIEW = "rooms/kitchen"
READ_ONLY_VIEW = "home"

SHOWN_STATES = frozenset({"playing", "paused", "idle", "buffering"})
ACTION_IDS = ("kitchen.playback", "den.playback")

# (actionId, playing) -> the exact HA call it must produce: (domain, service, entity_id).
EXPECTED_CALLS: dict[tuple[str, bool], tuple[str, str, str]] = {
    (f"{key}.playback", playing): ("media_player", "media_play" if playing else "media_pause", entity)
    for key, entity in PLAYERS.items()
    for playing in (True, False)
}


def transport_states(**overrides: str) -> dict[str, str]:
    """Initial synthetic HA states: kitchen paused, den playing. Keywords are model keys."""
    states = {KITCHEN_PLAYER: "paused", DEN_PLAYER: "playing"}
    for key, state in overrides.items():
        states[PLAYERS[key]] = state
    return states


def _player_feature(key: str, entity_id: str) -> FeatureSpec:
    play = ServiceCall("media_player", "media_play", entity_id)
    pause = ServiceCall("media_player", "media_pause", entity_id)

    def project(states: Mapping[str, str]) -> dict[str, str] | None:
        state = states.get(entity_id)
        return {"state": state} if state in SHOWN_STATES else None

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return play if args["playing"] else pause

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(value == {"state": "playing" if args["playing"] else "paused"})

    action = ActionSpec(
        action_id=f"{key}.playback",
        feature=key,
        args={"playing": "bool"},
        resolve=resolve,
        confirm=confirm,
        eligible=lambda args, state: state in ("paused", "idle") if args["playing"] else state == "playing",
        require_context=True,
        allowed_calls=frozenset({play, pause}),
    )
    return FeatureSpec(key=key, entities=frozenset({entity_id}), project=project, actions=(action,))


def transport_policy() -> Policy:
    """The offline transport policy. Profile IDs match ``tests.harness.make_config``."""
    features = {key: _player_feature(key, entity) for key, entity in PLAYERS.items()}
    views = {
        READ_ONLY_VIEW: ViewSpec(READ_ONLY_VIEW, ()),
        TRANSPORT_VIEW: ViewSpec(TRANSPORT_VIEW, tuple(PLAYERS)),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset(ACTION_IDS)),
        "readonly": Profile("readonly", frozenset({READ_ONLY_VIEW})),
    }
    return Policy(features=features, views=views, profiles=profiles)
