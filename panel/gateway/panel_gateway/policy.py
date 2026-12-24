"""Feature declarations, views and per-display profiles.

The gateway only reads entities a feature declares and only dispatches the fixed
service calls an action declares. Anything not declared here does not exist.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

# ``percent`` is an opt-in whole number 0..100 (never a bool), for bounded level steps.
ArgKind = Literal["bool", "percent"]
Model = dict[str, Any]
AttributeValue = str | int | float | bool
Attributes = Mapping[str, Mapping[str, object]]
Eligible = Callable[[Mapping[str, Any], str], bool]
Admit = Callable[[Mapping[str, Any], Any], bool]
ObservationConfirm = Callable[[Mapping[str, Any], Any, str | None, Mapping[str, object]], bool]

# The only service that may carry data, and the only data it may carry (OP1228).
VOLUME_SET = ("media_player", "volume_set")

# Unusable raw states, except the explicit never-fired scene opt-in for unknown.
_NO_USABLE_STATE = frozenset({"", "unavailable", "unknown"})

# Internal attribute key under which the upstream keeps an entity's validated HA
# last-changed time, in whole epoch seconds (OP1291). It is never a wire key and never
# an HA attribute key: the upstream writes it only from the compact top-level ``lc``, only
# for ``Policy.last_changed_entities``, and no merge or removal of HA attributes touches it.
LAST_CHANGED_MARKER = "\x00last_changed"
# Plausible last-changed bounds in epoch seconds: 2000-01-01 up to 2100-01-01 UTC.
# HA milliseconds and anything implausible fall outside and are rejected.
_LAST_CHANGED_MIN = 946_684_800
_LAST_CHANGED_MAX = 4_102_444_800


def last_changed_seconds(raw: object) -> int | None:
    """Whole epoch seconds from a bounded, plausible, positive finite number; else ``None``.

    Booleans, strings and milliseconds are rejected; fractions are truncated.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not _LAST_CHANGED_MIN <= raw < _LAST_CHANGED_MAX:
        return None
    return int(raw)


class PolicyError(Exception):
    """A declaration is invalid, or a request falls outside the declarations."""


