"""A thermostat's target, mode, preset and fan, from Home's Climate sheet or from its own room.

The shared dispatcher owns display authorization and the HA connection. Only opaque binding
keys leave this module, and a key grants no access. ``climate_facts`` says what a thermostat
offers, to the display and here alike.

A display names the value that it wants, never a step from a reading. So a finger can cross ten
degrees in one move, and two walls that ask at once each mean what they say.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from panel_gateway.card_context import Refused
from panel_gateway.climate_facts import FLOORS, climate_choices, climate_target, number
from panel_gateway.connected import VIEW_IDS
from panel_gateway.room_power import item_key


# Structural subset of the shared CardContext for offline tests.
class CardContext(Protocol):
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


_BY_KEY = {(view, item_key(view, entity)): entity for view in VIEW_IDS for entity in FLOORS}
# By operation: the service, and what its value is called there.
_CHOICES = {
    "mode": ("set_hvac_mode", "hvac_mode"), "preset": ("set_preset_mode", "preset_mode"), "fan": ("set_fan_mode", "fan_mode"),
}
SERVICES = frozenset({("climate", "set_temperature"), *(("climate", service) for service, _ in _CHOICES.values())})
TARGETS = frozenset(FLOORS)

_ONE = frozenset({"heat", "cool"})
_TWO = frozenset({"auto", "heat_cool"})
_GAP = 2  # Same minimum separation as the two-zone relay contract.
_ENDS = {"low": "target_temp_low", "high": "target_temp_high"}

# HA polls an ecobee every three minutes. What it has not reported well after that was not taken.
_REPORTS_WITHIN = 300
# By thermostat, the last pair sent: the reading it was sent for, when, and both ends.
_Pair = dict[str, float]
_sent: dict[str, tuple[tuple[str, float, float], float, _Pair]] = {}


def on_report(states: Mapping[str, str], attributes: Mapping[str, Mapping[str, Any]]) -> None:
    """Takes every report that reaches the gateway. Any other reading than the one a pair was sent for settles that
    pair. The next command would look too late: by then somebody can have set the old reading again."""
    for entity, (asked, _, _) in list(_sent.items()):
        # Without a state the gateway does not follow this thermostat now, and that is no report.
        if entity in states:
            ends = attributes.get(entity, {})
            if asked != (states[entity], number(ends.get("target_temp_low")), number(ends.get("target_temp_high"))):
                del _sent[entity]


def _pair(ctx: CardContext, entity: str, reading: tuple[str, float, float]) -> _Pair:
    """Both ends as last asked for. HA takes only a whole pair, so a change to one end must carry a change
    to the other end that is not reported yet, or it would take that back."""
    if entity in _sent:
        asked, at, pair = _sent[entity]
        if asked == reading and ctx.now - at < _REPORTS_WITHIN:
            return pair
        del _sent[entity]
    return {"target_temp_low": reading[1], "target_temp_high": reading[2]}


def _wanted(body: dict[str, Any], limits: dict[str, Any]) -> dict[str, float]:
    """The degrees that were asked for: inside the thermostat's own limits and on its own grid."""
    wanted = {}
    for name in body.keys() - {"op", "key", "mode"}:
        value = number(body[name])
        if value is None or not limits["min"] <= value <= limits["max"] or value % limits["step"]:
            raise ValueError("rejected")
        wanted[name] = value
    return wanted


def _target(ctx: CardContext, entity: str, body: dict[str, Any]) -> tuple[_Pair, tuple[str, float, float] | None]:
    names = body.keys() - {"op", "key", "mode"}
    one = names == {"temperature"}
    if type(body.get("mode")) is not str or body.keys() < {"op", "key", "mode"} or not (one or (names and names <= _ENDS.keys())):
        raise ValueError("rejected")
    mode = ctx.states.get(entity)
    reported = ctx.attributes.get(entity, {})
    limits = climate_target(reported)
    if limits is None or mode is None or not limits["one" if one else "two"]:
        raise ValueError("unavailable")
    # A target for Heat says nothing about Cool. Somebody changed the mode under the finger.
    if mode != body["mode"]:
        raise ValueError("conflict")
    if mode not in (_ONE if one else _TWO):
        raise ValueError("rejected")
    wanted = _wanted(body, limits)
    if one:
        return {"temperature": wanted["temperature"]}, None
    low, high = number(reported.get("target_temp_low")), number(reported.get("target_temp_high"))
    if low is None or high is None:
        raise ValueError("unavailable")
    reading = (mode, low, high)
    pair = {**_pair(ctx, entity, reading), **{_ENDS[name]: value for name, value in wanted.items()}}
    if pair["target_temp_high"] - pair["target_temp_low"] < _GAP:
        raise ValueError("rejected")
    return pair, reading


async def handle(ctx: CardContext, body: dict[str, Any], view: str = "home") -> dict[str, Any]:
    if type(body) is not dict or type(body.get("op")) is not str:
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    op, key = body["op"], body.get("key")
    entity = _BY_KEY.get((view, key)) if type(key) is str else None
    if entity is None or entity not in ctx.entities:
        raise ValueError("rejected")
    reading = None
    if op == "target":
        data: dict[str, Any]
        data, reading = _target(ctx, entity, body)
        service = "set_temperature"
    elif op in _CHOICES and body.keys() == {"op", "key", "value"}:
        service, name = _CHOICES[op]
        offered = climate_choices(ctx.attributes.get(entity, {})).get(op)
        if offered is None or entity not in ctx.states:
            raise ValueError("unavailable")
        if type(body["value"]) is not str or body["value"] not in offered:
            raise ValueError("rejected")
        data = {name: body["value"]}
    else:
        raise ValueError("rejected")
    left = True
    try:
        await ctx.call("climate", service, entity, data)
    except Refused:
        # An answer, unlike silence: the ecobee integration fails a call only before the thermostat takes it.
        left = False
        raise ValueError("rejected") from None
    except ValueError as exc:
        left = str(exc) == "unconfirmed"
        raise
    finally:
        if left and reading is not None:
            _sent[entity] = (reading, ctx.now, data)
            # The thermostat's report can be here before the answer to the call.
            on_report(ctx.states, ctx.attributes)
    # The service ACK alone says nothing about a subsequent thermostat report.
    return {"status": "sent"}
