"""The icon each room device carries, by exact identity.

``mdi`` names are the ones its card sets in ``home-assistant/cards/unifi-connect/dock-bar/``.
``_DRAWN`` maps each to the Panel's own drawing. A device whose card sets no icon has no
row, and the client then draws the one for its kind. A display name never chooses an icon,
here or there.

The client has one drawing for each kind of device, in ``client/src/views/device-icons.ts``.
A row gets the name of one of those, or the path of a drawing in ``_PATHS``. Those paths are
fixed here and never come from Home Assistant. The client accepts nothing but path data.

Kitchen & Dining is the exception. Its look was approved with the Panel's own choice of
icons (OP1387), so ``_KITCHEN`` names those drawings and not its card's icons.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

ICON_KEY = "icon"

# Filled silhouettes on a 24-unit grid, with evenodd for their open details.
# Kitchen & Dining's are approved (OP1387): the other rooms' icons follow them.
_MACHINE = (
    "M6 2.5h12A1.5 1.5 0 0 1 19.5 4v16a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 20V4A1.5 1.5 0 0 1 6 2.5"
    "Zm1 2V6h1.5V4.5Zm3 0V6h1.5V4.5Zm2 4a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11Z"
)
_PATHS = {
    "bulbs": (
        "M12 4a5.5 5.5 0 0 0-3.4 9.8c.8.8 1.2 1.9 1.4 3.2h4c.2-1.3.6-2.4 1.4-3.2A5.5 5.5 0 0 0 12 4Z"
        "M10 18.5h4v1a1.5 1.5 0 0 1-1.5 1.5h-1a1.5 1.5 0 0 1-1.5-1.5Z"
        "M5.6 6.6A4.2 4.2 0 0 0 3 14c.5.6.8 1.6.9 2.5h4a7 7 0 0 0-.9-1.6 7 7 0 0 1-1.4-8.3"
        "Zm12.8 0A4.2 4.2 0 0 1 21 14c-.5.6-.8 1.6-.9 2.5h-4a7 7 0 0 1 .9-1.6 7 7 0 0 0 1.4-8.3Z"
    ),
    "ceiling": (
        "M9 3h6v2H9ZM4 6h16a2 2 0 0 1 2 2v2H2V8a2 2 0 0 1 2-2ZM3 11h18a5 3 0 0 1-5 3H8a5 3 0 0 1-5-3Z"
        "M11 16h2v5h-2ZM6 15.5l1.8 1-2.2 3.7-1.7-1Zm12 0 2.1 3.7-1.7 1-2.2-3.7Z"
    ),
    "pendant": "M11.25 2h1.5v5h-1.5ZM9 7h6l5.4 8.1a1.2 1.2 0 0 1-1 1.9H4.6a1.2 1.2 0 0 1-1-1.9ZM10 18.5h4a2 2 0 0 1-4 0Z",
    "chandelier": (
        "M11.25 2h1.5v3.5H20V10h-1.5V7h-5.75v3h-1.5V7H5.5v3H4V5.5h7.25ZM4 10h1.5l2 4.5H2"
        "Zm7.25 0h1.5l2 4.5h-5.5ZM18.5 10H20l2 4.5h-5.5ZM3.5 16H6a1.25 1.25 0 0 1-2.5 0"
        "Zm7.25 0h2.5a1.25 1.25 0 0 1-2.5 0ZM18 16h2.5a1.25 1.25 0 0 1-2.5 0Z"
    ),
    "floorLamp": "M9.7 3h4.6a1 1 0 0 1 1 .7L18 12H6l2.7-8.3a1 1 0 0 1 1-.7ZM11 13h2v7h3a1 1 0 0 1 0 2H8a1 1 0 0 1 0-2h3Z",
    "lamp": (
        "M8.8 4h6.4a1 1 0 0 1 1 .7L19 13H5l2.8-8.3a1 1 0 0 1 1-.7Z"
        "M11 14h2v4.5h2.5a1.25 1.25 0 0 1 0 2.5h-7a1.25 1.25 0 0 1 0-2.5H11Z"
    ),
    "strip": (
        "M4.5 6h15A1.5 1.5 0 0 1 21 7.5v4a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 11.5v-4A1.5 1.5 0 0 1 4.5"
        " 6ZM5 8v3h14V8ZM6 15h2v3H6Zm5 0h2v4h-2Zm5 0h2v3h-2Z"
    ),
    "wall": "M3 4h2v16H3ZM10.7 5h5.6a1 1 0 0 1 1 .7L20 14H7l2.7-8.3a1 1 0 0 1 1-.7ZM12 15h2v2H6v-2Z",
    "spot": (
        "M4 10l8-4 4 8-8 4a2 2 0 0 1-2.7-.9l-2.2-4.4A2 2 0 0 1 4 10Zm9.3-4.7 1.8-.9 4 8-1.8.9Z"
        "M9 19l2-1v2h4v2H5v-2h4Zm8-13.5L18 2l1.8.6-1 3.5Zm2.1 1.6 3-1.5.8 1.8-3 1.5Z"
    ),
    "night": "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z",
    "iris": (
        "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 2a7 7 0 1 1 0 14 7 7 0 0 1 0-14"
        "Zm0 2a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z"
    ),
    "fanLight": (
        "M11.25 2h1.5v4.5h-1.5Z"
        "M2.5 9.5c3-2.3 6.5-2.3 9.5-1 3-1.3 6.5-1.3 9.5 1-3 2-6.5 2.3-9.5 1.5-3 .8-6.5.5-9.5-1.5Z"
        "M8 13h8a4 4 0 0 1-8 0ZM11.25 19h1.5v2.5h-1.5ZM6.5 17.5l1.3.8-1.3 2.2-1.3-.8Z"
        "M17.5 17.5l1.3 2.2-1.3.8-1.3-2.2Z"
    ),
    "lantern": "M11 1.5h2v2.2L18.5 8h-13L11 3.7ZM7 9h10l-1.2 9.5H8.2Zm4 2.5v4h2v-4ZM9.5 20h5v1.5h-5Z",
    "motion": (
        "M12.5 2.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z"
        "M10 7.5h3.5l1.7 3 3 1.2-.7 1.8-3.7-1.5-.7-1.2-.7 3.2 2.3 2.5V21.5h-2v-4.2l-2.9-2.9-.9 3.6-4.1"
        " 3.2-1.2-1.6 3.5-2.7 1.5-6.7-1.3.7V13.5H5.3V9.7Z"
    ),
    "mirror": (
        "M7 2.5h10A1.5 1.5 0 0 1 18.5 4v13a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 17V4A1.5 1.5 0 0 1 7 2.5"
        "ZM8 20h8v1.5H8ZM8.5 10.5l5-5 1.1 1.1-5 5Zm0 4.5 7-7 1.1 1.1-7 7Z"
    ),
    "shower": (
        "M4 6.5a4.5 4.5 0 0 1 9 0V8h-2V6.5a2.5 2.5 0 0 0-5 0V21H4ZM6.5 13a5.5 5.5 0 0 1 11 0Zm1 2H9v2H7.5"
        "Zm3.75 0h1.5v2h-1.5ZM15 15h1.5v2H15Zm-7.5 4H9v2H7.5Zm3.75 0h1.5v2h-1.5ZM15 19h1.5v2H15Z"
    ),
    "stairs": "M21 4v16.5H3V16h4.5v-4H12V8h4.5V4Z",
    "books": "M3 19.5h18v2H3ZM4.5 7h4v11.5h-4Zm5-3.5h3.5v15H9.5ZM14 8l3.4-.9 2.9 10.8-3.4.9Z",
    "roll": (
        "M8 3.5h8.5c2.2 0 4 2.9 4 6.5v10.5h-9v-5.3A3.8 3.8 0 0 1 8 16.5c-2.2 0-4-2.9-4-6.5s1.8-6.5 4-6.5Z"
        "M8 8c-.7 0-1.2.9-1.2 2s.5 2 1.2 2 1.2-.9 1.2-2S8.7 8 8 8Z"
    ),
    "hanger": (
        "M12 3a3.3 3.3 0 0 1 1 6.4v.7l8.3 5.9a1.5 1.5 0 0 1-.9 2.7H3.6a1.5 1.5 0 0 1-.9-2.7L11 10.1V7.7h1a1.3"
        " 1.3 0 1 0-1.3-1.4h-2A3.3 3.3 0 0 1 12 3Zm0 8.8-6.8 4.9h13.6Z"
    ),
    "flower": (
        "M7 2.5 9.5 5 12 2l2.5 3L17 2.5v6c0 2.8-1.7 4.9-4 5.4V17c1.2-1.4 3-2 5.5-2 0 3.3-2.2 5.5-5.5 5.5V22"
        "h-2v-1.5c-3.3 0-5.5-2.2-5.5-5.5 2.5 0 4.3.6 5.5 2v-3.1c-2.3-.5-4-2.6-4-5.4Z"
    ),
    "bricks": "M3 5h8v4H3Zm9 0h9v4h-9ZM3 10h4v4H3Zm5 0h8v4H8Zm9 0h4v4h-4ZM3 15h8v4H3Zm9 0h9v4h-9Z",
    "sliding": "M3 3.5h8.25v17H3Zm9.75 0H21v17h-8.25ZM8.5 10.5v3H10v-3Zm5.5 0v3h1.5v-3Z",
    "washer": _MACHINE + "M8 14c1.5-1.2 2.7-.5 4 0s2.7.7 4-.5a4 4 0 0 1-8 .5Z",
    "dryer": _MACHINE + "M9 17c-1.4-2.3 1-3.2 0-6h1.7c1.2 2.8-1.2 3.7 0 6Zm3.6 0c-1.4-2.3 1-3.2 0-6h1.7c1.2 2.8-1.2 3.7 0 6Z",
}

_DRAWN = {
    "bike": "bike",
    "bookshelf": "books",
    "ceiling-fan-light": "fanLight",
    "ceiling-light": "pendant",
    "circle-slice-8": "iris",
    "coach-lamp": "lantern",
    "door": "door",
    "door-sliding": "sliding",
    "fan": "fan",
    "floor-lamp": "floorLamp",
    "flower": "flower",
    "flower-poppy": "flower",
    "flower-tulip-outline": "flower",
    "garage": "garage",
    "hanger": "hanger",
    "lamp": "lamp",
    "lamp-outline": "lamp",
    "light-recessed": "ceiling",
    "lightbulb": "bulb",
    "lightbulb-group": "bulbs",
    "lock": "lock",
    "mirror-rectangle": "mirror",
    "motion-sensor": "motion",
    "paper-roll": "roll",
    "post-lamp": "lantern",
    "shower": "shower",
    "spotlight": "spot",
    "stairs": "stairs",
    "television": "television",
    "thermostat": "climate",
    "tumble-dryer": "dryer",
    "wall": "bricks",
    "wall-sconce-flat": "wall",
    "washing-machine": "washer",
    "weather-night": "night",
}

_KITCHEN = {
    "light.downstairs_kitchen_lights": "ceiling",
    "light.downstairs_dining_room_table_light": "chandelier",
    "light.downstairs_kitchen_island_inovelli_dimmer": "pendant",
    "light.downstairs_kitches_under_cabinet_inovelli_dimmer": "strip",
    "light.downstairs_kitchen_night_light": "night",
    "light.downstairs_kitchen_back_yard_spotlight": "spot",
    "light.downstairs_dining_room_cove_inovelli_dimmer": "strip",
    "light.downstairs_dining_room_table_wall_inovelli_presence": "wall",
}
_ICONS: Mapping[str, Mapping[str, str]] = {
    "rooms/shed": {
        "sensor.shed_ebike_power_switch_electric_consumption_w": "bike",
        "sensor.shed_mombike_power_switch_electric_consumption_w": "bike",
        "switch.shed_exterior_lights_shelly_relay": "flower",
        "binary_sensor.shed_door_open_closed_sensor_window_door_is_open": "door-sliding",
        "sensor.shed_fan_power_switch_electric_consumption_w": "fan",
    },
    "rooms/back-yard": {
        "light.downstairs_kitchen_back_yard_spotlight": "spotlight",
        "light.garage_back_yard_inovelli_dimmer": "door",
        "switch.back_yard_retaining_wall_lights_relay": "wall",
    },
    "rooms/driveway-garage": {
        "light.garage_interior_lights": "light-recessed",
        "light.garage_interior_side_inovelli_presence": "lightbulb-group",
        "cover.ratgdov25i_4a0325_door": "garage",
        "cover.ratgdov25i_dbfa50_door": "garage",
        "lock.side_door_lock": "lock",
        "light.garage_driveway_inovelli_dimmer": "coach-lamp",
    },
    "rooms/entrance": {
        "light.downstairs_entrance_lights": "light-recessed",
        "light.downstairs_entrance_inovelli_presence": "motion-sensor",
        "light.downstairs_bathroom_vanity_inovelli_presence": "mirror-rectangle",
        "light.downstairs_bathroom_shower_inovelli_on_off": "shower",
        "light.downstairs_bathroom_fan_light_inovelli_on_off": "lightbulb",
        "light.downstairs_bathroom_night_light": "weather-night",
        "light.downstairs_mudroom_lights": "light-recessed",
        "light.downstairs_mudroom_inovelli_presence": "motion-sensor",
        "light.downstairs_mudroom_night_light": "weather-night",
        "lock.mudroom_door_lock": "lock",
    },
    "rooms/living-room": {
        "light.downstairs_livingroom_lights": "light-recessed",
        "fan.livingroom_fan_fan": "fan",
        "light.livingroom_fan_light": "lightbulb",
        "light.downstairs_livingroom_sconce_inovelli_dimmer": "wall-sconce-flat",
        "light.downstairs_livingroom_lamp": "floor-lamp",
    },
    "rooms/study-foyer": {
        "light.foyer_chaos_light_switches": "lightbulb-group",
        "light.downstairs_front_door_foyer_lights_inovelli_dimmer": "light-recessed",
        "light.downstairs_foyer_chaos_inovelli_presence": "lightbulb",
        "light.downstairs_foyer_night_light": "weather-night",
        "light.upstairs_foyer_lights": "light-recessed",
        "light.upstairs_staircase_foyer_lights_inovelli_dimmer": "stairs",
        "light.upstairs_foyer_chaos_inovelli_presence": "lightbulb",
        "light.upstairs_foyer_night_light": "weather-night",
        "light.downstairs_study_lights": "light-recessed",
        "light.downstairs_study_bookshelf_inovelli_dimmer": "bookshelf",
        "fan.study_fan_fan": "fan",
        "light.study_fan_light": "lightbulb",
    },
    "rooms/primary": {
        "light.primary_suite_lights": "lightbulb-group",
        "climate.second_floor_ecobee": "thermostat",
        "media_player.primary_bedroom_lg_tv": "television",
        "light.upstairs_primary_bed_lights": "light-recessed",
        "light.upstairs_primary_nook_lights": "ceiling-light",
        "light.upstairs_primary_nightstand_lights": "lamp",
        "fan.primary_bedroom_fan_fan": "fan",
        "light.upstairs_primary_bed_nightstand_hue_bulb_tom": "lamp-outline",
        "light.upstairs_primary_bed_nightstand_hue_bulb_kellie": "lamp-outline",
        "light.upstairs_primary_bath_lights": "light-recessed",
        "light.upstairs_primary_bath_vanity_inovelli_presence": "mirror-rectangle",
        "light.upstairs_primary_bath_shower_inovelli_presence": "shower",
        "light.upstairs_primary_water_closet_inovelli_presence": "paper-roll",
        "light.upstairs_primary_bath_fan_light_inovelli_on_off": "ceiling-fan-light",
        "light.upstairs_primary_bath_night_light": "weather-night",
        "light.upstairs_primary_hall_lights": "light-recessed",
        "light.upstairs_primary_hall_night_light": "weather-night",
        "light.upstairs_primary_closet_lights": "hanger",
    },
    "rooms/cloffice": {
        "light.upstairs_primary_cloffice_lights": "light-recessed",
        "light.den_hue_iris_light": "circle-slice-8",
        "light.upstairs_cloffice_night_light": "weather-night",
    },
    "rooms/kids-bedrooms": {
        "media_player.blue_room_lg_tv": "television",
        "fan.blue_room_fan_fan": "fan",
        "light.blue_room_fan_light": "lightbulb",
        "light.upstairs_blue_room_nightstand_hue_bulb_jackson": "lamp",
        "media_player.pink_room_lg_tv": "television",
        "fan.pink_room_fan_fan": "fan",
        "light.pink_room_fan_light": "lightbulb",
        "light.upstairs_pink_room_nightstand_hue_bulb_penelope": "lamp",
    },
    "rooms/bed-bath-beyond": {
        "media_player.white_room_lg_tv": "television",
        "sensor.washer_current_status": "washing-machine",
        "sensor.dryer_current_status": "tumble-dryer",
        "light.upstairs_kids_bathroom_vanity_inovelli_presence": "lightbulb-group",
        "light.upstairs_kids_bathroom_fan_light_inovelli_on_off": "lightbulb",
        "light.upstairs_kids_bathroom_night_light": "weather-night",
        "light.upstairs_laundry_inovlli_presence": "light-recessed",
        "light.white_room_fan_light": "lightbulb",
        "fan.white_room_fan_fan": "fan",
    },
    "rooms/front-yard": {
        "light.front_yard_hue_lily_lights": "flower-tulip-outline",
        "light.front_yard_hue_calla_lights": "flower-poppy",
        "light.outdoor_front_porch_lights": "light-recessed",
        "light.downstairs_front_door_inovelli_on_off": "coach-lamp",
        "light.front_yard_lamp_post_hue_edison": "post-lamp",
        "light.front_yard_right_hue_calla_01": "flower-poppy",
        "light.front_yard_right_hue_calla_02": "flower-poppy",
        "light.front_yard_right_hue_calla_03": "flower-poppy",
        "light.front_yard_right_hue_calla_04": "flower-poppy",
        "light.front_yard_left_hue_calla_01": "flower-poppy",
        "light.front_yard_left_hue_calla_02": "flower-poppy",
        "light.front_yard_left_hue_calla_03": "flower-poppy",
        "light.front_yard_left_hue_calla_04": "flower-poppy",
        "light.front_yard_right_hue_lily_01": "flower-tulip-outline",
        "light.front_yard_right_hue_lily_02": "flower-tulip-outline",
        "light.front_yard_right_hue_lily_03": "flower-tulip-outline",
        "light.front_yard_left_hue_lily_01": "flower-tulip-outline",
        "light.front_yard_left_hue_lily_02": "flower-tulip-outline",
        "light.front_yard_left_hue_lily_03": "flower-tulip-outline",
    },
}

ICONS: Mapping[tuple[str, str], str] = MappingProxyType(
    {(view, entity): _DRAWN[name] for view, rows in _ICONS.items() for entity, name in rows.items()}
    | {("rooms/kitchen-dining", entity): name for entity, name in _KITCHEN.items()}
)


def room_icon(view_id: str, entity: str) -> str | None:
    """The drawing of ``entity`` in room ``view_id``, or the client's name for it, if its card sets one."""
    name = ICONS.get((view_id, entity))
    return None if name is None else _PATHS.get(name, name)
