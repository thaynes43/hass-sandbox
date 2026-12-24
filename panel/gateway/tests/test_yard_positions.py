"""The Front Yard model uses the public popup order and synthetic bindings and states."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.room_icons import _PATHS
from tests.test_connected import _item, binding

_VIEW = "rooms/front-yard"
_POPUP = (
    Path(__file__).resolve().parents[3]
    / "home-assistant/cards/wall-display/dock-bar/front-yard-popup.yaml"
)


@pytest.fixture(scope="module")
def yard_entities() -> list[str]:
    # Read the checked-in conditional entries without adding a YAML dependency.
    conditions = re.findall(
        r'^        conditions:\n          - entity: (light\.[a-z0-9_]+)\n            (state|state_not): "on"$',
        _POPUP.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    entities = list(dict.fromkeys(entity for entity, _ in conditions))
    assert len(entities) == 19
    assert sorted(conditions) == sorted((entity, state) for entity in entities for state in ("state", "state_not"))
    return entities


def test_yard_positions_follow_popup_order_independent_of_binding_and_state_order(yard_entities: list[str]) -> None:
    data = binding()
    data["views"][_VIEW] = [
        _item(f"row_{index}", entity, "lights", label="Lamp")
        for index, entity in enumerate(reversed(yard_entities))
    ]
    states = {entity: "on" for entity in yard_entities[::2] + yard_entities[1::2]}
    model = project_view(load_policy(data), _VIEW, states, {})
    assert [model[f"row_{index}"]["yard"] for index in range(19)] == list(range(19, 0, -1))
    assert all(type(row["yard"]) is int for row in model.values())
    wire = json.dumps(model)
    assert all(entity not in wire for entity in yard_entities)


@pytest.mark.parametrize("state", [None, "unknown", "unavailable", "off"])
def test_a_bound_position_survives_missing_or_unavailable_state(yard_entities: list[str], state: str | None) -> None:
    entity = yard_entities[11]
    data = binding()
    data["views"][_VIEW] = [_item("lamp", entity, "lights", ["brightness"])]
    states = {} if state is None else {entity: state}
    model = project_view(load_policy(data), _VIEW, states, {entity: {"brightness": 20, "yard": 1}})
    assert model == {"lamp": {
        "label": "Left Calla 3",
        "group": "lights",
        "kind": "light",
        "state": "off" if state == "off" else None,
        "attributes": {"brightness": 20} if state == "off" else {},
        "yard": 12,
        "icon": _PATHS["flower"],  # The list beside the map draws it on the light's tile.
    } | ({"said": {"value": "Off", "detail": "", "tone": "idle"}, "facts": [["Brightness", "8%"]]} if state == "off" else {})}


def test_yard_positions_require_exact_entity_view_and_group_in_binding(yard_entities: list[str]) -> None:
    mapped, unbound = yard_entities[:2]
    other_light = f"{mapped}_extra"
    same_name_switch = "switch." + mapped.partition(".")[2]
    data = binding()
    data["views"][_VIEW] = [
        _item("wrong_group", mapped, "switches"),
        _item("other_light", other_light, "lights"),
        _item("wrong_domain", same_name_switch, "lights"),
    ]
    data["views"]["rooms/shed"] = [_item("wrong_view", mapped, "lights")]
    policy = load_policy(data)
    states = {entity: "on" for entity in (mapped, unbound, other_light, same_name_switch)}
    yard = project_view(policy, _VIEW, states, {})
    assert set(yard) == {"wrong_group", "other_light", "wrong_domain"}
    assert all(row["state"] == "on" and "yard" not in row for row in yard.values())
    assert "yard" not in project_view(policy, "rooms/shed", states, {})["wrong_view"]
    assert unbound not in policy.entity_ids
