"""Room glance labels and order (OP1337): the fixed table, the projection and the wire.

The table is checked against the checked-in UniFi Connect room cards. Every binding
label, state and attribute here is synthetic.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import room_facts
from panel_gateway.connected import VIEW_IDS, load_policy, project_view
from panel_gateway.room_exterior import ROOMS as EXTERIOR_ROOMS
from panel_gateway.room_facts import (
    LABEL_KEY,
    MAX_LABEL,
    MAX_ORDER,
    ORDER_KEY,
    ROOM_VIEWS,
    TEXT_KEY,
    glance_fact,
    glance_words,
    references,
)
from panel_gateway.room_glance import GLANCE_KEY
from panel_gateway.room_icons import ICON_KEY, room_icon
from panel_gateway.room_main import ROOMS as MAIN_ROOMS
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS_ROOMS
from panel_gateway.row_words import FACTS, SAID, row_words
from tests.fakes import settle
from tests.harness import Harness, async_test, of_type
from tests.test_connected import _item, binding

_DOCK_CARDS = Path(__file__).resolve().parents[3] / "home-assistant/cards/unifi-connect/dock-bar"
_ROOM_CARDS = {
    "rooms/shed": "shed-page-card.yaml",
    "rooms/front-yard": "front-yard-page-card.yaml",
    "rooms/back-yard": "back-yard-page-card.yaml",
    "rooms/driveway-garage": "driveway-page-card.yaml",
    "rooms/entrance": "entrance-page-card.yaml",
    "rooms/kitchen-dining": "kitchen-page-card.yaml",
    "rooms/living-room": "livingroom-page-card.yaml",
    "rooms/study-foyer": "study-foyer-page-card.yaml",
    "rooms/primary": "primary-page-card.yaml",
    "rooms/cloffice": "cloffice-page-card.yaml",
    "rooms/kids-bedrooms": "kids-page-card.yaml",
    "rooms/bed-bath-beyond": "bbb-page-card.yaml",
}
_GROUPS = {
    "sensor": "sensors",
    "binary_sensor": "sensors",
    "cover": "covers",
    "lock": "doors",
    "media_player": "media",
    "light": "lights",
}
_SYNTHETIC_LABEL = "Synthetic row"
_KITCHEN = "rooms/kitchen-dining"
_LUX = "sensor.downstairs_kitchen_sink_inovelli_presence_illuminance"
_PLAYER = "media_player.kitchen"
_SPA_REFERENCE = "binary_sensor.westford_spa_transport_connection"
_SPA_CURRENT = "binary_sensor.back_yard_westford_spa_transport_connection"
_DIRECT_CARDS = {
    (view_id, entity): (label, section, order)
    for rooms in (EXTERIOR_ROOMS, MAIN_ROOMS, UPSTAIRS_ROOMS)
    for view_id, cards in rooms.items()
    for order, (entity, section, label) in enumerate(cards, start=1)
}


def _summary_references(filename: str) -> list[str]:
    """Entities the room card's summary reads, in order, without a YAML dependency."""
    text = (_DOCK_CARDS / filename).read_text(encoding="utf-8")
    blocks = re.findall(r"^    content: [|>][+-]?\n((?:      .*\n|\n)+)", text, re.MULTILINE)
    assert len(blocks) <= 1  # Each card has at most one Markdown summary.
    found = re.findall(r"\b(?:states|is_state)\(\s*(['\"])([a-z_]+\.[a-z0-9_]+)\1", blocks[0] if blocks else "")
    return list(dict.fromkeys(entity for _, entity in found))


def _room(view_id: str, *, reverse: bool = False) -> list[dict[str, Any]]:
    entities = references(view_id)
    items = [
        _item(f"row_{index:02d}", entity, _GROUPS[entity.split(".")[0]], label=_SYNTHETIC_LABEL)
        for index, entity in enumerate(entities)
    ]
    return items[::-1] if reverse else items


def _facts(row: dict[str, Any]) -> tuple[Any, Any]:
    return row.get(LABEL_KEY), row.get(ORDER_KEY)


# --- the table --------------------------------------------------------------------------


def test_card_map_covers_every_room_view_once() -> None:
    assert tuple(_ROOM_CARDS) == VIEW_IDS[1:]
    assert set(_ROOM_CARDS.values()) == {path.name for path in _DOCK_CARDS.glob("*-page-card.yaml")}


