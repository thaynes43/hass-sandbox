"""Plain names for the room rows whose Home Assistant name is an ID or a device model (OP1449).

A room row takes its name from the first of these that knows its exact view and entity:
the original card's own tile name (``room_main``, ``room_upstairs``, ``room_exterior``), this
table, then the fixed label of the room summary (``room_facts``). Only a row that none of
them knows keeps the name in the binding.

The original Front Yard draws its lights as icons on a picture, without words. Their names
here are the plain part of the light's own name. The three thermostat readings sit inside
the original's Upstairs Ecobee card, which names them by place in the card.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

_YARD = "rooms/front-yard"
NAMES: Mapping[tuple[str, str], str] = MappingProxyType({
    (_YARD, "light.front_yard_hue_lily_lights"): "Lily Lights",
    (_YARD, "light.front_yard_hue_calla_lights"): "Calla Lights",
    (_YARD, "light.outdoor_front_porch_lights"): "Front Porch Lights",
    (_YARD, "light.downstairs_front_door_inovelli_on_off"): "Front Door Light",
    (_YARD, "light.front_yard_lamp_post_hue_edison"): "Lamp Post",
    **{
        (_YARD, f"light.front_yard_{side}_hue_{flower}_{number:02d}"): f"{side.title()} {flower.title()} {number}"
        for flower, count in (("calla", 4), ("lily", 3)) for side in ("left", "right") for number in range(1, count + 1)
    },
    ("rooms/primary", "sensor.second_floor_ecobee_temperature"): "Upstairs temperature",
    ("rooms/primary", "sensor.second_floor_ecobee_target_temperature"): "Upstairs target temperature",
    ("rooms/primary", "sensor.second_floor_ecobee_humidity"): "Upstairs humidity",
})
