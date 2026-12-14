"""Turn a reviewed private dashboard inventory into read-only gateway bindings."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOMS = (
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
VIEWS = ("home", *("rooms/" + room for room in ROOMS))
HOME = frozenset(
    [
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
    ]
)
ROOM = frozenset(
    [
        "lights",
        "switches",
        "climate",
        "sensors",
        "covers",
        "media",
        "doors",
        "fans",
        "scenes",
    ]
)
ATTRIBUTES = {
    "sensor": ["unit_of_measurement", "device_class"],
    "binary_sensor": ["device_class"],
    "media_player": ["media_title", "media_artist", "volume_level"],
    "climate": [
        "temperature",
        "current_temperature",
        "target_temp_low",
        "target_temp_high",
        "current_humidity",
        "hvac_action",
    ],
    "light": ["brightness"],
    "fan": ["percentage"],
    "cover": ["current_position", "device_class"],
    "weather": ["temperature", "humidity"],
    "timer": ["remaining", "finishes_at", "duration"],
    "calendar": ["message", "start_time", "end_time"],
}
DOMAINS = frozenset(ATTRIBUTES) | frozenset(
    [
        "camera",
        "image",
        "input_boolean",
        "input_select",
        "input_text",
        "input_datetime",
        "lock",
        "scene",
        "switch",
    ]
)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def compile_views(inventory: dict[str, Any]) -> dict[str, Any]:
    """Only the approved view, entity, group and label fields can enter the artifact."""
    source = inventory["source"]
    labels = inventory["labels"]
    if set(source) != set(VIEWS) or not isinstance(labels, dict):
        raise ValueError("unexpected inventory")
    views: dict[str, list[dict[str, Any]]] = {}
    for view in VIEWS:
        entries = source[view]
        if not isinstance(entries, dict) or not 1 <= len(entries) <= 128:
            raise ValueError("invalid view size")
        features = views[view] = []
        for entity, group in entries.items():
            if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity):
                raise ValueError("invalid reference")
            domain, name = entity.split(".")
            if domain not in DOMAINS or group not in (HOME if view == "home" else ROOM):
                raise ValueError("unapproved domain or group")
            label = labels.get(entity) or name.replace("_", " ").title()
            if not isinstance(label, str) or not label.strip() or len(label) > 80:
                raise ValueError("invalid label")
            if not label.isprintable() or any(
                x in label for x in ("<", ">", "://", entity)
            ):
                raise ValueError("unsafe label")
            # Stable across view reordering and label changes. IDs convey no authority.
            digest = hashlib.sha256(f"{view}/{entity}".encode()).hexdigest()[:24]
            features.append(
                {
                    "id": f"item_{digest}",
                    "entity": entity,
                    "label": label.strip(),
                    "group": group,
                    "attributes": ATTRIBUTES.get(domain, []),
                }
            )
    return {"version": 1, "views": views}


def write_private(target: Path, artifact: dict[str, Any]) -> None:
    if not target.is_absolute() or (
        Path(__file__).resolve().parents[2] in target.resolve().parents
    ):
        raise ValueError("use a private absolute path outside the repository")
    with os.fdopen(
        os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as out:
        json.dump(artifact, out, ensure_ascii=False)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise ValueError
        inventory = json.load(sys.stdin, object_pairs_hook=_unique)
        artifact = compile_views(inventory)
        write_private(Path(sys.argv[1]), artifact)
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        print(
            "Check the private inventory and choose a new private output path.",
            file=sys.stderr,
        )
        return 1
    views = artifact["views"]
    print(f"{len(views)} views, {sum(map(len, views.values()))} bindings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
