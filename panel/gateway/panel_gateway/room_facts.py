"""Fixed room glance labels and order for exact bound room entries (OP1337).

The room cards under ``home-assistant/cards/unifi-connect/dock-bar/`` supply the
room summaries. This table repeats their exact entity references in reading order
with a fixed label written here. ``glance_fact`` answers
only for an exact (room view, domain, entity) match, so a room entry gains a trusted
label and position without any reading of its display name.

Rules:

* The label is code text: plain ASCII, at most ``MAX_LABEL`` characters. It is never
  taken from a binding, a state or an attribute.
* The phrase holds the card's own words, so "Daylight", "Vacant" and "Ready" read here
  as they do there. A missing reading keeps the empty ``{}``: no word stands in for it.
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
from typing import NamedTuple

MAX_LABEL = 26
MAX_ORDER = 12
LABEL_KEY = "glanceLabel"
ORDER_KEY = "glanceOrder"
TEXT_KEY = "glanceText"

GlanceFact = tuple[str, int]
"""A fixed label and its 1-based position in the room summary."""


class GlanceWords(NamedTuple):
    """The room card's own words for one reading: a phrase and the states it renames."""

    phrase: str
    states: Mapping[str, str]

    def text(self, state: str | None) -> str:
        """``Heading: phrase``. ``{}`` marks where a display puts the value it formats itself."""
        word = self.states.get(state) if state is not None else None
        return self.phrase if word is None else self.phrase.replace("{}", word)


