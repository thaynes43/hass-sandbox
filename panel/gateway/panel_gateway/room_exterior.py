"""Ordered exterior room cards from the public UniFi Connect dashboard.

Front Yard keeps its existing picture-element position map. Each tuple here is
an entity, section heading and display label; an empty heading is the top grid.
"""

ROOMS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "rooms/shed": (
        (
            "sensor.shed_ebike_power_switch_electric_consumption_w",
            "",
            "E-Bike Consumption",
        ),
        ("switch.shed_ebike_power_switch", "", "E-Bike"),
        (
            "sensor.shed_mombike_power_switch_electric_consumption_w",
            "",
            "Mom-Bike Consumption",
        ),
        ("switch.shed_mombike_power_switch", "", "Mom-Bike"),
        (
            "switch.shed_exterior_lights_shelly_relay",
            "Lights, Door & Fan",
            "Flowerbox Lights",
        ),
        (
            "binary_sensor.shed_door_open_closed_sensor_window_door_is_open",
            "Lights, Door & Fan",
            "Door Open/Close",
        ),
        (
            "sensor.shed_fan_power_switch_electric_consumption_w",
            "Lights, Door & Fan",
            "Fan Consumption",
        ),
        ("switch.shed_fan_power_switch", "Lights, Door & Fan", "Fan Power"),
    ),
    "rooms/back-yard": (
        ("light.downstairs_kitchen_back_yard_spotlight", "", "Back Yard Spotlight"),
        ("light.garage_back_yard_inovelli_dimmer", "", "Side Door Light"),
        ("switch.back_yard_retaining_wall_lights_relay", "", "Retaining Wall Lights"),
        ("media_player.back_yard", "", "Back Yard Sonos"),
    ),
    "rooms/driveway-garage": (
        ("light.garage_interior_lights", "Garage", "Garage Lights"),
        ("light.garage_interior_side_inovelli_presence", "Garage", "Side Lights"),
        ("cover.ratgdov25i_4a0325_door", "Garage", "Tesla Door"),
        ("cover.ratgdov25i_dbfa50_door", "Garage", "Wagoneer Door"),
        ("lock.side_door_lock", "Garage", "Side Door Lock"),
        ("light.garage_driveway_inovelli_dimmer", "Driveway", "Driveway Lights"),
    ),
    "rooms/entrance": (
        ("light.downstairs_entrance_lights", "Entrance", "Entrance Lights"),
        ("light.downstairs_entrance_inovelli_presence", "Entrance", "Motion Light"),
        (
            "light.downstairs_bathroom_vanity_inovelli_presence",
            "First Floor Bathroom",
            "Vanity Lights",
        ),
        (
            "light.downstairs_bathroom_shower_inovelli_on_off",
            "First Floor Bathroom",
            "Shower Light",
        ),
        (
            "light.downstairs_bathroom_fan_light_inovelli_on_off",
            "First Floor Bathroom",
            "Fan Light",
        ),
        ("light.downstairs_bathroom_night_light", "First Floor Bathroom", "Night Light"),
        ("cover.1_4", "First Floor Bathroom", "Bathroom Shade"),
        ("light.downstairs_mudroom_lights", "Mudroom", "Mudroom Lights"),
        ("light.downstairs_mudroom_inovelli_presence", "Mudroom", "Motion Light"),
        ("light.downstairs_mudroom_night_light", "Mudroom", "Night Light"),
        ("lock.mudroom_door_lock", "Mudroom", "Mudroom Door"),
    ),
}