@pytest.mark.parametrize("view_id", VIEW_IDS[1:])
def test_rows_are_exactly_the_unifi_connect_summary_references_in_reading_order(view_id: str) -> None:
    expected = _summary_references(_ROOM_CARDS[view_id])
    assert list(references(view_id)) == expected
    assert (view_id in ROOM_VIEWS) is bool(expected)


def _summary_phrases(filename: str) -> list[tuple[str, str]]:
    """``(entity, phrase)`` read from the card's own summary, with units left to the display."""
    text = (_DOCK_CARDS / filename).read_text(encoding="utf-8").replace("&deg;", "°")
    found: list[tuple[str, str]] = []
    for heading, body in re.findall(r"<strong>(\w+)</strong>(.*?)(?=&nbsp;•|</p>)", text):
        for part in re.findall(r"(?:\{\{.*?\}\}|[^,{])+", body):
            slots = re.findall(r"\{\{ (.*?) \}\}", part)
            for slot in slots:
                match = re.search(r"\(\s*['\"]([a-z_]+\.[a-z0-9_]+)['\"]", slot)
                assert match is not None
                states = re.fullmatch(r"'(\w+)' if is_state\([^)]*'(\w+)'\) else (?:'(\w+)'|states\(.*)", slot)
                mark = "{}" if states is None else (
                    f"{{{states[1]}/{states[3]}}}" if states[3] else f"{{{states[2]}={states[1]}}}"
                )
                words = re.sub(r"\{\{.*\}\}", mark, part)
                words = re.sub(r"(?:°F| lx|%| ppm| ppb)(?= |$)", "", " ".join(words.split()))
                found.append((match[1], f"{heading}: {words}"))
    return found


@pytest.mark.parametrize("view_id", sorted(ROOM_VIEWS))
def test_phrases_are_the_cards_own_words(view_id: str) -> None:
    raw = {f"{domain}.{name}": phrase for domain, name, _, phrase in room_facts._ROOMS[view_id]}
    expected = dict(_summary_phrases(_ROOM_CARDS[view_id]))
    # The card writes both Foyer night lights as one unlabelled pair, "Off/On".
    for floor in ("downstairs", "upstairs"):
        entity = f"light.{floor}_foyer_night_light"
        if entity in expected:
            assert expected[entity] == "Foyer: Night Lights {}"
            expected[entity] = f"Foyer: {floor.title()} Night Light {{}}"
    assert raw == expected


@pytest.mark.parametrize(
    ("view_id", "entity", "said"),
    [
        ("rooms/back-yard", "binary_sensor.back_yard_ai_pro_is_dark", {"on": "Cameras: Dark", "off": "Cameras: Daylight"}),
        ("rooms/back-yard", _SPA_REFERENCE, {"on": "Systems: Spa Connected", "off": "Systems: Spa Offline"}),
        ("rooms/entrance", "binary_sensor.downstairs_entrance_inovelli_presence_occupancy", {"off": "Entrance: Vacant"}),
        ("rooms/driveway-garage", "binary_sensor.driveway_g6_pro_bullet_motion", {"off": "Driveway: Idle"}),
        ("rooms/bed-bath-beyond", "sensor.washer_current_status", {"end": "Laundry: Washer Ready", "run": "Laundry: Washer {}"}),
        ("rooms/primary", "sensor.primary_bathroom_vocs", {"12": "Bathroom: {} VOC", None: "Bathroom: {} VOC"}),
    ],
)
def test_words_name_only_the_states_the_card_names(view_id: str, entity: str, said: dict[str | None, str]) -> None:
    words = glance_words(view_id, entity)
    assert words is not None
    assert {state: words.text(state) for state in said} == said
    assert words.text(None) == words.phrase == words.text("on\n")


def test_a_finished_machine_says_ready_on_its_tile_and_in_the_summary() -> None:
    data = binding()
    washer = "sensor.washer_current_status"
    data["views"]["rooms/bed-bath-beyond"] = [_item("washer", washer, "sensors")]
    policy = load_policy(data)
    for state, shown in (("end", "Ready"), ("rinse", "rinse"), ("unavailable", None)):
        row = project_view(policy, "rooms/bed-bath-beyond", {washer: state}, {})["washer"]
        assert row["state"] == shown
        assert row[TEXT_KEY] == ("Laundry: Washer Ready" if state == "end" else "Laundry: Washer {}")
        said = {"end": "Washer Ready", "rinse": "Washer Rinse", "unavailable": "Washer Unavailable"}[state]
        assert row[GLANCE_KEY] == {"group": "Laundry", "text": said, "tone": "na" if shown is None else "idle"}