# (domain, object ID, label, phrase), in the order of the UniFi Connect room card's summary.
# A phrase is the card's bold heading and its words around the value: ``{}`` is the value
# itself, ``{Open/Closed}`` names a binary sensor's on and off, ``{end=Ready}`` renames one state.
_Row = tuple[str, str, str, str]
_ROOMS: Mapping[str, tuple[_Row, ...]] = MappingProxyType(
    {
        "rooms/shed": (
            ("sensor", "shed_temperature_sensor_air_temperature", "Shed temperature", "Climate: {}"),
            ("sensor", "shed_temperature_sensor_humidity", "Shed humidity", "Climate: {} Hum"),
            ("binary_sensor", "shed_door_open_closed_sensor_window_door_is_open", "Shed door", "Door: {Open/Closed}"),
        ),
        "rooms/back-yard": (
            ("light", "downstairs_kitchen_back_yard_spotlight", "Spotlight", "Lighting: Spotlight {}"),
            ("light", "garage_back_yard_inovelli_dimmer", "Deck light", "Lighting: Deck {}"),
            ("binary_sensor", "back_yard_ai_pro_motion", "Backyard camera motion", "Cameras: Backyard {Motion/Idle}"),
            ("binary_sensor", "side_yard_g5_ptz_motion", "Side yard camera motion", "Cameras: Side Yard {Motion/Idle}"),
            ("binary_sensor", "back_yard_ai_pro_is_dark", "Backyard darkness", "Cameras: {Dark/Daylight}"),
            ("sensor", "generac_2232402_status", "Generator", "Systems: Generator {}"),
            ("binary_sensor", "westford_spa_transport_connection", "Spa connection", "Systems: Spa {Connected/Offline}"),
        ),
        "rooms/driveway-garage": (
            ("light", "garage_driveway_inovelli_dimmer", "Driveway lights", "Driveway: Lights {}"),
            ("binary_sensor", "driveway_g6_pro_bullet_motion", "Driveway camera motion", "Driveway: {Motion/Idle}"),
            ("binary_sensor", "driveway_g6_pro_bullet_is_dark", "Driveway darkness", "Driveway: {Dark/Daylight}"),
            ("cover", "ratgdov25i_4a0325_door", "Tesla door", "Garage: Tesla {}"),
            ("cover", "ratgdov25i_dbfa50_door", "Wagoneer door", "Garage: Wagoneer {}"),
            ("lock", "side_door_lock", "Side door lock", "Garage: Side Door {}"),
        ),
        "rooms/entrance": (
            ("sensor", "downstairs_entrance_inovelli_presence_illuminance", "Entrance light level", "Entrance: {}"),
            ("binary_sensor", "downstairs_entrance_inovelli_presence_occupancy", "Entrance occupancy", "Entrance: {Occupied/Vacant}"),
            ("sensor", "ecobee_mudroom_sensor_temperature", "Mudroom temperature", "Mudroom: {}"),
            ("lock", "mudroom_door_lock", "Mudroom door lock", "Mudroom: Door {}"),
            ("sensor", "mudroom_door_lock_battery", "Mudroom lock battery", "Mudroom: {} Batt"),
            ("cover", "1_4", "Bathroom shade", "Bathroom: Shade {}"),
            ("sensor", "downstairs_bathroom_shower_inovelli_on_off_humidity", "Bathroom humidity", "Bathroom: {} Hum"),
        ),
        "rooms/kitchen-dining": (
            ("sensor", "downstairs_kitchen_sink_inovelli_presence_illuminance", "Kitchen light level", "Kitchen: {}"),
            ("cover", "kitchen_shade", "Kitchen shade", "Kitchen: Shade {}"),
            ("media_player", "kitchen", "Kitchen Sonos", "Kitchen: Sonos {}"),
            ("sensor", "ecobee_dining_room_sensor_temperature", "Dining temperature", "Dining: {}"),
            ("light", "downstairs_dining_room_table_light", "Dining table light", "Dining: Table Light {}"),
            ("cover", "dining_room_shades", "Dining shades", "Dining: Shades {}"),
        ),
        "rooms/living-room": (
            ("sensor", "livingroom_view_plus_temperature", "Living room temperature", "Room: {}"),
            ("sensor", "livingroom_view_plus_humidity", "Living room humidity", "Room: {} Hum"),
            ("sensor", "livingroom_view_plus_carbon_dioxide", "Living room CO2", "Room: {} CO2"),
            ("sensor", "livingroom_view_plus_vocs", "Living room VOC", "Air: {} VOC"),
            ("cover", "livingroom_shades", "Living room shades", "Shades: {}"),
            ("media_player", "living_room", "Living room Sonos", "Sonos: {}"),
        ),
        "rooms/study-foyer": (
            ("sensor", "ecobee_study_sensor_temperature", "Study temperature", "Study: {}"),
            ("media_player", "study", "Study Sonos", "Study: Sonos {}"),
            ("cover", "study_shades", "Study shades", "Study: Shades {}"),
            ("sensor", "downstairs_foyer_chaos_inovelli_presence_illuminance", "Lower foyer light level", "Foyer: Downstairs {}"),
            ("sensor", "upstairs_foyer_chaos_inovelli_presence_illuminance", "Upper foyer light level", "Foyer: Upstairs {}"),
            ("light", "downstairs_foyer_night_light", "Lower foyer night light", "Foyer: Downstairs Night Light {}"),
            ("light", "upstairs_foyer_night_light", "Upper foyer night light", "Foyer: Upstairs Night Light {}"),
        ),
        "rooms/primary": (
            ("sensor", "primary_bedroom_wave_plus_temperature", "Bedroom temperature", "Bedroom: {}"),
            ("sensor", "primary_bedroom_wave_plus_carbon_dioxide", "Bedroom CO2", "Bedroom: {} CO2"),
            ("sensor", "primary_bathroom_temperature", "Bathroom temperature", "Bathroom: {}"),
            ("sensor", "primary_bathroom_humidity", "Bathroom humidity", "Bathroom: {} Hum"),
            ("sensor", "primary_bathroom_vocs", "Bathroom VOC", "Bathroom: {} VOC"),
            ("binary_sensor", "upstairs_primary_closet_open_closed_sensor_open", "Closet", "Closet: {Open/Closed}"),
            ("sensor", "upstairs_primary_closet_open_closed_sensor_battery_level", "Closet sensor battery", "Closet: {} Batt"),
        ),
        "rooms/cloffice": (
            ("sensor", "upstairs_cloffice_temperature_sensor_01_air_temperature", "Cloffice temperature", "Cloffice: {}"),
            ("sensor", "upstairs_cloffice_temperature_sensor_01_humidity", "Cloffice humidity", "Cloffice: {} Hum"),
        ),
        "rooms/kids-bedrooms": (
            ("sensor", "ecobee_blue_room_sensor_temperature", "Blue room temperature", "Blue: {}"),
            ("binary_sensor", "ecobee_blue_room_sensor_occupancy", "Blue room occupancy", "Blue: {Occupied/Vacant}"),
            ("cover", "blue_room_shades", "Blue room shades", "Blue: Shades {}"),
            ("sensor", "ecobee_pink_room_sensor_temperature", "Pink room temperature", "Pink: {}"),
            ("binary_sensor", "ecobee_pink_room_sensor_occupancy", "Pink room occupancy", "Pink: {Occupied/Vacant}"),
            ("cover", "pink_room_shades", "Pink room shades", "Pink: Shades {}"),
        ),
        "rooms/bed-bath-beyond": (
            ("sensor", "laundry_room_wave_mini_temperature", "Laundry temperature", "Laundry: {}"),
            ("sensor", "laundry_room_wave_mini_humidity", "Laundry humidity", "Laundry: {} Hum"),
            ("sensor", "laundry_room_wave_mini_vocs", "Laundry VOC", "Laundry: {} VOC"),
            ("sensor", "washer_current_status", "Washer", "Laundry: Washer {end=Ready}"),
            ("sensor", "dryer_current_status", "Dryer", "Laundry: Dryer {end=Ready}"),
            ("sensor", "ecobee_white_room_sensor_temperature", "White room temperature", "White: {}"),
            ("binary_sensor", "ecobee_white_room_sensor_occupancy", "White room occupancy", "White: {Occupied/Vacant}"),
            ("cover", "white_room_shades", "White room shades", "White: Shades {}"),
            ("sensor", "upstairs_kids_bathroom_fan_light_inovelli_on_off_temperature", "Kids bath temperature", "Bath: {}"),
            ("sensor", "upstairs_kids_bathroom_fan_light_inovelli_on_off_humidity", "Kids bath humidity", "Bath: {} Hum"),
            ("binary_sensor", "upstairs_kids_bathroom_vanity_inovelli_presence_occupancy", "Kids bath occupancy", "Bath: {Occupied/Vacant}"),
            ("cover", "1_7", "Kids bath shade", "Bath: Shade {}"),
        ),
    }
)

