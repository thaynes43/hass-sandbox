"""A room whose devices report on their own while a display is used. Synthetic HA over stdio, no network."""

import asyncio
import json
import random
import sys
from dataclasses import replace

from bindings.compile import VIEWS, compile_views
from panel_gateway.config import DisplayIdentity
from panel_gateway.connected import PROFILE_ID
from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import LanControls, compile_lan_controls
from panel_gateway.room_power import item_key
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import ORIGIN, Harness

ROOM, WALL = "rooms/kitchen-dining", "192.168.77.11"
LAMP, SHADE, SPEAKER = "light.synthetic_lamp", "cover.kitchen_shade", "media_player.synthetic_speaker"
TV, FAN = "media_player.synthetic_tv", "fan.synthetic_fan"
NAMES = {"lamp": LAMP, "shade": SHADE, "speaker": SPEAKER, "tv": TV, "fan": FAN}
STATES = {"sensor.synthetic_weather": "16", LAMP: "on", SHADE: "open", SPEAKER: "playing", TV: "on", FAN: "on"}
ATTRIBUTES = {
    LAMP: {
        "supported_color_modes": ["color_temp"], "color_mode": "color_temp", "brightness": 128,
        "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6535, "color_temp_kelvin": 2703,
        # As most lights here: it lists its effects and never says which one it shows.
        "supported_features": 44, "effect": None,
        "effect_list": ["blink", "breathe", "candle", "channel_change", "fireplace", "none", "sparkle", "sunset"],
    },
    FAN: {
        "percentage": 33, "percentage_step": 16.66666667, "supported_features": 61,
        "preset_modes": ["normal", "breeze"], "preset_mode": "normal", "direction": "reverse",
    },
    SHADE: {"device_class": "shade", "supported_features": 255, "current_position": 40, "current_tilt_position": 0},
    SPEAKER: {
        "supported_features": 8322623, "volume_level": 0.3, "is_volume_muted": False, "device_class": "speaker",
        "media_title": "Synthetic Song With a Rather Long Name", "media_artist": "Nobody",
        "source_list": ["TV", "Line-in", "Synthetic Queue"], "source": "TV", "shuffle": False, "repeat": "off",
    },
    # Through a sound bar: it can be switched off, muted and stepped, and takes no level.
    TV: {"supported_features": 24377, "volume_level": 0.28, "is_volume_muted": False, "device_class": "tv",
         "source": "Input 1", "source_list": [f"Input {n}" for n in range(1, 5)] + [f"Synthetic App Number {n}" for n in range(1, 33)]},
}


def controls() -> LanControls:
    """One admitted control display, which is told its grants as a real one is."""
    source = {view: {"sensor.synthetic_weather": "sensors"} for view in VIEWS}
    source["home"] = {"sensor.synthetic_weather": "weather"}
    source[ROOM] = {LAMP: "lights", SHADE: "covers", SPEAKER: "media", TV: "media", FAN: "fans"}
    lamp, shade, speaker, tv, fan = ({"view": ROOM, "key": item_key(ROOM, entity), "entity": entity} for entity in NAMES.values())
    return compile_lan_controls(
        compile_views({"source": source, "labels": {}}), {WALL: DisplayIdentity("synthetic", PROFILE_ID)},
        {
            "enabled": True, "display_addresses": [WALL], "power_grants": [lamp, fan], "level_grants": [lamp, fan],
            "device_grants": [
                shade | {"actions": ["shade_open", "shade_close", "shade_stop"]}, speaker | {"actions": ["play", "pause", "volume"]},
                tv | {"actions": ["play", "pause", "volume"]},
            ],
        }, room_details=True,
    )


async def main() -> None:
    compiled = controls()
    h = Harness(states=STATES, policy=compiled.policy, command_burst=50)
    h.config = replace(h.config, displays={}, lan_displays=compiled.lan_displays, lan_controls=compiled)
    h.gateway = Gateway(h.config, transport=h.ha, clock=h.clock, rng=random.Random(7))
    async with h:
        h.ha.attributes = {entity: dict(values) for entity, values in ATTRIBUTES.items()}
        h.ha.apply_service_calls = False
        client = PanelClient(create_app(h.gateway), {"origin": ORIGIN, "x-forwarded-for": WALL})
        h.clients.append(client)
        assert await client.connect()
        keys = {name: item_key(ROOM, entity) for name, entity in NAMES.items()}
        print(json.dumps({"room": ROOM, "keys": keys, "grants": sorted(compiled.policy.actions)}), flush=True)
        context = ""
        last = {entity: {"s": STATES[entity], **values} for entity, values in ATTRIBUTES.items()}
        for line in sys.stdin:
            before = len(h.ha.service_calls)
            for frame in json.loads(line):
                if "device" in frame:
                    # One report of HA's, which holds only what changed: a shade told to go where it
                    # already says it goes reports a state and no position. Nothing new is no report.
                    # ``ours`` marks it as the result of the display's last command.
                    entity = NAMES[frame["device"]]
                    known = last[entity]
                    news = {"s": frame["s"]} if frame.get("s", known["s"]) != known["s"] else {}
                    moved = {name: value for name, value in frame.get("a", {}).items() if known.get(name) != value}
                    known |= news | moved
                    if news or moved:
                        change = {"c": context if frame.get("ours") else "ctx-elsewhere", **news, **({"a": moved} if moved else {})}
                        h.ha.push_raw_event({"c": {entity: {"+": change}}})
                else:
                    if frame["type"] == "command":
                        context = h.ha.ack_context = h.ha.new_context()
                    await client.send(frame)
                await h.clock.advance(0)
            await h.clock.advance(0.3)
            calls = [[c["service"], c.get("service_data")] for c in h.ha.service_calls[before:]]
            wire = json.dumps({"frames": client.drain(), "calls": calls})
            assert not any(entity in wire for entity in NAMES.values())
            print(wire, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
