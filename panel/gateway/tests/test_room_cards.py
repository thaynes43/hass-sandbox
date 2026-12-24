"""Curated room cards annotate existing exact bindings without adding readable data."""

from __future__ import annotations

import json
from typing import Any

import pytest

from panel_gateway.art_reference import COVER_KEYS
from panel_gateway.climate_facts import READS as CLIMATE_READS
from panel_gateway.climate_facts import climate_reading
from panel_gateway.connected import _ROOM_CARDS, VIEW_IDS, load_policy, project_view
from panel_gateway.device_controls import KNOWN_SHADE_SCENES, KNOWN_SHADES
from panel_gateway.media_track import TRACK_KEYS
from panel_gateway.room_exterior import ROOMS as EXTERIOR_ROOMS
from panel_gateway.room_facts import glance_fact, glance_words
from panel_gateway.room_icons import room_icon
from panel_gateway.room_main import ROOMS as MAIN_ROOMS
from panel_gateway.room_shades import SHADE_PRESETS
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS_ROOMS
from tests.fakes import settle
from tests.harness import Harness, async_test, of_type
from tests.test_connected import _item, binding

ROOMS = {**EXTERIOR_ROOMS, **MAIN_ROOMS, **UPSTAIRS_ROOMS}
_GROUPS = {
    "binary_sensor": "sensors",
    "climate": "climate",
    "cover": "covers",
    "fan": "fans",
    "light": "lights",
    "lock": "doors",
    "media_player": "media",
    "sensor": "sensors",
    "switch": "switches",
}
_KITCHEN = "rooms/kitchen-dining"
_SHARED_LIGHT = "light.downstairs_kitchen_back_yard_spotlight"
_EBIKE = "switch.shed_ebike_power_switch"
_OLD_EBIKE = "switch.upstairs_cloffice_fridge_power_switch"


def _room(view_id: str) -> list[dict[str, Any]]:
    return [
        _item(f"card_{n:02d}", entity, _GROUPS[entity.partition(".")[0]], label="Synthetic label")
        for n, (entity, _, _) in enumerate(ROOMS[view_id])
    ]


def test_public_tables_have_unique_view_entity_pairs_and_contiguous_orders() -> None:
    tables = (EXTERIOR_ROOMS, MAIN_ROOMS, UPSTAIRS_ROOMS)
    assert sum(len(table) for table in tables) == len(ROOMS) == 11
    assert set(ROOMS) == set(VIEW_IDS[1:]) - {"rooms/front-yard"}
    assert sum(len(cards) for cards in ROOMS.values()) == len(_ROOM_CARDS) == 132
    for view_id, cards in ROOMS.items():
        assert len({entity for entity, _, _ in cards}) == len(cards)
        assert [_ROOM_CARDS[view_id, entity] for entity, _, _ in cards] == [
            (label, section, order)
            for order, (_, section, label) in enumerate(cards, start=1)
        ]
        assert all(label and len(label) <= 80 and len(section) <= 80 for _, section, label in cards)


def test_shed_uses_current_ebike_ids_without_old_aliases() -> None:
    assert EXTERIOR_ROOMS["rooms/shed"][:2] == (
        ("sensor.shed_ebike_power_switch_electric_consumption_w", "", "E-Bike Consumption"),
        (_EBIKE, "", "E-Bike"),
    )
    assert not any("upstairs_cloffice_fridge_power_switch" in entity for _, entity in _ROOM_CARDS)