DOMAINS = frozenset({"sensor", "binary_sensor", "cover", "lock", "media_player", "light"})
_VIEW = re.compile(r"rooms/[a-z]+(?:-[a-z]+)*", re.ASCII)
_OBJECT_ID = re.compile(r"(?!.*__)[a-z0-9]+(?:_[a-z0-9]+)*", re.ASCII)
_LABEL = re.compile(r"[A-Z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*", re.ASCII)
_PHRASE = re.compile(
    r"(?P<before>[A-Z][a-z]+: (?:[A-Z][a-z]+ )*)\{(?:(?P<on>[A-Z][a-z]+)/(?P<off>[A-Z][a-z]+)"
    r"|(?P<state>[a-z]+)=(?P<word>[A-Z][a-z]+))?\}(?P<after>(?: [A-Z][A-Za-z0-9]+)?)",
    re.ASCII,
)


def _words(domain: str, phrase: str) -> GlanceWords:
    match = _PHRASE.fullmatch(phrase)
    if match is None or (match["on"] is not None and domain != "binary_sensor"):
        raise ValueError("room_facts_phrase")
    states = {"on": match["on"], "off": match["off"], match["state"]: match["word"]}
    return GlanceWords(
        match["before"] + "{}" + match["after"],
        MappingProxyType({state: word for state, word in states.items() if state and word}),
    )


def _index(rooms: Mapping[str, tuple[_Row, ...]]) -> Mapping[tuple[str, str], tuple[str, GlanceFact, GlanceWords]]:
    """``(view, entity) -> (domain, fact, words)``; any malformed or repeated row fails the import."""
    index: dict[tuple[str, str], tuple[str, GlanceFact, GlanceWords]] = {}
    for view, rows in rooms.items():
        if not _VIEW.fullmatch(view) or not 1 <= len(rows) <= MAX_ORDER:
            raise ValueError("room_facts_view")
        labels: set[str] = set()
        for order, (domain, object_id, label, phrase) in enumerate(rows, start=1):
            if domain not in DOMAINS or not _OBJECT_ID.fullmatch(object_id):
                raise ValueError("room_facts_entity")
            if len(label) > MAX_LABEL or not _LABEL.fullmatch(label) or label in labels:
                raise ValueError("room_facts_label")
            key = (view, f"{domain}.{object_id}")
            if key in index:
                raise ValueError("room_facts_repeat")
            labels.add(label)
            index[key] = (domain, (label, order), _words(domain, phrase))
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


def glance_words(view_id: str, entity: str) -> GlanceWords | None:
    """The card's words for an entity that already has a fact in this room."""
    row = _FACTS.get((view_id, entity))
    return None if row is None else row[2]


def references(view_id: str) -> tuple[str, ...]:
    """The entity IDs a room's rows name, in order. For checks against the reference only."""
    return tuple(f"{domain}.{object_id}" for domain, object_id, *_ in _ROOMS.get(view_id, ()))
