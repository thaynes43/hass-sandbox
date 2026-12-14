"""Offline-only lock and garage policy for gateway tests (OP1185).

Test support, not production: built from the real ``panel_gateway.policy`` types
and two fixed synthetic targets that exist only in the in-process mock HA.

Model (a key is absent when its target is unavailable, unknown or reports a state
outside the lists below)::

    {"lock": {"state": "locked" | "unlocked" | "jammed" | "locking" | "unlocking"},
     "garage": {"state": "closed" | "open" | "opening" | "closing"}}

Actions (each resolves to exactly one declared service call on its own target)::

    lock.set   {"locked": bool}  lock.lock       | lock.unlock       lock.synthetic_entry
    garage.set {"open": bool}    cover.open_cover | cover.close_cover cover.synthetic_garage

A command confirms only on a correlated HA observation of the final state
(``locked``/``unlocked``, ``open``/``closed``). ``locking``, ``unlocking``,
``opening``, ``closing`` and ``jammed`` never confirm.

Views: ``rooms/kitchen`` shows and controls both; ``home`` shows neither (read only).
Profiles: ``everyday`` may use both views and both actions; ``readonly`` sees ``home``
only and holds no action. Profile IDs match ``tests.harness.make_config``.

What the gateway cannot enforce with this policy (see ``GATEWAY_GAPS``) is reported,
not hidden.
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

ENTRY_LOCK = "lock.synthetic_entry"
GARAGE_DOOR = "cover.synthetic_garage"
ACCESS_ENTITIES = frozenset({ENTRY_LOCK, GARAGE_DOOR})

ACCESS_VIEW = "rooms/kitchen"
READ_ONLY_VIEW = "home"

LOCK_STATES = ("locked", "unlocked", "jammed", "locking", "unlocking")
GARAGE_STATES = ("closed", "open", "opening", "closing")

_LOCK = ServiceCall("lock", "lock", ENTRY_LOCK)
_UNLOCK = ServiceCall("lock", "unlock", ENTRY_LOCK)
_OPEN = ServiceCall("cover", "open_cover", GARAGE_DOOR)
_CLOSE = ServiceCall("cover", "close_cover", GARAGE_DOOR)

ACTION_IDS = ("lock.set", "garage.set")

# (actionId, bool arg) -> the exact HA call it must produce: (domain, service, entity_id).
EXPECTED_CALLS: dict[tuple[str, bool], tuple[str, str, str]] = {
    ("lock.set", True): ("lock", "lock", ENTRY_LOCK),
    ("lock.set", False): ("lock", "unlock", ENTRY_LOCK),
    ("garage.set", True): ("cover", "open_cover", GARAGE_DOOR),
    ("garage.set", False): ("cover", "close_cover", GARAGE_DOOR),
}

# (actionId, bool arg) -> the only target state that confirms the command.
CONFIRMING_STATE: dict[tuple[str, bool], str] = {
    ("lock.set", True): "locked",
    ("lock.set", False): "unlocked",
    ("garage.set", True): "open",
    ("garage.set", False): "closed",
}

# What the gateway does not enforce for this policy. Tests pin each one so a change
# in gateway behaviour shows up as a failing test, not a silent assumption.
GATEWAY_GAPS = (
    (
        "eligibility: the gateway dispatches lock.set/garage.set whenever the target is "
        "controllable (any state but unavailable/unknown), including jammed, mid-transition "
        "(locking/unlocking/opening/closing) and already-in-target states; refusing those "
        "needs a policy hook the gateway does not have."
    ),
    (
        "confirmation gesture: protocol v1 commands carry no proof of a deliberate gesture "
        "(hold, second tap, PIN); unlocking or opening is one frame like any other action, "
        "so any gesture requirement lives on the display and is unverified by the gateway."
    ),
    (
        "read-only display of a controllable feature: a view's feature list both shows and "
        "permits its actions, so a view cannot show the lock or garage while refusing them; "
        "home shows neither, and read-only access is per profile."
    ),
    (
        "per-action audience: a profile either holds lock.set/garage.set in both directions or "
        "not at all; unlock or open cannot be granted separately from lock or close."
    ),
    (
        "physical outcome: confirmation means HA reported the final state under the call's "
        "context; it is not proof the bolt or door moved, and there is no obstruction signal."
    ),
)

_ARG = {"lock": "locked", "garage": "open"}


def access_states(**overrides: str) -> dict[str, str]:
    """Initial synthetic HA states: the lock locked, the garage closed.

    Keyword names are the model keys (``lock``, ``garage``).
    """
    states = {ENTRY_LOCK: "locked", GARAGE_DOOR: "closed"}
    by_key = {"lock": ENTRY_LOCK, "garage": GARAGE_DOOR}
    for key, state in overrides.items():
        states[by_key[key]] = state
    return states


def _feature(
    key: str, entity_id: str, known: tuple[str, ...], on_true: ServiceCall, on_false: ServiceCall
) -> FeatureSpec:
    arg = _ARG[key]
    final = {True: CONFIRMING_STATE[(f"{key}.set", True)], False: CONFIRMING_STATE[(f"{key}.set", False)]}

    def project(states: Mapping[str, str]) -> dict[str, str] | None:
        state = states.get(entity_id)
        if state in known:
            return {"state": state}
        return None  # unknown, unavailable, missing or unrecognised: the key is absent

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return on_true if args[arg] else on_false

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(value == {"state": final[args[arg]]})

    action = ActionSpec(
        action_id=f"{key}.set",
        feature=key,
        args={arg: "bool"},
        resolve=resolve,
        confirm=confirm,
        allowed_calls=frozenset({on_true, on_false}),
    )
    return FeatureSpec(key=key, entities=frozenset({entity_id}), project=project, actions=(action,))


def access_policy() -> Policy:
    """The offline lock and garage policy."""
    features = {
        "lock": _feature("lock", ENTRY_LOCK, LOCK_STATES, _LOCK, _UNLOCK),
        "garage": _feature("garage", GARAGE_DOOR, GARAGE_STATES, _OPEN, _CLOSE),
    }
    views = {
        READ_ONLY_VIEW: ViewSpec(READ_ONLY_VIEW, ()),
        ACCESS_VIEW: ViewSpec(ACCESS_VIEW, ("lock", "garage")),
    }
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset(ACTION_IDS)),
        "readonly": Profile("readonly", frozenset({READ_ONLY_VIEW})),
    }
    return Policy(features=features, views=views, profiles=profiles)