def test_front_yard_and_home_have_no_rows() -> None:
    assert ROOM_VIEWS == frozenset(VIEW_IDS[1:]) - {"rooms/front-yard"}
    assert references("rooms/front-yard") == () and references("home") == ()


def test_labels_are_short_plain_code_text_and_orders_are_contiguous() -> None:
    total = 0
    for view_id in sorted(ROOM_VIEWS):
        facts = [glance_fact(view_id, entity.split(".")[0], entity) for entity in references(view_id)]
        assert all(fact is not None for fact in facts)
        labels = [fact[0] for fact in facts if fact is not None]
        orders = [fact[1] for fact in facts if fact is not None]
        assert orders == list(range(1, len(orders) + 1)) and len(orders) <= MAX_ORDER == 12
        assert len(set(labels)) == len(labels)
        for label in labels:
            assert 1 <= len(label) <= MAX_LABEL == 26
            assert re.fullmatch(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*", label)
            assert "_" not in label and "." not in label and "/" not in label
        total += len(labels)
    assert total == 69


def test_reference_examples_resolve_to_their_fixed_facts() -> None:
    assert glance_fact("rooms/primary", "sensor", "sensor.primary_bedroom_wave_plus_temperature") == ("Bedroom temperature", 1)
    assert glance_fact("rooms/primary", "sensor", "sensor.primary_bedroom_wave_plus_carbon_dioxide") == ("Bedroom CO2", 2)
    assert glance_fact("rooms/primary", "sensor", "sensor.primary_bathroom_humidity") == ("Bathroom humidity", 4)
    assert glance_fact("rooms/primary", "sensor", "sensor.primary_bathroom_vocs") == ("Bathroom VOC", 5)
    assert glance_fact(
        "rooms/primary", "binary_sensor", "binary_sensor.upstairs_primary_closet_open_closed_sensor_open"
    ) == ("Closet", 6)
    assert glance_fact(_KITCHEN, "sensor", _LUX) == ("Kitchen light level", 1)
    assert glance_fact(_KITCHEN, "cover", "cover.kitchen_shade") == ("Kitchen shade", 2)
    assert glance_fact(_KITCHEN, "media_player", _PLAYER) == ("Kitchen Sonos", 3)
    garage = "rooms/driveway-garage"
    assert glance_fact(garage, "cover", "cover.ratgdov25i_4a0325_door") == ("Tesla door", 4)
    assert glance_fact(garage, "cover", "cover.ratgdov25i_dbfa50_door") == ("Wagoneer door", 5)
    assert glance_fact(garage, "lock", "lock.side_door_lock") == ("Side door lock", 6)


@pytest.mark.parametrize(
    ("view_id", "kind", "entity"),
    [
        ("home", "sensor", _LUX),
        ("rooms/primary", "sensor", _LUX),  # a real row, but of another room
        ("rooms/front-yard", "sensor", _LUX),
        ("rooms/unknown", "sensor", _LUX),
        (_KITCHEN, "binary_sensor", _LUX),  # domain does not match the row
        (_KITCHEN, "switch", "switch.kitchen"),  # same object ID as the player
        (_KITCHEN, "media_player", "media_player.kitchen_2"),
        (_KITCHEN, "media_player", "media_player.kitche"),
        (_KITCHEN, "sensor", _LUX.upper()),
        (_KITCHEN, "sensor", f" {_LUX}"),
        (_KITCHEN, "sensor", "sensor.kitchen_light_level"),
        (_KITCHEN, "sensor", None),
        (_KITCHEN, None, _LUX),
        (None, "sensor", _LUX),
        ((_KITCHEN,), "sensor", _LUX),
        (_KITCHEN, "sensor", 7),
    ],
)
def test_anything_but_an_exact_room_domain_and_entity_has_no_fact(view_id: object, kind: object, entity: object) -> None:
    assert glance_fact(view_id, kind, entity) is None


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        ({"home": (("sensor", "a", "Label", "Room: {}"),)}, "room_facts_view"),
        ({"rooms/a": ()}, "room_facts_view"),
        ({"rooms/a": tuple(("sensor", f"a{n}", f"Label {n}", "Room: {}") for n in range(13))}, "room_facts_view"),
        ({"rooms/a": (("switch", "a", "Label", "Room: {}"),)}, "room_facts_entity"),
        ({"rooms/a": (("sensor", "a.b", "Label", "Room: {}"),)}, "room_facts_entity"),
        ({"rooms/a": (("sensor", "a__b", "Label", "Room: {}"),)}, "room_facts_entity"),
        ({"rooms/a": (("sensor", "a", "x" * 27, "Room: {}"),)}, "room_facts_label"),
        ({"rooms/a": (("sensor", "a", "Twenty seven characters xxx", "Room: {}"),)}, "room_facts_label"),
        ({"rooms/a": (("sensor", "a", "sensor.a", "Room: {}"),)}, "room_facts_label"),
        ({"rooms/a": (("sensor", "a", "Café", "Room: {}"),)}, "room_facts_label"),
        ({"rooms/a": (("sensor", "a", "Label", "Room: {}"), ("sensor", "b", "Label", "Room: {}"))}, "room_facts_label"),
        ({"rooms/a": (("sensor", "a", "Label", "Room: {}"), ("sensor", "a", "Other", "Room: {}"))}, "room_facts_repeat"),
        ({"rooms/a": (("sensor", "a", "Label", "Room {}"),)}, "room_facts_phrase"),
        ({"rooms/a": (("sensor", "a", "Label", "Room: value"),)}, "room_facts_phrase"),
        ({"rooms/a": (("sensor", "a", "Label", "Room: {} <b>"),)}, "room_facts_phrase"),
        ({"rooms/a": (("sensor", "a", "Label", "Room: {Open/Closed}"),)}, "room_facts_phrase"),
    ],
)
def test_a_malformed_table_fails_closed_with_a_fixed_reason(rows: dict[str, Any], reason: str) -> None:
    with pytest.raises(ValueError, match=f"^{reason}$"):
        room_facts._index(rows)


