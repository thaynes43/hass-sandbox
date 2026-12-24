"""Choices from a device's own list of names, and the other settings of a room device (``PANEL_ROOM_DETAILS``).

Part of ``room_details``: the same switch, and no grant of its own.

- a light's ``level`` grant adds ``key_effect``: the effects it lists
- a fan's ``level`` grant adds ``key_mode`` (such as Breeze) and ``key_direction``
- a player's ``volume`` grant adds ``key_source``, ``key_shuffle`` and ``key_repeat``

No name comes from a display. A key carries the place of its name in the list and a mark of the name.
So a list that changed between the reading and the press is refused. The name itself is taken from the
device's own list as the call goes out, with nothing awaited in between.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any
from zlib import crc32

from panel_gateway.connected import ConnectedFeature
from panel_gateway.policy import ActionSpec, PolicyError, ServiceCall
from panel_gateway.room_details import (
    DetailCall,
    Details,
    Reported,
    _features,
    _key_action,
    light_details,
)
from panel_gateway.room_keys import Key, Row, key, offered_as, row

MAX_NAMES = 64
_LONG = 6  # more keys than this fold away behind the row's name
# What lights call having no effect.
_PLAIN = frozenset({"none", "off"})
# HA feature bits.
_EFFECT, _DIRECTION, _MODE, _SOURCE, _SHUFFLE, _REPEAT = 4, 4, 8, 2048, 32768, 262144
_REPEATS = ("off", "all", "one")
_WAYS = ("forward", "reverse")
# The one value of each call that names something, and the device's list that it comes from.
_LISTS = {
    ("light", "turn_on", "effect"): "effect_list",
    ("fan", "set_preset_mode", "preset_mode"): "preset_modes",
    ("media_player", "select_source", "source"): "source_list",
}


def _names(reported: Reported, listed: str) -> list[str]:
    """The names as ``upstream_value`` keeps them: one text, a name on each line."""
    text = reported.get(listed)
    return text.split("\n")[:MAX_NAMES] if isinstance(text, str) and text else []


@dataclass(frozen=True)
class PickCall(ServiceCall):
    """One place in the device's own list."""

    name: str = ""
    at: int = 0

    @property
    def well_formed(self) -> bool:
        return (
            (self.domain, self.service, self.name) in _LISTS and self.volume_level is None
            and type(self.at) is int and 0 <= self.at < MAX_NAMES and self.entity_id.split(".", 1)[0] == self.domain
        )

    def service_data(self) -> dict[str, Any]:
        raise PolicyError("choice_unread")  # it has no value without the list

    def data_for(self, reported: Mapping[str, object]) -> dict[str, Any]:
        names = _names(reported, _LISTS[self.domain, self.service, self.name])
        if self.at >= len(names):
            raise PolicyError("choice_gone")
        return {self.name: names[self.at]}


def _words(name: str) -> str:
    """``channel_change`` is ``Channel change``. A name with a capital of its own is written as it is."""
    return name if name != name.lower() else (name[0].upper() + name[1:]).replace("_", " ")


def _mark(name: str) -> int:
    return crc32(name.encode()) % 101


def _choices(reported: Reported, listed: str, ready: bool = True) -> list[Key]:
    return [
        key(name, _words(name), given={"at": at, "mark": _mark(name)}, ready=ready)
        for at, name in enumerate(_names(reported, listed))
    ]


def choice_row(reported: Reported, op: str, name: str, keys: list[Key], now: object) -> list[Row]:
    keys = [key for key in keys if key[1].strip()]  # a key without a name says nothing
    found = row(keys, op=op, name=name, now=now if isinstance(now, str) else None)
    return [{**line, "fold": True} for line in found] if len(keys) > _LONG else found


def _pick(feature: ConnectedFeature, op: str, service: str, name: str, *, blind: bool = False, slow: str = "") -> ActionSpec:
    calls = [PickCall(feature.kind, service, feature.entity, name=name, at=at) for at in range(MAX_NAMES)]

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        at: int = args["at"]
        if at >= MAX_NAMES:
            raise PolicyError("args_type")
        return calls[at]  # ``offered`` has compared the mark

    def arrived(args: Mapping[str, Any], _state: str | None, known: Reported) -> bool:
        # The list as it is now. In another list this place may hold another name, and then nothing is proven.
        at: int = args["at"]
        names = _names(known, slow)
        return at < len(names) and known.get(name) == names[at] and _mark(names[at]) == args["mark"]

    action = _key_action(
        feature, op, {(at,): call for at, call in enumerate(calls)},  # type: ignore[misc]
        lambda args, before, _state, reported: reported.get(name) == offered_as(before, op, args),
        args={"at": "percent", "mark": "percent"}, reads=frozenset({name, slow} - {""}), timeout=20.0 if slow else None,
        arrived=arrived if slow else None,
    )
    # Most lights never say which effect they show. Only that HA took it can be known.
    return replace(action, resolve=resolve, settled=(lambda _value: True) if blind else None)


