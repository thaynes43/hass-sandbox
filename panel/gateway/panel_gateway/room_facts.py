"""Fixed room glance labels and order for exact bound room entries (OP1337).

Each room popup in ``home-assistant/dashboards/wall-display.yaml`` opens with one
summary that names specific entities. This table repeats those references, room by
room and in reading order, with a fixed label written here. ``glance_fact`` answers
only for an exact (room view, domain, entity) match, so a room entry gains a trusted
label and position without any reading of its display name.

Rules:

* The label is code text: plain ASCII, at most ``MAX_LABEL`` characters. It is never
  taken from a binding, a state or an attribute.
* The order is the entity's position in its room's summary, 1 to ``MAX_ORDER``.
* The Home view and Front Yard have no rows. Front Yard has no summary in the
  reference; its lights already carry their ``yard`` marker.
* An entity that is not referenced by its room's summary has no row. There is no
  matching on part of a name, and nothing here adds a binding or a subscription.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

MAX_LABEL = 26
MAX_ORDER = 12
LABEL_KEY = "glanceLabel"
ORDER_KEY = "glanceOrder"

GlanceFact = tuple[str, int]
"""A fixed label and its 1-based position in the room summary."""

# (domain, object ID, label), in the order of the room's summary in wall-display.yaml.
_Row = tuple[str, str, str]
_ROOMS: Mapping[str, tuple[_Row, ...]] = MappingProxyType(
    {
        "rooms/shed": (
            ("sensor", "shed_temperature_sensor_air_temperature", "Shed temperature"),
            ("sensor", "shed_temperature_sensor_humidity", "Shed humidity"),
            ("binary_sensor", "shed_door_open_closed_sensor_window_door_is_open", "Shed door"),
        ),
        "rooms/back-yard": (
            ("light", "downstairs_kitchen_back_yard_spotlight", "Spotlight"),
            ("light", "garage_back_yard_inovelli_dimmer", "Deck light"),
            ("binary_sensor", "back_yard_ai_pro_motion", "Backyard camera motion"),
            ("binary_sensor", "side_yard_g5_ptz_motion", "Side yard camera motion"),
            ("binary_sensor", "back_yard_ai_pro_is_dark", "Backyard darkness"),
            ("sensor", "generac_2232402_status", "Generator"),
            ("binary_sensor", "haynes_spa_transport_connection", "Spa connection"),
        ),
        "rooms/driveway-garage": (
            ("light", "garage_driveway_inovelli_dimmer", "Driveway lights"),
            ("binary_sensor", "driveway_g6_pro_bullet_motion", "Driveway camera motion"),
            ("binary_sensor", "driveway_g6_pro_bullet_is_dark", "Driveway darkness"),
            ("cover", "ratgdov25i_4a0325_door", "Tesla door"),
            ("cover", "ratgdov25i_dbfa50_door", "Wagoneer door"),
            ("lock", "side_door_lock", "Side door lock"),
        ),
        "rooms/entrance": (
            ("sensor", "downstairs_entrance_inovelli_presence_illuminance", "Entrance light level"),
            ("binary_sensor", "downstairs_entrance_inovelli_presence_occupancy", "Entrance occupancy"),
            ("sensor", "ecobee_mudroom_sensor_temperature", "Mudroom temperature"),
            ("lock", "mudroom_door_lock", "Mudroom door lock"),
            ("sensor", "mudroom_door_lock_battery", "Mudroom lock battery"),
            ("cover", "1_4", "Bathroom shade"),
            ("sensor", "downstairs_bathroom_shower_inovelli_on_off_humidity", "Bathroom humidity"),
        ),
        "rooms/kitchen-dining": (
            ("sensor", "downstairs_kitchen_sink_inovelli_presence_illuminance", "Kitchen light level"),
            ("cover", "kitchen_shade", "Kitchen shade"),
            ("media_player", "kitchen", "Kitchen Sonos"),
            ("sensor", "ecobee_dining_room_sensor_temperature", "Dining temperature"),
            ("light", "downstairs_dining_room_table_light", "Dining table light"),
            ("cover", "dining_room_shades", "Dining shades"),
        ),
        "rooms/living-room": (
            ("sensor", "livingroom_view_plus_temperature", "Living room temperature"),
            ("sensor", "livingroom_view_plus_humidity", "Living room humidity"),
            ("sensor", "livingroom_view_plus_carbon_dioxide", "Living room CO2"),
            ("sensor", "livingroom_view_plus_vocs", "Living room VOC"),
            ("cover", "livingroom_shades", "Living room shades"),
            ("media_player", "living_room", "Living room Sonos"),
        ),
        "rooms/study-foyer": (
            ("sensor", "ecobee_study_sensor_temperature", "Study temperature"),
            ("media_player", "study", "Study Sonos"),
            ("cover", "study_shades", "Study shades"),
            ("sensor", "downstairs_foyer_chaos_inovelli_presence_illuminance", "Lower foyer light level"),
            ("sensor", "upstairs_foyer_chaos_inovelli_presence_illuminance", "Upper foyer light level"),
            ("light", "downstairs_foyer_night_light", "Lower foyer night light"),
            ("light", "upstairs_foyer_night_light", "Upper foyer night light"),
        ),
        "rooms/primary": (
            ("sensor", "primary_bedroom_wave_plus_temperature", "Bedroom temperature"),
            ("sensor", "primary_bedroom_wave_plus_carbon_dioxide", "Bedroom CO2"),
            ("sensor", "primary_bathroom_temperature", "Bathroom temperature"),
            ("sensor", "primary_bathroom_humidity", "Bathroom humidity"),
            ("sensor", "primary_bathroom_vocs", "Bathroom VOC"),
            ("binary_sensor", "upstairs_primary_closet_open_closed_sensor_open", "Closet"),
            ("sensor", "upstairs_primary_closet_open_closed_sensor_battery_level", "Closet sensor battery"),
        ),
        "rooms/cloffice": (
            ("sensor", "upstairs_cloffice_temperature_sensor_01_air_temperature", "Cloffice temperature"),
            ("sensor", "upstairs_cloffice_temperature_sensor_01_humidity", "Cloffice humidity"),
        ),
        "rooms/kids-bedrooms": (
            ("sensor", "ecobee_blue_room_sensor_temperature", "Blue room temperature"),
            ("binary_sensor", "ecobee_blue_room_sensor_occupancy", "Blue room occupancy"),
            ("cover", "blue_room_shades", "Blue room shades"),
            ("sensor", "ecobee_pink_room_sensor_temperature", "Pink room temperature"),
            ("binary_sensor", "ecobee_pink_room_sensor_occupancy", "Pink room occupancy"),
            ("cover", "pink_room_shades", "Pink room shades"),
        ),
        "rooms/bed-bath-beyond": (
            ("sensor", "laundry_room_wave_mini_temperature", "Laundry temperature"),
            ("sensor", "laundry_room_wave_mini_humidity", "Laundry humidity"),
            ("sensor", "laundry_room_wave_mini_vocs", "Laundry VOC"),
            ("sensor", "washer_current_status", "Washer"),
            ("sensor", "dryer_current_status", "Dryer"),
            ("sensor", "ecobee_white_room_sensor_temperature", "White room temperature"),
            ("binary_sensor", "ecobee_white_room_sensor_occupancy", "White room occupancy"),
            ("cover", "white_room_shades", "White room shades"),
            ("sensor", "upstairs_kids_bathroom_fan_light_inovelli_on_off_temperature", "Kids bath temperature"),
            ("sensor", "upstairs_kids_bathroom_fan_light_inovelli_on_off_humidity", "Kids bath humidity"),
            ("binary_sensor", "upstairs_kids_bathroom_vanity_inovelli_presence_occupancy", "Kids bath occupancy"),
            ("cover", "1_7", "Kids bath shade"),
        ),
    }
)

DOMAINS = frozenset({"sensor", "binary_sensor", "cover", "lock", "media_player", "light"})
_VIEW = re.compile(r"rooms/[a-z]+(?:-[a-z]+)*", re.ASCII)
_OBJECT_ID = re.compile(r"(?!.*__)[a-z0-9]+(?:_[a-z0-9]+)*", re.ASCII)
_LABEL = re.compile(r"[A-Z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*", re.ASCII)


def _index(rooms: Mapping[str, tuple[_Row, ...]]) -> Mapping[tuple[str, str], tuple[str, GlanceFact]]:
    """``(view, entity) -> (domain, fact)``; any malformed or repeated row fails the import."""
    index: dict[tuple[str, str], tuple[str, GlanceFact]] = {}
    for view, rows in rooms.items():
        if not _VIEW.fullmatch(view) or not 1 <= len(rows) <= MAX_ORDER:
            raise ValueError("room_facts_view")
        labels: set[str] = set()
        for order, (domain, object_id, label) in enumerate(rows, start=1):
            if domain not in DOMAINS or not _OBJECT_ID.fullmatch(object_id):
                raise ValueError("room_facts_entity")
            if len(label) > MAX_LABEL or not _LABEL.fullmatch(label) or label in labels:
                raise ValueError("room_facts_label")
            key = (view, f"{domain}.{object_id}")
            if key in index:
                raise ValueError("room_facts_repeat")
            labels.add(label)
            index[key] = (domain, (label, order))
    return MappingProxyType(index)


_FACTS = _index(_ROOMS)
ROOM_VIEWS: frozenset[str] = frozenset(_ROOMS)


def glance_fact(view_id: object, kind: object, entity: object) -> GlanceFact | None:
    """The fixed ``(label, order)`` for ``entity`` bound in room ``view_id``, else ``None``.

    All three must match a row exactly: the room view, the entity's domain as the
    binding resolved it (``kind``) and the complete entity ID. Anything else, including
    Home, an unlisted room, a near match or a non-string, has no fact.
    """
    if type(view_id) is not str or type(kind) is not str or type(entity) is not str:
        return None
    row = _FACTS.get((view_id, entity))
    if row is None or row[0] != kind:
        return None
    return row[1]


def references(view_id: str) -> tuple[str, ...]:
    """The entity IDs a room's rows name, in order. For checks against the reference only."""
    return tuple(f"{domain}.{object_id}" for domain, object_id, _ in _ROOMS.get(view_id, ()))