# --- the projection ---------------------------------------------------------------------


@pytest.mark.parametrize("view_id", sorted(ROOM_VIEWS))
def test_bound_rows_gain_exact_fact_and_direct_card_fields_in_any_binding_order_and_state(view_id: str) -> None:
    data = binding()
    data["views"][view_id] = _room(view_id, reverse=True)
    policy = load_policy(data)
    entities = references(view_id)
    for states in ({}, {entity: "unavailable" for entity in entities}, {entity: "on" for entity in entities}):
        model = project_view(policy, view_id, states, {})
        assert len(model) == len(entities)
        for index, entity in enumerate(entities):
            row = model[f"row_{index:02d}"]
            domain = entity.split(".")[0]
            assert _facts(row) == glance_fact(view_id, domain, entity)
            assert row[ORDER_KEY] == index + 1 and type(row[ORDER_KEY]) is int
            expected: dict[str, Any] = {
                "label": row[LABEL_KEY],  # The fixed name also replaces the binding's own.
                "group": _GROUPS[domain],
                "kind": domain,
                "state": "on" if states.get(entity) == "on" else None,
                "attributes": {},
            }
            if (card := _DIRECT_CARDS.get((view_id, entity))) is not None:
                expected["label"], expected["roomSection"], expected["roomOrder"] = card
            words = glance_words(view_id, entity)
            assert words is not None
            assert row[TEXT_KEY] == words.text(expected["state"])
            group, phrase = words.text(expected["state"]).split(": ")
            said = row[GLANCE_KEY]
            assert set(said) == {"group", "text", "tone"} and said["group"] == group
            if expected["state"] is None:
                assert said["text"] == f"{row[LABEL_KEY]} Unavailable" and said["tone"] == "na"
            elif domain in ("sensor", "light", "media_player"):
                assert said["text"] == phrase.replace("{}", "On")
            if (icon := room_icon(view_id, entity)) is not None:
                expected[ICON_KEY] = icon
            assert {key: value for key, value in row.items() if key not in (LABEL_KEY, ORDER_KEY, TEXT_KEY, GLANCE_KEY, SAID)} == expected
            assert row.get(SAID) == row_words(expected)
        served = json.dumps(model)
        assert not any(entity in served or entity.split(".")[1] in served for entity in entities)
        assert "://" not in served


