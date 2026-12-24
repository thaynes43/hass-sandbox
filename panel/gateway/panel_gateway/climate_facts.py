"""What a thermostat offers and what it does now, beside its state and targets.

A climate item carries these as ``details``: the modes, presets and fan modes it can be set to,
the limits of a target, and what its more-info page says of the program, the equipment and the
sensors in use, in finished words. The same reading admits a command (``climate_actions``), so that
a display can only show and send what the device has. Only fixed, bounded words and numbers pass.
``climate_reading`` adds what Home, a room's tile and the climate sheet say of its state.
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


# -- its reading ---------------------------------------------------------------------------

_NONE = "Not reported"
_FIGURE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", re.ASCII | re.IGNORECASE)
_SHARES = ("current_humidity", "humidity")
# The other attributes a row can name, in the order of the sheets. The rest has its own name for a label.
_ROWS = {
    "unit_of_measurement": "Unit", "temperature": "Temperature", "current_temperature": "Current temperature",
    "target_temp_low": "Heat target", "target_temp_high": "Cool target", "current_humidity": "Current humidity",
    "humidity": "Humidity", "device_class": "Type", "hvac_action": "Activity",
}


def _figure(value: object) -> float | None:
    """A measurement, also one that came as text. No temperature and no share is near the bound."""
    if isinstance(value, str) and _FIGURE.fullmatch(value.strip()):
        value = float(value)
    return value if not isinstance(value, bool) and isinstance(value, (int, float)) and abs(value) < 1e6 else None


def _tenths(value: float) -> str:
    """To one decimal and none for a whole number, with a half rounded up as a display rounds it."""
    return f"{math.floor(value * 10 + 0.5) / 10:.1f}".removesuffix(".0")


def _plain(value: str) -> str:
    text = value.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _line(name: str, value: object) -> str:
    """One attribute in words. A value that is no measurement is said as it was sent."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    figure = _figure(value)
    if name in _SHARES and figure is not None and 0 <= figure <= 100:
        return f"{math.floor(figure + 0.5)}%"
    if figure is not None and name in ("temperature", "current_temperature", "target_temp_low", "target_temp_high"):
        return _tenths(figure) + "°"
    if name in ("device_class", "hvac_action"):
        return _plain(str(value))
    if isinstance(value, (int, float)):
        return f"{value:g}" if name in _SHARES else _tenths(value)
    return str(value)


def _gap(current: str | None, single: str | None, low: str | None, high: str | None) -> str | None:
    """How the temperature stands to the target, from the numbers as they are shown, so that the words agree with them."""

    def over(first: str, second: str) -> float:
        return round(float(first[:-1]) - float(second[:-1]), 1)

    if current is None:
        return None
    if single is not None:
        gap = over(current, single)
        return f"{_tenths(abs(gap))}° {'above' if gap > 0 else 'below'} target" if gap else "At target"
    # A pair out of order is shown as sent but says nothing about the reading.
    if low is None or high is None or over(high, low) < 0:
        return None
    if (under := over(low, current)) > 0:
        return f"{_tenths(under)}° below heat target"
    return f"{_tenths(above)}° above cool target" if (above := over(current, high)) > 0 else "Within target range"


def _sheet(state: str, sent: Mapping[str, object]) -> dict[str, Any]:
    """The climate sheet's lines. What was not sent is said to be not reported: never off, idle or a number."""
    live = state not in ("unavailable", "unknown") and bool(_plain(state))
    named = {name: _line(name, sent[name]) for name in (*_ROWS, *sorted(sent.keys() - _ROWS.keys())) if name in sent}
    # Only a number is set large. Any other text stays a row, in its own words.
    large = {name: text for name, text in named.items() if live and re.fullmatch(r"-?\d+(?:\.\d+)?°", text)}
    current, single = large.get("current_temperature"), large.get("temperature")
    # A pair sent beside a single target stays as rows.
    low, high = (None, None) if single else (large.get("target_temp_low"), large.get("target_temp_high"))
    temps = [["Current", current]]
    if low and high:
        temps.append(["Target", f"{low} – {high}"])
    elif low or high:
        temps += [["Heat target", low], ["Cool target", high]]
    else:
        temps.append(["Target", single])
    shown = {"current_temperature": current, "temperature": single, "target_temp_low": low, "target_temp_high": high}
    mode = _plain(state) or _NONE
    return {
        "live": live, "mode": mode, "temps": temps, "gap": None if state == "off" else _gap(current, single, low, high),
        "status": [["Mode", mode], ["Activity", named.get("hvac_action") or _NONE], *([_ROWS[name], named[name]] for name in _SHARES if name in named)],
        "rows": [[_ROWS.get(name) or _plain(name), text] for name, text in named.items() if name not in (*_SHARES, "hvac_action") and not shown.get(name)],
    }


def climate_reading(label: str, state: str, sent: Mapping[str, object]) -> dict[str, Any]:
    """What a thermostat says, in words: its ``tile`` in a room, its ``glance`` on Home and its lines on the climate ``sheet``.

    Its mode is the state, ``unavailable`` or ``unknown`` without a reading. ``sent`` are the attributes that leave with it.
    """
    sheet = _sheet(state, sent)
    live, mode = sheet["live"], sheet["mode"]
    tone = "na" if not live else "idle" if state == "off" else "on"
    current, single = _figure(sent.get("current_temperature")), _figure(sent.get("temperature"))
    low, high = _figure(sent.get("target_temp_low")), _figure(sent.get("target_temp_high"))
    # An automatic mode reports two targets in place of the single one. The pair counts only when both are in order.
    pair = (low, high) if state in ("auto", "heat_cool") and low is not None and high is not None and -76 <= low <= high <= 212 else None
    now = None if current is None else _tenths(current)
    # Home has the scale that the thermostat names. A tile and the sheet have a degree sign.
    unit = sent.get("unit_of_measurement")
    unit = unit if unit in ("°C", "°F", "K") else "°"
    aim = _tenths(single) if single is not None else "–".join(map(_tenths, pair)) if pair else None
    doing = sent.get("hvac_action")
    # Heating or cooling right now, unless the mode rules it out.
    active = doing if (doing == "heating" and (state == "heat" or pair)) or (doing == "cooling" and (state == "cool" or pair)) else ""
    target = None if aim is None else aim.replace("–", "°–") + "°"
    does = _plain(doing) if isinstance(doing, str) else mode
    humid = next((_line(name, sent[name]) for name in _SHARES if (figure := _figure(sent.get(name))) is not None and 0 <= figure <= 100), "")
    tile = {
        "value": mode if not live or now is None else f"{now}°", "tone": tone,
        "detail": " · ".join(part for part in (f"{does} to {target}" if target else does, humid and f"{humid} humidity") if part) if live else "",
    }
    if live and now is not None and (target or state == "off"):
        tile["glance"] = f"{now}° · Off" if state == "off" else f"{now}° → {target}"
    elif live and pair and single is None:
        tile["glance"] = target
    return {
        "tile": tile, "sheet": {"tone": tone, **sheet},
        "glance": {
            "label": re.sub(r"\s+ecobee$", "", label, flags=re.IGNORECASE) or label, "mode": mode, "tone": tone, "unit": unit,
            "current": now if live else None, "target": f"{aim}{unit}" if live and aim is not None else None,
            "active": active, "doing": _plain(active) or mode,
        },
    }
