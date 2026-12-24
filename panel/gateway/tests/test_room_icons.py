"""Room icons come from the Connect cards by identity, and the client can draw each one."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from panel_gateway.connected import _FRONT_YARD_POSITIONS, load_policy, project_view
from panel_gateway.room_exterior import ROOMS as EXTERIOR_ROOMS
from panel_gateway.room_icons import _DRAWN, _ICONS, _KITCHEN, _PATHS, ICONS, room_icon
from panel_gateway.room_main import ROOMS as MAIN_ROOMS
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS_ROOMS
from tests.test_connected import _item, binding
from tests.test_room_facts import _DOCK_CARDS, _ROOM_CARDS

_CLIENT_ICONS = Path(__file__).resolve().parents[2] / "client/src/views/device-icons.ts"
# The checked-in Shed card still names the plug before it was renamed (see test_room_cards).
_RENAMED = {"upstairs_cloffice_fridge_power_switch": "shed_ebike_power_switch"}


def _card_icons(filename: str) -> dict[str, set[str]]:
    """Every ``entity`` with the ``icon`` beside it in the card, without a YAML dependency."""
    found: dict[str, set[str]] = {}
    open_blocks: list[tuple[int, dict[str, str]]] = []
    blocks: list[dict[str, str]] = []
    for line in (_DOCK_CARDS / filename).read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"( *)(- )?([a-z_]+): *[\"']?([^\"']*)[\"']?", line)
        if match is None:
            continue
        depth = len(match[1]) + len(match[2] or "")
        while open_blocks and (open_blocks[-1][0] > depth or (match[2] and open_blocks[-1][0] == depth)):
            open_blocks.pop()
        if not open_blocks or open_blocks[-1][0] < depth:
            blocks.append({})
            open_blocks.append((depth, blocks[-1]))
        open_blocks[-1][1][match[3]] = match[4]
    for block in blocks:
        if "entity" in block and block.get("icon", "").startswith("mdi:"):
            entity = block["entity"]
            for old, new in _RENAMED.items():
                entity = entity.replace(old, new)
            found.setdefault(entity, set()).add(block["icon"].removeprefix("mdi:"))
    return found


def test_every_row_repeats_the_icon_its_connect_card_sets() -> None:
    for view_id, rows in _ICONS.items():
        cards = _card_icons(_ROOM_CARDS[view_id])
        assert {entity: name for entity, name in rows.items() if name not in cards.get(entity, set())} == {}


def test_kitchen_keeps_its_approved_icons() -> None:
    assert "rooms/kitchen-dining" not in _ICONS
    said = {label: ICONS.get(("rooms/kitchen-dining", entity)) for entity, _, label in MAIN_ROOMS["rooms/kitchen-dining"]}
    assert {label: icon for label, icon in said.items() if icon} == {
        "Kitchen Main Lights": "ceiling", "Dining Main Light": "chandelier", "Island Lights": "pendant",
        "Under Cabinet": "strip", "Night Light": "night", "Backyard Spotlight": "spot", "Cove Lights": "strip",
        "Table Wall": "wall",
    }


def test_rows_name_only_devices_of_their_own_room() -> None:
    tiles = {(view, entity) for rooms in (EXTERIOR_ROOMS, MAIN_ROOMS, UPSTAIRS_ROOMS) for view, rows in rooms.items() for entity, *_ in rows}
    tiles |= {("rooms/front-yard", entity) for entity in _FRONT_YARD_POSITIONS}
    assert set(ICONS) <= tiles
    # Shades, speakers and plain switches have no icon of their own on the card.
    bare = {entity.split(".")[0] for view, entity in tiles - set(ICONS) if view != "rooms/kitchen-dining"}
    assert bare == {"cover", "media_player", "switch"}


def test_every_tv_of_a_room_looks_like_one() -> None:
    # Without a row it would be drawn as a speaker: the display is not told what kind of player it is.
    tvs = {
        (view, entity) for rooms in (EXTERIOR_ROOMS, MAIN_ROOMS, UPSTAIRS_ROOMS) for view, rows in rooms.items()
        for entity, *_ in rows if entity.startswith("media_player.") and entity.endswith("_tv")
    }
    assert len(tvs) == 4 and {room_icon(*tv) for tv in tvs} == {"television"}


def test_the_client_draws_every_icon_sent() -> None:
    source = _CLIENT_ICONS.read_text(encoding="utf-8")
    drawn = set(re.findall(r"^  ([a-zA-Z]+): '", source, re.MULTILINE))
    names = set(_DRAWN.values()) | set(_KITCHEN.values())
    # Each has one home: the client's drawing for a kind, or a path that is sent. No path is left over.
    assert names - drawn == set(_PATHS)
    # The client's own rule for what may go into the page, read from its source.
    accepted = re.search(r"^const PATH = /(.+)/$", source, re.MULTILINE)
    assert accepted is not None
    assert [name for name, path in _PATHS.items() if not re.search(accepted[1], path)] == []
    # The name of a drawing must never pass for one.
    assert [name for name in names | drawn if re.search(accepted[1], name)] == []


def test_the_approved_drawings_are_unchanged() -> None:
    digest = hashlib.sha256("\n".join(f"{name} {path}" for name, path in sorted(_PATHS.items())).encode()).hexdigest()
    assert (len(_PATHS), digest[:16]) == (25, "0f81866b721fc25e")


def test_an_icon_follows_the_entity_in_its_room_and_never_a_label() -> None:
    lamp, vanity = "light.upstairs_primary_nightstand_lights", "light.upstairs_primary_bath_vanity_inovelli_presence"
    assert room_icon("rooms/primary", lamp) == _PATHS["lamp"] and room_icon("rooms/primary", vanity) == _PATHS["mirror"]
    assert room_icon("rooms/primary", "fan.primary_bedroom_fan_fan") == "fan"
    assert room_icon("home", lamp) is None and room_icon("rooms/cloffice", lamp) is None
    data = binding()
    data["views"]["home"] = [_item("home_lamp", lamp, "climate", label="Nightstands")]
    data["views"]["rooms/primary"] = [
        _item("lamp", lamp, "lights", label="Night light"),
        _item("other", "light.synthetic", "lights", label="Nightstands"),
        _item("twice_a", vanity, "lights"),
        _item("twice_b", vanity, "lights"),
    ]
    policy = load_policy(data)
    rows = project_view(policy, "rooms/primary", {}, {})
    assert {key: row.get("icon") for key, row in rows.items()} == {"lamp": _PATHS["lamp"], "other": None, "twice_a": None, "twice_b": None}
    assert "icon" not in project_view(policy, "home", {}, {})["home_lamp"]