def test_existing_fields_of_a_matched_row_are_unchanged() -> None:
    plain, matched = binding(), binding()
    attributes = ["unit_of_measurement", "device_class"]
    plain["views"][_KITCHEN] = [_item("row_a", "sensor.synthetic_lux", "sensors", attributes, "Synthetic lux")]
    matched["views"][_KITCHEN] = [_item("row_a", _LUX, "sensors", attributes, "Synthetic lux")]
    reported = {"unit_of_measurement": "lx", "device_class": "illuminance", "friendly_name": "Synthetic"}
    before = project_view(load_policy(plain), _KITCHEN, {"sensor.synthetic_lux": "12"}, {"sensor.synthetic_lux": reported})
    after = project_view(load_policy(matched), _KITCHEN, {_LUX: "12"}, {_LUX: reported})
    assert before["row_a"] == {
        "label": "Synthetic lux", "group": "sensors", "kind": "sensor", "state": "12",
        "attributes": {"unit_of_measurement": "lx", "device_class": "illuminance"},
        SAID: {"value": "12 lx", "detail": "", "tone": "idle"}, FACTS: [["Unit", "lx"], ["Type", "Illuminance"]],
    }
    assert after["row_a"] == before["row_a"] | {"label": "Kitchen light level", LABEL_KEY: "Kitchen light level", ORDER_KEY: 1} | {
        TEXT_KEY: "Kitchen: {}", GLANCE_KEY: {"group": "Kitchen", "text": "12 lx", "tone": "idle"},
    }
    assert list(after["row_a"])[:5] == list(before["row_a"])[:5]


@pytest.mark.parametrize(
    ("entities", "winner"),
    [
        ((_SPA_CURRENT,), 0),
        ((_SPA_REFERENCE,), 0),
        ((_SPA_REFERENCE, _SPA_CURRENT), 1),
        ((_SPA_CURRENT, _SPA_REFERENCE), 0),
        ((_SPA_REFERENCE, _SPA_CURRENT, _SPA_CURRENT), None),
        ((_SPA_REFERENCE, _SPA_REFERENCE), None),
        ((_SPA_REFERENCE, _SPA_REFERENCE, _SPA_CURRENT), 2),
        (("binary_sensor.haynes_spa_transport_connection",), None),
    ],
)
def test_back_yard_selects_one_exact_spa_connection(entities: tuple[str, ...], winner: int | None) -> None:
    view_id = "rooms/back-yard"
    data = binding()
    data["views"][view_id] = [_item(f"spa_{i}", entity, "sensors") for i, entity in enumerate(entities)]
    policy = load_policy(data)
    assert policy.view_entities(view_id) == set(entities)
    states = {_SPA_CURRENT: "on"}  # The card's reference has no state in this installation.
    rows = project_view(policy, view_id, states, {})
    facts = {key: _facts(row) for key, row in rows.items() if LABEL_KEY in row or ORDER_KEY in row}
    assert facts == ({} if winner is None else {f"spa_{winner}": ("Spa connection", 7)})
    assert [rows[f"spa_{i}"]["state"] for i in range(len(entities))] == [states.get(entity) for entity in entities]


def test_spa_binding_in_another_view_does_not_select_the_back_yard_fact() -> None:
    view_id = "rooms/back-yard"
    data = binding()
    data["views"][view_id] = [_item("spa_reference", _SPA_REFERENCE, "sensors")]
    data["views"][_KITCHEN] = [_item("spa_current", _SPA_CURRENT, "sensors")]
    policy = load_policy(data)
    assert policy.view_entities(view_id) == {_SPA_REFERENCE}
    assert policy.view_entities(_KITCHEN) == {_SPA_CURRENT}
    states = {_SPA_CURRENT: "on"}
    assert _facts(project_view(policy, view_id, states, {})["spa_reference"]) == ("Spa connection", 7)
    assert _facts(project_view(policy, _KITCHEN, states, {})["spa_current"]) == (None, None)


@pytest.mark.parametrize("state", ["unknown", "unavailable", None])
def test_bound_fact_distinguishes_unknown_from_unavailable_or_missing(state: str | None) -> None:
    data = binding()
    unlisted = "sensor.synthetic_lux"
    attrs = ["unit_of_measurement", "device_class"]
    data["views"][_KITCHEN] = [
        _item("row_fact", _LUX, "sensors", attrs),
        _item("row_other", unlisted, "sensors", attrs),
    ]
    reported = {"unit_of_measurement": "lx", "device_class": "illuminance"}
    states = {entity: state for entity in (_LUX, unlisted)} if state is not None else {}
    rows = project_view(load_policy(data), _KITCHEN, states, {_LUX: reported, unlisted: reported})
    fact = rows["row_fact"]
    assert _facts(fact) == ("Kitchen light level", 1)
    assert fact["state"] is None and fact["attributes"] == {}
    if state == "unknown":
        assert fact["unknown"] is True
    else:
        assert "unknown" not in fact
    assert "unknown" not in rows["row_other"]


