"""What a thermostat offers and what it does now, beside its state and targets.

A climate item carries these as ``details``: the modes, presets and fan modes it can be set to,
the limits of a target, and what its more-info page says of the program, the equipment and the
sensors in use, in finished words. The same reading admits a command (``climate_actions``), so that
a display can only show and send what the device has. Only fixed, bounded words and numbers pass.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

# The sensors on the floor of a thermostat, in the order of the original's popup. Never infer a floor from a label.
FLOORS = {
    "climate.first_floor_ecobee": (
        "sensor.first_floor_ecobee_temperature",
        "sensor.first_floor_ecobee_humidity",
        "binary_sensor.first_floor_ecobee_occupancy",
        "binary_sensor.ecobee_mudroom_sensor_occupancy",
        "binary_sensor.ecobee_dining_room_sensor_occupancy",
        "binary_sensor.ecobee_study_sensor_occupancy",
    ),
    "climate.second_floor_ecobee": (
        "sensor.second_floor_ecobee_temperature",
        "sensor.second_floor_ecobee_humidity",
        "binary_sensor.second_floor_ecobee_occupancy",
        "binary_sensor.ecobee_pink_room_sensor_occupancy",
        "binary_sensor.ecobee_white_room_sensor_occupancy",
        "binary_sensor.ecobee_blue_room_sensor_occupancy",
    ),
}

# HA ClimateEntityFeature bits.
_SINGLE, _RANGE, _FAN, _PRESET = 1, 2, 8, 16
MODES = ("off", "heat", "cool", "auto", "heat_cool")
LISTS = frozenset({"hvac_modes", "fan_modes", "active_sensors"})
READS = LISTS | {
    "preset_modes",  # A fan has these as well, so they are kept as every device's own names are.
    "supported_features", "min_temp", "max_temp", "target_temp_step",
    "preset_mode", "fan_mode", "climate_mode", "equipment_running", "fan_min_on_time",
}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_LABELS = {
    "heat_cool": "Heat/Cool", "temp": "Holding a temperature",
    # What an ecobee calls its equipment.
    "auxHeat1": "Heat", "auxHeat2": "Heat, stage 2", "auxHeat3": "Heat, stage 3", "heatPump": "Heat pump",
    "heatPump2": "Heat pump, stage 2", "compCool1": "Cooling", "compCool2": "Cooling, stage 2",
}
# A name to read: not blank, and without control, line or direction characters.
_TEXT = re.compile(r"(?=.*\S)[^\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]{1,80}")


def words(raw: object) -> tuple[str, ...] | None:
    """One of the lists of names, or nothing where it is not a plain one."""
    if type(raw) not in (list, tuple) or not raw or len(raw) > 24:  # type: ignore[arg-type]
        return None
    if any(type(name) is not str or not _TEXT.fullmatch(name) for name in raw):  # type: ignore[attr-defined]
        return None
    return tuple(raw) if len(set(raw)) == len(raw) else None  # type: ignore[arg-type, call-overload]


def number(value: object) -> float | None:
    # Bound before any conversion, including arbitrarily large JSON integers. Not-a-number fails this too.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not -1000 <= value <= 1000:
        return None
    return value


def _names(value: object) -> list[str]:
    """What can be chosen. One odd name leaves the whole list out: a choice may not be a guess.

    The presets come as ``upstream.name_list`` keeps them: one text, a name on each line.
    """
    found = words(value.split("\n") if type(value) is str else value)
    return list(found) if found and all(_NAME.fullmatch(name) for name in found) else []


def _name(value: object) -> str | None:
    return value if type(value) is str and _NAME.fullmatch(value) else None


def _label(value: str) -> str:
    """A device's own word as a person would write it: "away_indefinitely" and "ventilatorLow" are plain English."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", value).replace("_", " ")
    return _LABELS.get(value) or spaced[:1].upper() + spaced[1:].lower()


def climate_choices(reported: Mapping[str, object]) -> dict[str, list[str]]:
    """By operation, what the thermostat can be set to. One that has nothing to choose is left out."""
    bits = reported.get("supported_features")
    bits = bits if type(bits) is int and bits > 0 else 0
    offered = _names(reported.get("hvac_modes"))
    # HA's two automatic modes stay two, also when both exist.
    found = {"mode": [name for name in MODES if name in offered]}
    if bits & _PRESET:
        # Home first. The others keep the thermostat's order.
        found["preset"] = sorted(_names(reported.get("preset_modes")), key=lambda name: name != "home")
    if bits & _FAN:
        found["fan"] = _names(reported.get("fan_modes"))
    return {op: names for op, names in found.items() if len(names) > 1}


def climate_target(reported: Mapping[str, object]) -> dict[str, Any] | None:
    """The scale of a target. Its ends lie on its own grid: 44.6 to 95 in half degrees starts at 45."""
    bits = reported.get("supported_features")
    bits = bits if type(bits) is int and bits > 0 else 0
    low, high = number(reported.get("min_temp")), number(reported.get("max_temp"))
    # HA's Fahrenheit card moves by whole degrees when the step is missing.
    step = number(reported.get("target_temp_step", 1))
    if not bits & (_SINGLE | _RANGE) or low is None or high is None or step not in (0.5, 1):
        return None
    low, high = math.ceil(low / step) * step, math.floor(high / step) * step
    return {"min": low, "max": high, "step": step, "one": bool(bits & _SINGLE), "two": bool(bits & _RANGE)} if low < high else None


def climate_details(reported: Mapping[str, object]) -> dict[str, Any]:
    """In words, ready to be shown: ``keys`` to press, the ``target``'s scale, and ``rows`` of what else it reports."""
    choices, target = climate_choices(reported), climate_target(reported)
    now = {op: _name(reported.get(op + "_mode")) for op in ("preset", "fan")}
    keys = [
        # The mode is the item's own state. A preset may be one that nobody can choose, such as a held temperature.
        {"op": op, "name": op.capitalize(), "now": now.get(op), "all": [[name, _label(name)] for name in names]}
        for op, names in choices.items()
    ]
    rows = [[op.capitalize(), _label(name)] for op, name in now.items() if name]
    program = reported.get("climate_mode")
    if type(program) is str and _TEXT.fullmatch(program):
        rows.append(["Program", program])
    running = reported.get("equipment_running")
    if type(running) is str:
        # An empty text is a reading: nothing runs.
        parts = [part for part in running.split(",") if part]
        if len(parts) <= 12 and all(re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,31}", part) for part in parts):
            rows.append(["Running now", ", ".join(map(_label, parts)) or "Nothing"])
    minutes = number(reported.get("fan_min_on_time"))
    if minutes is not None and 0 <= minutes <= 60:
        rows.append(["Fan at least", f"{minutes:g} minutes an hour"])
    sensors = words(reported.get("active_sensors"))
    if sensors:
        rows.append(["Sensors in use", ", ".join(sensors)])
    if target:
        rows.append(["Can be set to", f"{target['min']:g}° to {target['max']:g}°"])
    found = {"keys": keys, "target": target, "rows": rows}
    return {name: value for name, value in found.items() if value}