@pytest.mark.parametrize("view_id", tuple(ROOMS))
def test_exact_cards_keep_keys_order_scope_and_empty_sections(view_id: str) -> None:
    data = binding()
    items = _room(view_id)
    data["views"][view_id] = items[::-1]
    policy = load_policy(data)
    model = project_view(policy, view_id, {}, {})
    assert tuple(model) == tuple(item["id"] for item in items[::-1])
    assert policy.views[view_id].features == tuple(model)
    assert policy.entity_ids == {
        "sensor.synthetic_temp", "sensor.synthetic_missing", "light.synthetic_lamp",
        *(entity for entity, _, _ in ROOMS[view_id]),
    }
    assert not policy.actions and not policy.allowed_calls
    for n, (entity, section, label) in enumerate(ROOMS[view_id]):
        row = model[f"card_{n:02d}"]
        domain = entity.partition(".")[0]
        expected: dict[str, Any] = {
            "label": label, "group": _GROUPS[domain], "kind": domain,
            "state": None, "attributes": {}, "roomSection": section, "roomOrder": n + 1,
        }
        if (fact := glance_fact(view_id, domain, entity)) is not None:
            expected["glanceLabel"], expected["glanceOrder"] = fact
            words = glance_words(view_id, entity)
            assert words is not None
            expected["glanceText"] = words.phrase
            expected["glance"] = {"group": words.phrase.split(":")[0], "text": f"{fact[0]} Unavailable", "tone": "na"}
        if (icon := room_icon(view_id, entity)) is not None:
            expected["icon"] = icon
        if entity == "fan.primary_bedroom_fan_fan":
            expected["iconSwitch"] = True
        if domain == "climate":
            expected["details"] = climate_reading(label, "unavailable", {})  # It says that it has no reading.
        assert row == expected
        # A thermostat's modes, presets and limits are read for its details, a speaker's cover for its picture and
        # how far its track is for the line below the title. They are never attributes of the card.
        reads = {"climate": CLIMATE_READS, "media_player": TRACK_KEYS | {*COVER_KEYS}}
        assert policy.entity_attributes[entity] == reads.get(domain, frozenset())
    emitted = json.dumps(model)
    assert not any(
        json.dumps(entity) in emitted or json.dumps(entity.partition(".")[2]) in emitted
        for entity, _, _ in ROOMS[view_id]
    )


def test_a_shade_scene_names_the_shade_it_belongs_to_in_the_order_of_the_original() -> None:
    data = binding()
    view = "rooms/cloffice"
    scenes = [f"scene.upstairs_gateway_cloffice_{name}" for name in ("close", "privacy", "tilt_open", "open")]
    data["views"][view] = [
        *(_item(f"scene_{n}", entity, "scenes", label="Synthetic scene") for n, entity in enumerate(scenes)),
        _item("other", "scene.synthetic_movie_night", "scenes", label="Other scene"),
        _item("shade", "cover.cloffice_shade_combined", "covers", label="Synthetic shade"),
    ]
    model = project_view(load_policy(data), view, {}, {})
    assert {key: (row["shade"], row["shadeOrder"], row["shadeAction"]) for key, row in model.items() if "shade" in row} == {
        "scene_2": ("shade", 1, "tilt_open"), "scene_3": ("shade", 2, "open"),
        "scene_1": ("shade", 3, "privacy"), "scene_0": ("shade", 4, "close"),
    }
    # Without its own shade in the room, or with the shade bound twice, a scene stays an item of its own.
    for rows in (data["views"][view][:-1], [*data["views"][view], _item("again", "cover.cloffice_shade_combined", "covers")]):
        data["views"][view] = rows
        assert not any("shade" in row for row in project_view(load_policy(data), view, {}, {}).values())


def test_the_preset_table_covers_exactly_the_scenes_and_shades_that_can_be_granted() -> None:
    assert set(SHADE_PRESETS) == KNOWN_SHADE_SCENES
    assert {(view, shade) for (view, _), (shade, _, _) in SHADE_PRESETS.items()} <= KNOWN_SHADES
    places: dict[tuple[str, str], list[int]] = {}
    for (view, _), (shade, place, _) in SHADE_PRESETS.items():
        places.setdefault((view, shade), []).append(place)
    assert all(sorted(seen) == list(range(1, len(seen) + 1)) for seen in places.values())


