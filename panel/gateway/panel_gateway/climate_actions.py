"""Home thermostat ranges and the matching tiles from the Connect climate popup.

The shared dispatcher owns display authorization and the HA connection. Only
opaque Home binding keys leave this module. A key or revision grants no access.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import Any, Protocol

from panel_gateway.room_power import item_key


# Structural subset for isolated development until the shared CardContext lands.
class CardContext(Protocol):
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


# In popup order. Never infer a floor from a label or position in a subscription.
_FLOORS = {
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
_BY_KEY = {item_key("home", entity): entity for entity in _FLOORS}
SERVICES = frozenset({("climate", "set_temperature")})
TARGETS = frozenset(_FLOORS)
FIELDS: dict[str, frozenset[str]] = {
    entity: frozenset({"supported_features", "min_temp", "max_temp", "target_temp_step"})
    for entity in TARGETS
}

_RANGE_FEATURE = 2  # HA ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
_GAP = 2  # Same minimum separation as the two-zone relay contract.
_STEPS = {"lowDown": -1, "lowUp": 1, "highDown": -1, "highUp": 1}


def _number(value: object) -> float | None:
    # Bound before conversion, including arbitrarily large JSON integers.
    if not isinstance(value, (float, int)) or isinstance(value, bool) or not -1000 <= value <= 1000:
        return None
    return float(value)


def _range(ctx: CardContext, entity: str) -> dict[str, Any] | None:
    mode = ctx.states.get(entity)
    attrs = ctx.attributes.get(entity, {})
    features = attrs.get("supported_features")
    if (
        mode not in ("auto", "heat_cool") or attrs.get("temperature") is not None
        or type(features) is not int or features < 0 or not features & _RANGE_FEATURE
    ):
        return None
    low = _number(attrs.get("target_temp_low"))
    high = _number(attrs.get("target_temp_high"))
    minimum = _number(attrs.get("min_temp"))
    maximum = _number(attrs.get("max_temp"))
    # The Fahrenheit card defaults to whole degrees when HA omits the step.
    step = _number(attrs.get("target_temp_step", 1))
    if low is None or high is None or minimum is None or maximum is None or step not in (0.5, 1):
        return None
    # Intersect reported limits with the existing Panel temperature envelope.
    lower, upper = max(60, minimum), min(80, maximum)
    if not lower <= low < high <= upper or high - low < _GAP:
        return None
    choices = {}
    for name, direction in _STEPS.items():
        heat = name.startswith("low")
        source = low if heat else high
        # A fractional report moves to the adjacent grid point. Keep the
        # untouched endpoint exactly as reported, never round both.
        index = math.floor(source / step) if direction > 0 else math.ceil(source / step)
        target = (index + direction) * step
        gap = high - target if heat else target - low
        if lower <= target <= upper and gap >= _GAP:
            choices[name] = target
    basis = json.dumps([entity, mode, low, high, minimum, maximum, step])
    revision = hashlib.sha256(basis.encode()).hexdigest()[:32]
    return {"mode": mode, "low": low, "high": high, "revision": revision, "choices": choices}


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    if type(body) is not dict or type(body.get("op")) is not str:
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    if body == {"op": "read"}:
        return {"zones": [
            {
                "key": key,
                "members": [item_key("home", sensor) for sensor in _FLOORS[entity] if sensor in ctx.entities],
                "range": _range(ctx, entity),
            }
            for key, entity in _BY_KEY.items() if entity in ctx.entities
        ]}
    if body["op"] != "range" or set(body) != {"op", "key", "revision", "action"}:
        raise ValueError("rejected")
    key, revision, action = body["key"], body["revision"], body["action"]
    if (
        type(key) is not str or key not in _BY_KEY or type(action) is not str or action not in _STEPS
        or type(revision) is not str or not re.fullmatch("[0-9a-f]{32}", revision)
    ):
        raise ValueError("rejected")
    entity = _BY_KEY[key]
    if entity not in ctx.entities:
        raise ValueError("rejected")
    current = _range(ctx, entity)
    if current is None:
        raise ValueError("unavailable")
    if current["revision"] != revision:
        raise ValueError("conflict")
    if action not in current["choices"]:
        raise ValueError("rejected")
    data = {"target_temp_low": current["low"], "target_temp_high": current["high"]}
    data["target_temp_low" if action.startswith("low") else "target_temp_high"] = current["choices"][action]
    await ctx.call("climate", "set_temperature", entity, data)
    # The service ACK alone says nothing about a subsequent thermostat report.
    return {"status": "sent"}
