"""The icon each room device carries, by exact identity.

``mdi`` names are the ones its card sets in ``home-assistant/cards/unifi-connect/dock-bar/``.
``_DRAWN`` maps each to the Panel's own drawing in ``client/src/views/device-icons.ts``.
A device whose card sets no icon has no row, and the client then draws the one for
its kind. A display name never chooses an icon, here or there.

Kitchen & Dining is the exception. Its look was approved with the Panel's own choice of
icons (OP1387), so ``_KITCHEN`` names those drawings and not its card's icons.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

ICON_KEY = "icon"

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
    """The client's name for the drawing of ``entity`` in room ``view_id``, if its card sets one."""
    return ICONS.get((view_id, entity))