def test_no_metadata_or_label_override_from_another_view_an_alias_or_a_repeat() -> None:
    data = binding()
    data["views"]["home"] = [_item("home_same", _SHARED_LIGHT, "climate", label="Home label")]
    data["views"]["rooms/primary"] = [
        _item("wrong_room", _SHARED_LIGHT, "lights", label="Other room label"),
    ]
    data["views"]["rooms/shed"] = [
        _item("old_alias", _OLD_EBIKE, "switches", label="Old label"),
        _item("current", _EBIKE, "switches", label="Current label"),
    ]
    data["views"][_KITCHEN] = [
        _item("duplicate_a", _SHARED_LIGHT, "lights", label="First label"),
        _item("duplicate_b", _SHARED_LIGHT, "lights", label="Second label"),
        _item("near_match", _SHARED_LIGHT + "_2", "lights", label="Near label"),
        _item("wrong_domain", "switch.downstairs_kitchen_back_yard_spotlight", "switches", label="Domain label"),
        _item("same_label", "light.synthetic_other", "lights", label="Backyard Spotlight"),
    ]
    policy = load_policy(data)
    for view_id in ("home", "rooms/primary", _KITCHEN):
        model = project_view(policy, view_id, {}, {})
        for item in data["views"][view_id]:
            assert model[item["id"]]["label"] == item["label"]
            assert "roomSection" not in model[item["id"]] and "roomOrder" not in model[item["id"]]
    shed = project_view(policy, "rooms/shed", {_OLD_EBIKE: "on", _EBIKE: "off"}, {})
    assert shed["old_alias"] == {
        "label": "Old label", "group": "switches", "kind": "switch", "state": "on", "attributes": {},
        "said": {"value": "On", "detail": "", "tone": "on"},
    }
    assert (shed["current"]["label"], shed["current"]["roomSection"], shed["current"]["roomOrder"]) == (
        "E-Bike", "", 2,
    )


def test_shared_entity_gets_only_its_own_room_label_section_and_order() -> None:
    data = binding()
    for view_id in (_KITCHEN, "rooms/back-yard"):
        data["views"][view_id] = [
            _item("kitchen_card" if view_id == _KITCHEN else "yard_card", _SHARED_LIGHT, "lights"),
        ]
    policy = load_policy(data)
    kitchen = project_view(policy, _KITCHEN, {_SHARED_LIGHT: "off"}, {})["kitchen_card"]
    yard = project_view(policy, "rooms/back-yard", {_SHARED_LIGHT: "off"}, {})["yard_card"]
    assert (kitchen["label"], kitchen["roomSection"], kitchen["roomOrder"]) == ("Backyard Spotlight", "Kitchen", 11)
    assert (yard["label"], yard["roomSection"], yard["roomOrder"]) == ("Back Yard Spotlight", "", 1)


@async_test
async def test_snapshot_and_diff_emit_curated_fields_without_identifiers_or_extra_slots() -> None:
    data = binding()
    data["views"]["rooms/shed"] = [_item("bike_card", _EBIKE, "switches", label="Synthetic label")]
    policy = load_policy(data)
    async with Harness(states={_EBIKE: "off"}, policy=policy) as h:
        client = await h.client(view="rooms/shed")
        (snap,) = client.drain()
        assert h.ha.subscriptions[-1] == [_EBIKE]
        assert snap["model"] == {
            "bike_card": {
                "label": "E-Bike", "group": "switches", "kind": "switch", "state": "off",
                "attributes": {}, "roomSection": "", "roomOrder": 2,
                "said": {"value": "Off", "detail": "", "tone": "idle"},
            },
        }
        h.ha.set_state(_EBIKE, "on")
        await settle()
        (diff,) = of_type(client.drain(), "diff")
        assert set(diff["changes"]) == {"bike_card"}
        assert diff["changes"]["bike_card"] == {
            **snap["model"]["bike_card"], "state": "on", "said": {"value": "On", "detail": "", "tone": "on"},
        }
        assert _EBIKE not in repr(snap) + repr(diff)
        assert _EBIKE.partition(".")[2] not in repr(snap) + repr(diff)
        home = await h.client(view="home")
        (home_snap,) = home.drain()
        assert "roomSection" not in repr(home_snap) and "roomOrder" not in repr(home_snap)
