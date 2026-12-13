"""Connected read-only policy (OP1119): the private binding of views to HA entities.

The binding is supplied at runtime from outside the repository. Its shape is exactly::

    {"version": 1, "views": {"home": [item, ...], "rooms/shed": [...], ...}}

with all 13 views present and non-empty, and each item exactly
``{"id", "entity", "label", "group", "attributes"}``. The model is flat: each key
is an opaque feature ID, each value ``{label, group, kind, state, attributes}``.
There are no actions. Errors carry a fixed reason only, never configuration or
state values, so nothing private reaches a log.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from panel_gateway.policy import (
    Attributes,
    AttributeValue,
    FeatureSpec,
    Policy,
    PolicyError,
    Profile,
    ViewSpec,
)
from panel_gateway.upstream import attribute_value

PROFILE_ID = "everyday"

ROOM_SLUGS: tuple[str, ...] = (
    "shed",
    "front-yard",
    "back-yard",
    "driveway-garage",
    "entrance",
    "kitchen-dining",
    "living-room",
    "study-foyer",
    "primary",
    "cloffice",
    "kids-bedrooms",
    "bed-bath-beyond",
)
VIEW_IDS: tuple[str, ...] = ("home", *(f"rooms/{slug}" for slug in ROOM_SLUGS))

HOME_GROUPS = frozenset(
    {
        "weather",
        "music",
        "notifications",
        "garage",
        "locks",
        "cameras",
        "climate",
        "countdown",
        "timers",
        "lunch",
        "schedule",
        "board",
        "calendar",
        "movies",
        "photos",
        "health",
    }
)
ROOM_GROUPS = frozenset({"lights", "switches", "climate", "sensors", "covers", "media", "doors", "fans", "scenes"})
ATTRIBUTE_KEYS = frozenset(
    {
        "unit_of_measurement",
        "temperature",
        "current_temperature",
        "current_humidity",
        "humidity",
        "brightness",
        "percentage",
        "current_position",
        "media_title",
        "media_artist",
        "volume_level",
        "message",
        "start_time",
        "end_time",
        "remaining",
        "finishes_at",
        "duration",
        "device_class",
        "hvac_action",
    }
)

MAX_ITEMS_PER_VIEW = 128
MAX_LABEL_LEN = 80
MAX_ENTITY_LEN = 255
_ITEM_KEYS = frozenset({"id", "entity", "label", "group", "attributes"})
_FEATURE_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# Home Assistant's own entity ID rule: lowercase domain and object ID, no leading,
# trailing or doubled underscores.
_ENTITY_ID = re.compile(r"^(?!.+__)(?!_)[\da-z_]+(?<!_)\.(?!_)[\da-z_]+(?<!_)$")
_NO_STATE = frozenset({"unavailable", "unknown"})
_HTML_OR_URL = re.compile(r"<\s*[A-Za-z/!?]|://|&#|&[A-Za-z]+;")
_BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


@dataclass(frozen=True)
class ConnectedFeature(FeatureSpec):
    """One read-only display item: one HA entity, its label, group and attribute keys."""

    entity: str = ""
    label: str = ""
    group: str = ""
    kind: str = ""

    def value(self, states: Mapping[str, str], attributes: Attributes | None = None) -> dict[str, Any]:
        state = states.get(self.entity)
        attrs: dict[str, AttributeValue] = {}
        if not isinstance(state, str) or state in _NO_STATE:
            state = None  # unavailable or loading is never rendered as a reading
        if state is not None and attributes is not None:
            reported = attributes.get(self.entity, {})
            for key in sorted(self.attributes):
                if key in reported:
                    value = attribute_value(reported[key])
                    if value is not None:
                        attrs[key] = value
        return {"label": self.label, "group": self.group, "kind": self.kind, "state": state, "attributes": attrs}


def _no_project(states: Mapping[str, str]) -> None:
    return None  # ConnectedFeature.value replaces the generic projection


def _valid_label(label: object) -> bool:
    if not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL_LEN:
        return False
    if _HTML_OR_URL.search(label):
        return False
    for ch in label:
        if unicodedata.category(ch) in ("Cc", "Cs", "Co", "Cn", "Zl", "Zp") or ch in _BIDI_CONTROLS:
            return False
    return True


def _feature(view_id: str, item: object) -> ConnectedFeature:
    if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
        raise PolicyError("item_shape")
    feature_id, entity, label, group, attributes = (item[k] for k in ("id", "entity", "label", "group", "attributes"))
    if not isinstance(feature_id, str) or not _FEATURE_ID.match(feature_id):
        raise PolicyError("item_id")
    if not isinstance(entity, str) or len(entity) > MAX_ENTITY_LEN or not _ENTITY_ID.match(entity):
        raise PolicyError("item_entity")
    if not _valid_label(label) or label == entity:
        raise PolicyError("item_label")
    groups = HOME_GROUPS if view_id == "home" else ROOM_GROUPS
    if not isinstance(group, str) or group not in groups:
        raise PolicyError("item_group")
    if (
        not isinstance(attributes, list)
        or not all(isinstance(a, str) and a in ATTRIBUTE_KEYS for a in attributes)
        or len(set(attributes)) != len(attributes)
    ):
        raise PolicyError("item_attributes")
    return ConnectedFeature(
        key=feature_id,
        entities=frozenset({entity}),
        project=_no_project,
        attributes=frozenset(attributes),
        entity=entity,
        label=label,
        group=group,
        kind=entity.split(".", 1)[0],
    )


def load_policy(data: object) -> Policy:
    """Validate the private binding and build the read-only policy; reject anything else."""
    if not isinstance(data, dict) or set(data) != {"version", "views"}:
        raise PolicyError("policy_shape")
    version = data["version"]
    if type(version) is not int or version != 1:
        raise PolicyError("policy_version")
    views_data = data["views"]
    if not isinstance(views_data, dict) or set(views_data) != set(VIEW_IDS):
        raise PolicyError("policy_views")
    features: dict[str, ConnectedFeature] = {}
    views: dict[str, ViewSpec] = {}
    for view_id in VIEW_IDS:
        items = views_data[view_id]
        if not isinstance(items, list) or not items or len(items) > MAX_ITEMS_PER_VIEW:
            raise PolicyError("view_items")
        keys: list[str] = []
        for item in items:
            feature = _feature(view_id, item)
            if feature.key in features:
                raise PolicyError("duplicate_id")
            features[feature.key] = feature
            keys.append(feature.key)
        views[view_id] = ViewSpec(view_id, tuple(keys))
    entity_ids = {f.entity for f in features.values()}
    if any(f.label in entity_ids for f in features.values()):
        raise PolicyError("item_label")
    profiles = {PROFILE_ID: Profile(PROFILE_ID, frozenset(views))}
    return Policy(features=features, views=views, profiles=profiles)


def project_view(
    policy: Policy,
    view_id: str,
    states: Mapping[str, str],
    attributes: Mapping[str, Mapping[str, object]],
) -> dict[str, Any]:
    """The view's flat model from HA states and attributes, exactly as the gateway sends it.

    Every declared feature is present; a missing, unavailable or unknown entity has
    ``state: None`` and no attributes. Only the feature's allowlisted attribute keys
    with bounded scalar values appear.
    """
    if view_id not in policy.views:
        raise PolicyError("unknown_view")
    clean: dict[str, dict[str, AttributeValue]] = {}
    for entity, attrs in attributes.items():
        kept = {k: v for k, v in ((k, attribute_value(raw)) for k, raw in attrs.items()) if v is not None}
        clean[entity] = kept
    return policy.project(view_id, states, clean)