def test_no_fact_from_a_display_name_another_view_a_near_match_or_a_repeat() -> None:
    data = binding()
    data["views"]["home"] = [
        _item("home_lux", _LUX, "climate", label="Kitchen light level"),
        _item("home_player", _PLAYER, "music", label="Kitchen Sonos"),
    ]
    data["views"]["rooms/primary"] = [_item("other_room", _LUX, "sensors", label="Kitchen light level")]
    data["views"][_KITCHEN] = [
        _item("named_like", "sensor.synthetic_reading", "sensors", label="Kitchen light level"),
        _item("near_match", "media_player.kitchen_2", "media", label="Kitchen Sonos"),
        _item("other_domain", "switch.kitchen", "switches", label="Kitchen Sonos"),
        _item("repeat_one", _LUX, "sensors", label="Temperature"),
        _item("repeat_two", _LUX, "climate", label="Humidity"),
        _item("single", _PLAYER, "media", label="Synthetic player"),
    ]
    policy = load_policy(data)
    states = {_LUX: "12", _PLAYER: "playing", "sensor.synthetic_reading": "3"}
    for view_id in ("home", "rooms/primary"):
        for row in project_view(policy, view_id, states, {}).values():
            assert LABEL_KEY not in row and ORDER_KEY not in row
    kitchen = project_view(policy, _KITCHEN, states, {})
    carried = {key for key, row in kitchen.items() if LABEL_KEY in row or ORDER_KEY in row}
    assert carried == {"single"} and _facts(kitchen["single"]) == ("Kitchen Sonos", 3)
    assert kitchen["single"]["label"] == "Kitchen Sonos"


def test_the_table_adds_no_binding_and_no_subscription() -> None:
    data = binding()
    data["views"][_KITCHEN] = [_item("row_a", _LUX, "sensors")]
    policy = load_policy(data)
    assert policy.entity_ids == {"sensor.synthetic_temp", "sensor.synthetic_missing", "light.synthetic_lamp", _LUX}
    assert policy.entity_attributes[_LUX] == frozenset()
    assert policy.actions == {} and policy.allowed_calls == frozenset()
    assert set(project_view(policy, _KITCHEN, {}, {})) == {"row_a"}


@async_test
async def test_wire_snapshot_and_diff_carry_the_facts_without_identifiers() -> None:
    data = binding()
    data["views"][_KITCHEN] = _room(_KITCHEN)
    policy = load_policy(data)
    async with Harness(states={_LUX: "12", _PLAYER: "idle"}, policy=policy) as h:
        client = await h.client(view=_KITCHEN)
        (snap,) = client.drain()
        assert h.ha.subscriptions[-1] == sorted(references(_KITCHEN))
        assert snap["model"] == project_view(policy, _KITCHEN, {_LUX: "12", _PLAYER: "idle"}, {})
        assert [_facts(snap["model"][f"row_{n:02d}"]) for n in range(6)] == [
            ("Kitchen light level", 1), ("Kitchen shade", 2), ("Kitchen Sonos", 3),
            ("Dining temperature", 4), ("Dining table light", 5), ("Dining shades", 6),
        ]
        assert snap["model"]["row_01"]["state"] is None  # no reading, still labelled
        h.ha.set_state(_LUX, "30")
        await settle()
        (diff,) = of_type(client.drain(), "diff")
        assert set(diff["changes"]) == {"row_00"}
        assert diff["changes"]["row_00"]["state"] == "30" and _facts(diff["changes"]["row_00"]) == ("Kitchen light level", 1)
        # The envelope names the view; the entries themselves name no entity or object ID.
        entries = repr(snap["model"]) + repr(diff["changes"])
        assert not any(entity.split(".")[1] in entries for entity in references(_KITCHEN))
        assert not any(entity in repr(snap) + repr(diff) for entity in references(_KITCHEN))

        home = await h.client(view="home")
        (home_snap,) = home.drain()
        assert LABEL_KEY not in repr(home_snap) and ORDER_KEY not in repr(home_snap)
