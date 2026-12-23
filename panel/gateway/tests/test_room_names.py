"""No room row may show an entity ID or a device model as its name."""

from __future__ import annotations

import re
from typing import Any

import pytest

from panel_gateway.connected import (
    _FRONT_YARD_POSITIONS,
    _ROOM_CARDS,
    VIEW_IDS,
    load_policy,
    project_view,
)
from panel_gateway.device_controls import KNOWN_SHADE_SCENES
from panel_gateway.lan_controls import _SCENE_NAMES
from panel_gateway.room_facts import references
from panel_gateway.room_names import NAMES
from tests.test_connected import _item, binding
from tests.test_room_cards import _GROUPS

# An ID, or a word that only a device's maker or its Home Assistant integration would write.
UNREADABLE = re.compile(
    r"_|\d{3,}|\b0\d\b|inovelli|shelly|generac|gateway|on off|dimmer|sensor (?:temp|hum|occ)|open closed|view plus|wave (?:plus|mini)|"
    r"\bg[3-6]\b|ai pro|\bptz\b|transport|\bhue (?!iris)|ecobee (?:temp|hum|target)|parts", re.IGNORECASE,
)


def known(view_id: str) -> list[str]:
    """Every entity this room can bind: tiles, summary readings and named rows."""
    return list(dict.fromkeys([
        *(entity for view, entity in _ROOM_CARDS if view == view_id), *references(view_id),
        *(entity for view, entity in NAMES if view == view_id),
    ]))


def awkward(entity: str) -> str:
    """The name Home Assistant gives when nobody chose one: an ID, or an ID and a reading."""
    name = entity.partition(".")[2]
    device, _, reading = name.rpartition("_")
    return f"{device} {reading.title()}" if device and entity.startswith(("sensor.", "binary_sensor.")) else name


@pytest.mark.parametrize("view_id", VIEW_IDS[1:])
def test_every_known_room_row_has_a_readable_name(view_id: str) -> None:
    data = binding()
    entities = known(view_id)
    assert entities
    data["views"][view_id] = [
        _item(f"row_{n:03d}", entity, _GROUPS[entity.partition(".")[0]], label=awkward(entity)[:80]) for n, entity in enumerate(entities)
    ]
    model = project_view(load_policy(data), view_id, {}, {})
    names: list[Any] = [row["label"] for row in model.values()]
    assert len(names) == len(entities)
    assert not [name for name in names if UNREADABLE.search(name)]
    # The rule itself must catch what the binding brought.
    assert any(UNREADABLE.search(awkward(entity)) for entity in entities)


def test_every_known_shade_scene_has_a_room_name() -> None:
    families = {re.sub(r"^scene\.(?:laundry|upstairs)_gateway_|_(?:tilt_open|open|close|privacy)$", "", scene) for _, scene in KNOWN_SHADE_SCENES}
    assert families <= set(_SCENE_NAMES)
    assert not [name for name in _SCENE_NAMES.values() if UNREADABLE.search(name)]


def test_front_yard_lights_have_their_own_different_names() -> None:
    yard = {entity: name for (view, entity), name in NAMES.items() if view == "rooms/front-yard"}
    assert set(yard) == set(_FRONT_YARD_POSITIONS)
    assert len(set(yard.values())) == len(yard) == 19
    assert yard["light.front_yard_left_hue_lily_03"] == "Left Lily 3"


def test_an_unlisted_row_never_shows_an_id_and_a_chosen_name_stays() -> None:
    data = binding()
    data["views"]["rooms/shed"] = [
        _item("row_a", "sensor.garden_probe_01_humidity", "sensors", label="garden_probe_01 Humidity"),
        _item("row_b", "sensor.garden_probe_02", "sensors", label="garden_probe_02"),
        _item("row_c", "sensor.garden_probe_03", "sensors", label="Tom_s probe"),
    ]
    model = project_view(load_policy(data), "rooms/shed", {}, {})
    assert [row["label"] for row in model.values()] == ["Garden Probe 01 Humidity", "Garden Probe 02", "Tom_s probe"]