def effect_details(reported: Reported) -> Details:
    found = light_details(reported)
    names = _choices(reported, "effect_list") if _features(reported) & _EFFECT else []
    names.sort(key=lambda each: each[0].lower() not in _PLAIN)  # the way back to normal light comes first
    rows = choice_row(reported, "key_effect", "Effect", names, reported.get("effect"))
    return {**found, "keys": rows} if rows else found


def effect_keys(feature: ConnectedFeature) -> list[ActionSpec]:
    return [_pick(feature, "key_effect", "turn_on", "effect", blind=True)]


def fan_details(reported: Reported) -> Details:
    bits, way = _features(reported), reported.get("direction")
    rows = choice_row(reported, "key_mode", "Mode", _choices(reported, "preset_modes") if bits & _MODE else [], reported.get("preset_mode"))
    if bits & _DIRECTION and way in _WAYS:
        rows += choice_row(reported, "key_direction", "Direction", [
            key(each, _words(each), given={"at": at}) for at, each in enumerate(_WAYS)
        ], way)
    return {"keys": rows} if rows else {}


def fan_keys(feature: ConnectedFeature) -> list[ActionSpec]:
    return [
        _pick(feature, "key_mode", "set_preset_mode", "preset_mode"),
        _key_action(
            feature, "key_direction",
            {(at,): DetailCall("fan", "set_direction", feature.entity, name="direction", amount=way) for at, way in enumerate(_WAYS)},
            lambda args, _before, _state, reported: reported.get("direction") == _WAYS[args["at"]],
            args={"at": "percent"}, reads=frozenset({"direction"}),
        ),
    ]


def source_row(reported: Reported, ready: bool) -> list[Row]:
    names = _choices(reported, "source_list", ready) if _features(reported) & _SOURCE else []
    return choice_row(reported, "key_source", "Source", names, reported.get("source"))


def order_keys(reported: Reported, ready: bool) -> tuple[list[Key], list[Key]]:
    """Shuffle, and Repeat, which goes on to the next of its three as in Home Assistant."""
    bits, mixed, again = _features(reported), reported.get("shuffle"), reported.get("repeat")
    return (
        [key("key_shuffle", "Shuffle", draw="shuffle", given={"on": not mixed}, on=mixed, ready=ready)] if bits & _SHUFFLE and type(mixed) is bool else [],
        [key(
            "key_repeat", "Repeat one" if again == "one" else "Repeat", draw="repeat",
            given={"at": (_REPEATS.index(again) + 1) % 3}, on=again != "off", ready=ready,
        )] if bits & _REPEAT and again in _REPEATS else [],
    )


def order_actions(feature: ConnectedFeature) -> list[ActionSpec]:
    entity = feature.entity
    return [
        _key_action(
            feature, "key_shuffle",
            {(on,): DetailCall("media_player", "shuffle_set", entity, name="shuffle", amount=on) for on in (False, True)},
            lambda args, _before, _state, reported: reported.get("shuffle") is args["on"],
            args={"on": "bool"}, reads=frozenset({"shuffle"}),
        ),
        _key_action(
            feature, "key_repeat",
            {(at,): DetailCall("media_player", "repeat_set", entity, name="repeat", amount=mode) for at, mode in enumerate(_REPEATS)},
            lambda args, _before, _state, reported: reported.get("repeat") == _REPEATS[args["at"]],
            args={"at": "percent"}, reads=frozenset({"repeat"}),
        ),
    ]


def picked(reported: Reported, op: str, args: object) -> tuple[str, dict[str, Any]] | None:
    """The media player's service and data for one of these keys, for a card that has the same rows and no policy
    of its own. The caller has compared ``args`` with the row (``offered``). Here only their kinds are left to check."""
    if not isinstance(args, dict):
        return None
    at, on = args.get("at"), args.get("on")
    if op == "key_shuffle" and type(on) is bool:
        return "shuffle_set", {"shuffle": on}
    if op == "key_repeat" and type(at) is int and 0 <= at < len(_REPEATS):
        return "repeat_set", {"repeat": _REPEATS[at]}
    names = _names(reported, "source_list")
    if op == "key_source" and type(at) is int and type(args.get("mark")) is int and 0 <= at < len(names):
        return "select_source", {"source": names[at]}
    return None


def source_action(feature: ConnectedFeature) -> ActionSpec:
    """A TV starts an app for its source, which can take a while."""
    return _pick(feature, "key_source", "select_source", "source", slow="source_list")
