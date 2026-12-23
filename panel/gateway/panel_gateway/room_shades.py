"""The preset buttons a grouped shade carries in each room of the original.

Every group shade there has its own Tilt Open, Open and Close (the Cloffice adds
Privacy), and each button runs a scene. A room lists those scenes as separate
items, so this table says which shade each belongs to and in which place. It
grants nothing: a scene still runs only on its own grant.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

_LAUNDRY = ("tilt_open", "open", "close")
_CLOFFICE = ("tilt_open", "open", "privacy", "close")
# View, shade, scene prefix, buttons in the original's order.
_GROUPS = (
    ("rooms/kitchen-dining", "cover.kitchen_shade", "laundry_gateway_kitchen", _LAUNDRY),
    ("rooms/kitchen-dining", "cover.dining_room_shades", "laundry_gateway_dining_room", _LAUNDRY),
    ("rooms/living-room", "cover.livingroom_shades", "laundry_gateway_family_room", _LAUNDRY),
    ("rooms/study-foyer", "cover.study_shades", "laundry_gateway_office", _LAUNDRY),
    ("rooms/primary", "cover.primary_bedroom_shades", "laundry_gateway_main_bedroom", _LAUNDRY),
    ("rooms/primary", "cover.1_6", "laundry_gateway_main_bed_bath", _LAUNDRY),
    ("rooms/kids-bedrooms", "cover.blue_room_shades", "laundry_gateway_blue_room", _LAUNDRY),
    ("rooms/kids-bedrooms", "cover.pink_room_shades", "laundry_gateway_pink_room", _LAUNDRY),
    ("rooms/bed-bath-beyond", "cover.white_room_shades", "laundry_gateway_white_room", _LAUNDRY),
    ("rooms/bed-bath-beyond", "cover.1_7", "laundry_gateway_2nd_floor_bath", _LAUNDRY),
    ("rooms/entrance", "cover.1_4", "laundry_gateway_1st_floor_bath", _LAUNDRY),
    ("rooms/cloffice", "cover.cloffice_shade_combined", "upstairs_gateway_cloffice", _CLOFFICE),
)

# (view, scene) -> (shade, place, button)
SHADE_PRESETS: Mapping[tuple[str, str], tuple[str, int, str]] = MappingProxyType({
    (view, f"scene.{prefix}_{button}"): (shade, place, button)
    for view, shade, prefix, buttons in _GROUPS
    for place, button in enumerate(buttons, start=1)
})