@dataclass(frozen=True)
class ServiceCall:
    domain: str
    service: str
    entity_id: str
    # Opt-in fixed payload, only for ``media_player.volume_set``: HA's ``volume_level``
    # (0.0..1.0). Each allowed level is its own declared call, so the allowlist stays
    # exact; nothing a display sends is forwarded.
    volume_level: float | None = None

    @property
    def well_formed(self) -> bool:
        """``volume_level`` is present exactly on ``volume_set``, as a float in 0.0..1.0."""
        if (self.domain, self.service) != VOLUME_SET:
            return self.volume_level is None
        level = self.volume_level
        return type(level) is float and math.isfinite(level) and 0.0 <= level <= 1.0

    def service_data(self) -> dict[str, float] | None:
        return None if self.volume_level is None else {"volume_level": self.volume_level}

    def data_for(self, _reported: Mapping[str, object]) -> dict[str, Any] | None:
        """The payload, given what HA reports of the target as the call goes out."""
        return self.service_data()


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
    # Opt-in (OP1228). ``admit`` judges the validated args against the feature's latest
    # projected value (HA's cached state and allowlisted attributes), at intake and again
    # just before dispatch; a missing value, a raise or anything but ``True`` refuses.
    # ``confirm_attributes`` are attribute keys a confirmation reads from the correlated
    # observation itself: only keys that observation's own event reported, never the cache.
    admit: Admit | None = None
    confirm_attributes: frozenset[str] = frozenset()
    # Opt-in serialization by bound entity across sessions. This confers
    # no authority and does not add to the allowed service payloads.
    reserve_target: bool = False
    # Opt-in for proofs such as a scene activation timestamp: the confirming
    # event must explicitly report the target state, never inherit it from cache.
    confirm_state: bool = False
    # Only a compiler-whitelisted, never-fired scene and an entry lock opt in. Unavailable,
    # uninitialised and missing targets still cannot receive any call.
    allow_unknown: bool = False
    # Optional action-specific observation window; None retains the gateway limit.
    confirm_timeout: float | None = None
    # Optional proof using the dispatch-time value and this event's explicit
    # state/declared attributes. It never borrows attributes from the live cache.
    confirm_observation: ObservationConfirm | None = None
    # Optional, for a call that may leave the target exactly as HA already reports it, such
    # as Stop on a shade at rest: no later event can then prove it. It judges only the value
    # at dispatch. When True, HA's acceptance of the call is the whole confirmation.
    settled: Callable[[Any], bool] | None = None
    # Opt-in for a command that several states permit but that was meant for the one it was
    # given on: it is refused when HA reports another state before it goes out.
    same_state: bool = False
    # Opt-in for a command that must not come late: it is refused when it may have been held up on its
    # way from the display for longer than ``Limits.command_age``.
    timely: bool = False
    # Opt-in for a target that can take longer than HA keeps the call's context, which is 5 s.
    # ``arrived(args, state, attributes)`` says whether it stands where it was sent, with the
    # ``confirm_attributes`` as they were at that report. It confirms a report after those 5 s.
    # With ``motion`` it has to be this command's own arrival: a report of that state with the
    # call's context starts it, and the next other state answers, as confirmed or as an error.
    arrived: Callable[[Mapping[str, Any], str | None, Mapping[str, object]], bool] | None = None
    motion: str | None = None

    def admits(self, args: Mapping[str, Any], value: Any) -> bool:
        """Whether ``admit`` allows the call against the feature's latest ``value``."""
        if self.admit is None:
            return True
        if value is None:
            return False
        try:
            return self.admit(args, value) is True
        except Exception:  # noqa: BLE001 - a broken rule refuses; it never dispatches
            return False

    def permits(self, args: Mapping[str, Any], state: str | None) -> bool:
        """Whether ``eligible`` allows the call on the target's raw ``state`` (``None``: unknown).

        Without a rule this is always True. With one, missing, empty or unavailable
        states refuse before the rule runs. Unknown also refuses unless the exact
        action opts in. A broken rule or anything but True refuses.
        """
        if self.eligible is None:
            return True
        unusable = _NO_USABLE_STATE - {"unknown"} if self.allow_unknown else _NO_USABLE_STATE
        if state is None or state in unusable:
            return False
        try:
            return self.eligible(args, state) is True
        except Exception:  # noqa: BLE001 - a broken rule refuses; it never dispatches
            return False

    def validate_args(self, args: object) -> Mapping[str, Any]:
        if not isinstance(args, dict) or set(args) != set(self.args):
            raise PolicyError("args_shape")
        for name, kind in self.args.items():
            value = args[name]
            if kind == "bool" and type(value) is not bool:
                raise PolicyError("args_type")
            if kind == "percent" and (type(value) is not int or not 0 <= value <= 100):
                raise PolicyError("args_type")
        return args

    def service_call(self, args: Mapping[str, Any]) -> ServiceCall:
        call = self.resolve(args)
        if not isinstance(call, ServiceCall) or call not in self.allowed_calls:
            raise PolicyError("service_not_allowed")
        return call


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    entities: frozenset[str]
    project: Callable[[Mapping[str, str]], Any]
    actions: tuple[ActionSpec, ...] = ()
    attributes: frozenset[str] = frozenset()  # HA attribute keys this feature may read
    # Opt-in (OP1291): the upstream keeps this feature's entities' validated HA ``lc``.
    last_changed: bool = False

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
            if key != feature.key or not feature.entities or LAST_CHANGED_MARKER in feature.attributes:
                raise PolicyError("feature_declaration")
            for action in feature.actions:
                if action.action_id in actions or action.feature != key or not action.allowed_calls:
                    raise PolicyError("action_declaration")
                timeout = action.confirm_timeout
                if timeout is not None and (
                    type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 120
                ):
                    raise PolicyError("action_confirmation_timeout")
                if any(call.entity_id not in feature.entities for call in action.allowed_calls):
                    raise PolicyError("action_target_undeclared")
                if not all(call.well_formed for call in action.allowed_calls):
                    raise PolicyError("action_declaration")
                if not action.confirm_attributes <= feature.attributes:
                    raise PolicyError("action_attributes_undeclared")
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
    def last_changed_entities(self) -> frozenset[str]:
        """Entities whose HA last-changed time the upstream may keep: opted-in features only."""
        return frozenset(e for f in self.features.values() if f.last_changed for e in f.entities)

    @property
    def confirm_attributes(self) -> Mapping[str, frozenset[str]]:
        """Per action target, the attribute keys its confirmations read from observations."""
        keys: dict[str, frozenset[str]] = {}
        for action in self.actions.values():
            if action.confirm_attributes:
                for call in action.allowed_calls:
                    keys[call.entity_id] = keys.get(call.entity_id, frozenset()) | action.confirm_attributes
        return keys

    @property
    def confirm_state_entities(self) -> frozenset[str]:
        """Targets whose confirmation observations require an explicit state field."""
        return frozenset(call.entity_id for action in self.actions.values() if action.confirm_state for call in action.allowed_calls)

    @property
    def unknown_calls(self) -> frozenset[ServiceCall]:
        """Exact never-fired scene calls whose declarations permit an unknown state."""
        return frozenset(call for action in self.actions.values() if action.allow_unknown for call in action.allowed_calls)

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
