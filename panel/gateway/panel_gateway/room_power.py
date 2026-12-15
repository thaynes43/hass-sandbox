"""Explicitly granted room power actions over the connected binding (OP1298).

Not in the image: ``panel/docker/Dockerfile.dockerignore`` does not list this module,
and nothing in the runtime imports it. It is a synthetic-only building block.

``compile_power(binding, grants)`` validates ``binding`` with the unchanged
``connected.load_policy`` and then adds one ``<key>.set`` action, args exactly
``{"on": bool}``, to each granted room item. Nothing else changes: the views, the
plain model projection (``{label, group, kind, state, attributes}``) and the single
``everyday`` profile, which now holds exactly the granted action IDs. ``load_policy``
alone still grants nothing.

``grants`` must be a list of plain dicts, each exactly ``{"view", "key", "entity"}``
with string values, where:

* ``view`` is one of the 12 ``rooms/<slug>`` views (never ``home``);
* ``key`` is an item of that view and equals
  ``"item_" + sha256(f"{view}/{entity}").hexdigest()[:24]`` (the ``compile_views`` key);
* ``entity`` is the complete entity ID the binding holds for that key;
* the item's (domain, group) is ``light/lights``, ``switch/switches`` or ``fan/fans``.

Anything else, including a duplicate grant, raises ``PolicyError`` with a fixed reason
that never echoes an input. There are no inferred grants: an eligible item that is not
granted gets no action, and a grant never covers another item.

Each action:

* resolves to exactly ``<domain>.turn_on`` or ``<domain>.turn_off`` on its own entity,
  with no service data (the explicit allowlist is those two calls);
* is ``eligible`` only from the opposite known state, ``off`` for ``{"on": true}`` and
  ``on`` for ``{"on": false}``, judged on HA's latest raw state at intake and again
  just before dispatch, so a reading alone never yields a command;
* confirms only on an observation of the requested state that carries the context HA
  returned for the call (``require_context``).

Limitations:

* No in-flight reservation. The gateway's only reservation is for ``volume_set``
  calls; on/off calls cannot opt into it without a runtime change. Two displays can
  send the same toggle at once; the second is refused at dispatch only if HA has
  already reported the first. Even a repeated request for the same state can trigger automation.
* A key is a hash of the view and entity, so it hides the entity ID from the client but
  is not a secret: anyone who knows an entity ID can compute its key. Authority comes
  only from the grant list and the profile, never from knowing a key.
* Only on/off. Brightness, speed and other data are out of scope.
* A grant fails closed if its item disappears, moves or no longer matches.
  An unrelated edit or label change leaves an exact grant intact.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import (
    _ENTITY_ID,
    MAX_ENTITY_LEN,
    PROFILE_ID,
    VIEW_IDS,
    ConnectedFeature,
    load_policy,
)
from panel_gateway.policy import (
    ActionSpec,
    ArgKind,
    Policy,
    PolicyError,
    Profile,
    ServiceCall,
)

ROOM_VIEW_IDS = frozenset(v for v in VIEW_IDS if v.startswith("rooms/"))
# The only (domain, group) pairs that may carry a power action.
ELIGIBLE = frozenset({("light", "lights"), ("switch", "switches"), ("fan", "fans")})
ACTION_SUFFIX = ".set"
_GRANT_KEYS = frozenset({"view", "key", "entity"})
_ARGS: Mapping[str, ArgKind] = MappingProxyType({"on": "bool"})


def item_key(view: str, entity: str) -> str:
    """The ``compile_views`` key for ``entity`` in ``view``."""
    return "item_" + hashlib.sha256(f"{view}/{entity}".encode()).hexdigest()[:24]


def _grant(raw: object) -> tuple[str, str, str]:
    if type(raw) is not dict or set(raw) != _GRANT_KEYS:
        raise PolicyError("grant_shape")
    view, key, entity = raw["view"], raw["key"], raw["entity"]
    if type(view) is not str or type(key) is not str or type(entity) is not str:
        raise PolicyError("grant_shape")
    if view not in ROOM_VIEW_IDS:
        raise PolicyError("grant_view")
    if len(entity) > MAX_ENTITY_LEN or not _ENTITY_ID.fullmatch(entity):
        raise PolicyError("grant_entity")
    if key != item_key(view, entity):
        raise PolicyError("grant_key")
    return view, key, entity


def _power_action(key: str, entity: str) -> ActionSpec:
    domain = entity.split(".", 1)[0]
    on = ServiceCall(domain, "turn_on", entity)
    off = ServiceCall(domain, "turn_off", entity)

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return on if args["on"] is True else off

    def eligible(args: Mapping[str, Any], state: str) -> bool:
        return state == ("off" if args["on"] is True else "on")

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        wanted = "on" if args["on"] is True else "off"
        return isinstance(value, dict) and value.get("state") == wanted

    return ActionSpec(
        action_id=key + ACTION_SUFFIX,
        feature=key,
        args=_ARGS,
        resolve=resolve,
        confirm=confirm,
        allowed_calls=frozenset({on, off}),
        eligible=eligible,
        require_context=True,
    )


def compile_power(binding: object, grants: object) -> Policy:
    """The connected policy for ``binding`` with exactly the granted room power actions."""
    base = load_policy(binding)
    if type(grants) is not list:
        raise PolicyError("grant_shape")
    features = dict(base.features)
    granted: list[str] = []
    for raw in grants:
        view, key, entity = _grant(raw)
        if key in granted:
            raise PolicyError("grant_duplicate")
        if key not in base.views[view].features:
            raise PolicyError("grant_unbound")  # not this room's item, or a stale grant
        feature = features[key]
        if not isinstance(feature, ConnectedFeature) or feature.entity != entity:
            raise PolicyError("grant_entity")
        if feature.entities != frozenset({entity}) or feature.actions:
            raise PolicyError("grant_entity")
        if (feature.kind, feature.group) not in ELIGIBLE:
            raise PolicyError("grant_kind")
        features[key] = replace(feature, actions=(_power_action(key, entity),))
        granted.append(key)
    everyday = base.profiles[PROFILE_ID]
    profile = Profile(PROFILE_ID, everyday.views, frozenset(k + ACTION_SUFFIX for k in granted))
    policy = Policy(
        features=MappingProxyType(features),
        views=MappingProxyType(dict(base.views)),
        profiles=MappingProxyType({PROFILE_ID: profile}),
    )
    # Policy builds its action index as a plain dict; expose it read-only too.
    object.__setattr__(policy, "actions", MappingProxyType(dict(policy.actions)))
    return policy
