"""Feature declarations, views and per-display profiles.

The gateway only reads entities a feature declares and only dispatches the fixed
service calls an action declares. Anything not declared here does not exist.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

ArgKind = Literal["bool"]
Model = dict[str, Any]
AttributeValue = str | int | float | bool
Attributes = Mapping[str, Mapping[str, object]]
Eligible = Callable[[Mapping[str, Any], str], bool]

# Raw HA states that are never a usable target, whatever an eligibility rule says.
_NO_USABLE_STATE = frozenset({"", "unavailable", "unknown"})


class PolicyError(Exception):
    """A declaration is invalid, or a request falls outside the declarations."""


@dataclass(frozen=True)
class ServiceCall:
    domain: str
    service: str
    entity_id: str


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    feature: str
    args: Mapping[str, ArgKind]
    resolve: Callable[[Mapping[str, Any]], ServiceCall]
    confirm: Callable[[Mapping[str, Any], Any], bool]
    allowed_calls: frozenset[ServiceCall]
    # Opt-in guards; the defaults keep the legacy checks. ``eligible`` judges the validated
    # args against the target's latest raw HA state, at intake and again just before
    # dispatch. ``require_context`` confirms only on an observation that carries the
    # non-empty, well-formed context HA returned for the call: no contextless fallback.
    eligible: Eligible | None = None
    require_context: bool = False

    def permits(self, args: Mapping[str, Any], state: str | None) -> bool:
        """Whether ``eligible`` allows the call on the target's raw ``state`` (``None``: unknown).

        Without a rule this is always True. With one, a missing, empty, ``unavailable``
        or ``unknown`` state is refused before the rule runs, and a rule that raises or
        returns anything but ``True`` refuses too.
        """
        if self.eligible is None:
            return True
        if state is None or state in _NO_USABLE_STATE:
            return False
        try:
            return self.eligible(args, state) is True
        except Exception:  # noqa: BLE001 - a broken rule refuses; it never dispatches
            return False

    def validate_args(self, args: object) -> Mapping[str, Any]:
        if not isinstance(args, dict) or set(args) != set(self.args):
            raise PolicyError("args_shape")
        for name, kind in self.args.items():
            if kind == "bool" and type(args[name]) is not bool:
                raise PolicyError("args_type")
        return args

    def service_call(self, args: Mapping[str, Any]) -> ServiceCall:
        call = self.resolve(args)
        if call not in self.allowed_calls:
            raise PolicyError("service_not_allowed")
        return call


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    entities: frozenset[str]
    project: Callable[[Mapping[str, str]], Any]
    actions: tuple[ActionSpec, ...] = ()
    attributes: frozenset[str] = frozenset()  # HA attribute keys this feature may read

    def value(self, states: Mapping[str, str], attributes: Attributes | None = None) -> Any:
        return self.project({e: states[e] for e in self.entities if e in states})


@dataclass(frozen=True)
class ViewSpec:
    view_id: str
    features: tuple[str, ...]


@dataclass(frozen=True)
class Profile:
    profile_id: str
    views: frozenset[str]
    actions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Policy:
    features: Mapping[str, FeatureSpec]
    views: Mapping[str, ViewSpec]
    profiles: Mapping[str, Profile]
    actions: Mapping[str, ActionSpec] = field(init=False)

    def __post_init__(self) -> None:
        actions: dict[str, ActionSpec] = {}
        for key, feature in self.features.items():
            if key != feature.key or not feature.entities:
                raise PolicyError("feature_declaration")
            for action in feature.actions:
                if action.action_id in actions or action.feature != key or not action.allowed_calls:
                    raise PolicyError("action_declaration")
                if any(call.entity_id not in feature.entities for call in action.allowed_calls):
                    raise PolicyError("action_target_undeclared")
                actions[action.action_id] = action
        for view_id, view in self.views.items():
            if view_id != view.view_id or any(f not in self.features for f in view.features):
                raise PolicyError("view_declaration")
        for profile_id, profile in self.profiles.items():
            if profile_id != profile.profile_id:
                raise PolicyError("profile_declaration")
            if any(v not in self.views for v in profile.views) or any(a not in actions for a in profile.actions):
                raise PolicyError("profile_reference")
        object.__setattr__(self, "actions", actions)

    @property
    def entity_ids(self) -> frozenset[str]:
        return frozenset(e for f in self.features.values() for e in f.entities)

    @property
    def entity_attributes(self) -> Mapping[str, frozenset[str]]:
        """Per entity, the attribute keys some feature reads: all the upstream may keep."""
        keys: dict[str, frozenset[str]] = {}
        for feature in self.features.values():
            for entity in feature.entities:
                keys[entity] = keys.get(entity, frozenset()) | feature.attributes
        return keys

    @property
    def allowed_calls(self) -> frozenset[ServiceCall]:
        return frozenset(c for a in self.actions.values() for c in a.allowed_calls)

    def view_entities(self, view_id: str) -> frozenset[str]:
        view = self.views.get(view_id)
        if view is None:
            return frozenset()
        return frozenset(e for key in view.features for e in self.features[key].entities)

    def project(self, view_id: str, states: Mapping[str, str], attributes: Attributes | None = None) -> Model:
        model: Model = {}
        for key in self.views[view_id].features:
            value = self.features[key].value(states, attributes)
            if value is not None:
                model[key] = value
        return model
