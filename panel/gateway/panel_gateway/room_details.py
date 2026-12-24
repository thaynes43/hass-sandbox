"""Extra device detail commands for controls a room already grants (``PANEL_ROOM_DETAILS``).

Off by default: without the switch nothing here runs and the policy is unchanged. With it,
each command needs the matching grant on the same exact room item. The grants file, its
schema and the admitted displays do not change:

- a light's ``level`` grant adds ``warmth`` (color temperature) and ``color``
- a known shade's open and close grants together add ``position`` and ``tilt``, and the keys in
  ``room_tilt``
- a speaker's or TV's ``volume`` grant adds the keys in ``room_players``

Keys come finished to the display, words and drawings included: see ``room_keys``.

Locks, garage doors, thermostats, scenes, switches, scripts and Home gain nothing. A cover
that reports itself as a garage, door or gate is refused when the command is sent.

The device must report support. ``details`` on a room item says what it reports, and the same
reading admits a command, so a display can only show and send what the device has. All values
are fixed at startup: whole percents, 50 K steps inside the reported range, and one color
format (hue in 5 degree steps, saturation in steps of 10, where 0 is white).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from panel_gateway.connected import (
    _ENTITY_ID,
    MAX_ENTITY_LEN,
    PROFILE_ID,
    ConnectedFeature,
)
from panel_gateway.device_controls import KNOWN_SHADES
from panel_gateway.policy import (
    ActionSpec,
    ArgKind,
    Policy,
    PolicyError,
    Profile,
    ServiceCall,
)
from panel_gateway.room_keys import offered

Details = dict[str, Any]
Reported = Mapping[str, object]

_COLOR_MODES = frozenset({"hs", "xy", "rgb", "rgbw", "rgbww"})
_ENTRY_CLASSES = frozenset({"garage", "door", "gate"})
_MOVING = frozenset({"opening", "closing"})
_KELVIN = range(2000, 7001, 50)
_HUES = range(72)
_SATURATIONS = range(0, 101, 10)
_PALE = 15  # below this a light is white, and its hue says nothing
# HA feature bits: cover set_position and set_tilt_position.
_POSITION, _TILT = 4, 128
_READS = MappingProxyType({
    "light": frozenset({
        "supported_color_modes", "color_mode", "min_color_temp_kelvin", "max_color_temp_kelvin", "color_temp_kelvin", "hs_color",
        "supported_features", "effect", "effect_list",
    }),
    "fan": frozenset({"supported_features", "preset_mode", "preset_modes", "direction"}),
    "cover": frozenset({"supported_features", "current_position", "current_tilt_position", "device_class"}),
    "media_player": frozenset({
        "supported_features", "is_volume_muted", "media_title", "media_content_id", "media_position",
        "source", "source_list", "shuffle", "repeat", "device_class",
    }),
})
_DATA: Mapping[tuple[str, str, str | None], Callable[[Any], bool]] = MappingProxyType({
    ("light", "turn_on", "color_temp_kelvin"): lambda v: type(v) is int and v in _KELVIN,
    ("light", "turn_on", "hs_color"): lambda v: (
        type(v) is tuple and len(v) == 2 and all(type(n) is int for n in v) and 0 <= v[0] < 360 and v[1] in _SATURATIONS
    ),
    ("cover", "set_cover_position", "position"): lambda v: type(v) is int and 0 <= v <= 100,
    ("cover", "set_cover_tilt_position", "tilt_position"): lambda v: type(v) is int and 0 <= v <= 100,
    ("cover", "open_cover_tilt", None): lambda v: v is None,
    ("cover", "close_cover_tilt", None): lambda v: v is None,
    ("media_player", "volume_mute", "is_volume_muted"): lambda v: type(v) is bool,
    ("media_player", "shuffle_set", "shuffle"): lambda v: type(v) is bool,
    ("media_player", "repeat_set", "repeat"): lambda v: v in ("off", "all", "one"),
    ("fan", "set_direction", "direction"): lambda v: v in ("forward", "reverse"),
    ("media_player", "media_next_track", None): lambda v: v is None,
    ("media_player", "media_previous_track", None): lambda v: v is None,
    ("media_player", "media_play_pause", None): lambda v: v is None,
    ("media_player", "turn_off", None): lambda v: v is None,
    ("media_player", "volume_up", None): lambda v: v is None,
    ("media_player", "volume_down", None): lambda v: v is None,
})


@dataclass(frozen=True)
class DetailCall(ServiceCall):
    """One exact call with at most one bounded value."""

    name: str | None = None
    amount: int | bool | str | tuple[int, int] | None = None

    @property
    def well_formed(self) -> bool:
        rule = _DATA.get((self.domain, self.service, self.name))
        return (
            rule is not None and self.volume_level is None and rule(self.amount)
            and type(self.entity_id) is str and len(self.entity_id) <= MAX_ENTITY_LEN
            and _ENTITY_ID.fullmatch(self.entity_id) is not None
            and self.entity_id.split(".", 1)[0] == self.domain
            and not self.entity_id.startswith("cover.ratgdo")
        )

    def service_data(self) -> dict[str, Any] | None:
        if self.name is None:
            return None
        return {self.name: list(self.amount) if isinstance(self.amount, tuple) else self.amount}


def _whole(value: object, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(value) if low <= value <= high else None


def _hs(value: object) -> tuple[int, int] | None:
    """The cached ``"hue,saturation"`` text that ``upstream_value`` keeps of HA's pair."""
    pair = value.split(",") if type(value) is str else []
    return (int(pair[0]), int(pair[1])) if len(pair) == 2 else None


def light_details(reported: Reported) -> Details:
    modes = frozenset(str(reported.get("supported_color_modes", "")).split(","))
    found: Details = {}
    low, high = _whole(reported.get("min_color_temp_kelvin"), 1000, 20000), _whole(reported.get("max_color_temp_kelvin"), 1000, 20000)
    # A display offers the steps in between, so a range with fewer than two of them has nothing to choose.
    if "color_temp" in modes and low is not None and high is not None and sum(low <= step <= high for step in _KELVIN) > 1:
        found["warmth"] = {"min": max(low, _KELVIN[0]), "max": min(high, _KELVIN[-1])}
        kelvin = _whole(reported.get("color_temp_kelvin"), low, high)
        if kelvin is not None and reported.get("color_mode") == "color_temp":
            found["warmth"]["value"] = kelvin
    if modes & _COLOR_MODES:
        shade = _hs(reported.get("hs_color")) if reported.get("color_mode") in _COLOR_MODES else None
        found["color"] = {} if shade is None else {"hue": shade[0], "saturation": shade[1]}
    if modes == {"onoff"}:
        found["plain"] = True  # on or off and nothing between, so no display offers a brightness
    return found


def _features(reported: Reported) -> int:
    value = reported.get("supported_features")
    return value if type(value) is int and value > 0 else 0


def shade_details(reported: Reported) -> Details:
    if reported.get("device_class") in _ENTRY_CLASSES:
        return {}
    bits = _features(reported)
    found: Details = {}
    position, tilt = _whole(reported.get("current_position"), 0, 100), _whole(reported.get("current_tilt_position"), 0, 100)
    if bits & _POSITION and position is not None:
        found["position"] = position
    if bits & _TILT and tilt is not None:
        found["tilt"] = tilt
    return found


def _state(value: Any) -> object:
    return value.get("state") if isinstance(value, dict) else None


def _reads(value: Any, name: str) -> Any:
    found = value.get("details") if isinstance(value, dict) else None
    return found.get(name) if isinstance(found, dict) else None


def _action(
    feature: ConnectedFeature, name: str, args: dict[str, ArgKind], calls: Mapping[tuple[int, ...], DetailCall],
    states: frozenset[str], reads: frozenset[str],
    admit: Callable[[Mapping[str, Any], Any], bool],
    confirm: Callable[[Mapping[str, Any], Any, str | None, Reported], bool],
    timeout: float | None = None,
    arrived: Callable[[Mapping[str, Any], str | None, Reported], bool] | None = None,
) -> ActionSpec:
    def resolve(given: Mapping[str, Any]) -> ServiceCall:
        call = calls.get(tuple(given[key] for key in args))
        if call is None:
            raise PolicyError("args_type")
        return call

    return ActionSpec(
        action_id=f"{feature.key}.{name}", feature=feature.key, args=MappingProxyType(args), resolve=resolve,
        confirm=lambda _args, _value: False,  # only this command's own observation, below, confirms it
        confirm_observation=confirm,
        allowed_calls=frozenset(calls.values()), eligible=lambda _args, state: state in states,
        admit=lambda given, value: _state(value) in states and admit(given, value),
        require_context=True, reserve_target=True, confirm_attributes=reads, confirm_timeout=timeout,
        arrived=arrived,
    )


def _key_action(
    feature: ConnectedFeature, name: str, calls: Mapping[tuple[int, ...], DetailCall],
    confirm: Callable[[Mapping[str, Any], Any, str | None, Reported], bool], *,
    args: dict[str, ArgKind] | None = None, reads: frozenset[str] = frozenset(), timeout: float | None = None,
    arrived: Callable[[Mapping[str, Any], str | None, Reported], bool] | None = None,
) -> ActionSpec:
    """A command of ``room_keys``: what the item offers at this moment is its only rule."""
    command = _action(
        feature, name, args or {}, calls, frozenset(), reads, lambda _args, _value: True, confirm, timeout, arrived,
    )
    return replace(command, eligible=lambda _args, _state: True, admit=lambda given, value: offered(value, name, given))


def _mired(kelvin: float) -> float:
    return 1_000_000 / kelvin


def _light_actions(feature: ConnectedFeature) -> list[ActionSpec]:
    def fits(args: Mapping[str, Any], value: Any) -> bool:
        reads, kelvin = _reads(value, "warmth"), _KELVIN[args["step"]]
        # A lamp keeps whole mireds, so a smaller change would never be reported.
        return isinstance(reads, dict) and reads["min"] <= kelvin <= reads["max"] and (
            "value" not in reads or _state(value) == "off" or abs(_mired(kelvin) - _mired(reads["value"])) > 1.01
        )

    def warmed(args: Mapping[str, Any], _before: Any, state: str | None, reported: Reported) -> bool:
        kelvin = _whole(reported.get("color_temp_kelvin"), 1000, 20000)
        return state in (None, "on") and kelvin is not None and abs(_mired(kelvin) - _mired(_KELVIN[args["step"]])) <= 2

    def new_color(args: Mapping[str, Any], value: Any) -> bool:
        reads = _reads(value, "color")
        return isinstance(reads, dict) and (
            "hue" not in reads or _state(value) == "off"
            or abs(args["saturation"] - reads["saturation"]) > 2
            or (args["saturation"] > 0 and _apart(args["hue"] * 5, reads["hue"]) > 2)
        )

    def colored(args: Mapping[str, Any], _before: Any, state: str | None, reported: Reported) -> bool:
        # A lamp reports the nearest color it can show, and a vivid one can be some way off.
        shade = _hs(reported.get("hs_color"))
        return state in (None, "on") and shade is not None and (
            abs(args["saturation"] - shade[1]) <= 30
            and (min(args["saturation"], shade[1]) < _PALE or _apart(args["hue"] * 5, shade[0]) <= 20)
        )

    entity, lit = feature.entity, frozenset({"on", "off"})
    return [
        _action(
            feature, "warmth", {"step": "percent"},
            {(step,): DetailCall("light", "turn_on", entity, name="color_temp_kelvin", amount=k) for step, k in enumerate(_KELVIN)},
            lit, frozenset({"color_temp_kelvin"}), fits, warmed,
        ),
        _action(
            feature, "color", {"hue": "percent", "saturation": "percent"},
            {
                (hue, saturation): DetailCall("light", "turn_on", entity, name="hs_color", amount=(hue * 5, saturation))
                for hue in _HUES for saturation in _SATURATIONS
            },
            lit, frozenset({"hs_color"}), new_color, colored,
        ),
    ]


def _apart(first: int, second: int) -> int:
    turn = abs(first - second) % 360
    return min(turn, 360 - turn)


def _tilts(value: Any) -> bool:
    """Most shades tilt only with the cloth down, and a tilt sent to an open one runs it all the way down.
    A tilt above 0 shows that a shade tilts where it stands, but not on its way: a shade that is opened
    keeps reporting the tilt it had while closed. The client greys its slider by the same rule."""
    tilt = _reads(value, "tilt")
    return _reads(value, "position") == 0 or (type(tilt) is int and tilt > 0 and _state(value) not in _MOVING)


def _shade_actions(feature: ConnectedFeature) -> list[ActionSpec]:
    def make(name: str, service: str, data: str, attribute: str) -> ActionSpec:
        def admit(args: Mapping[str, Any], value: Any) -> bool:
            now = _reads(value, name)
            if name == "tilt" and not _tilts(value):
                return False
            # A shade on its way is only passing the place it reports, so any place is a change.
            passing = name == "position" and _state(value) in _MOVING
            return type(now) is int and (passing or abs(now - args["percent"]) > 1)

        def there(args: Mapping[str, Any], _state: str | None, known: Reported) -> bool:
            # The place it has after the report, so one that names only "open" counts with the place it had.
            now = _whole(known.get(attribute), 0, 100)
            return now is not None and abs(now - args["percent"]) <= 2

        def confirm(args: Mapping[str, Any], before: Any, state: str | None, reported: Reported) -> bool:
            # Movement frees Stop and the next choice; the shade then reports its own way there.
            now = _whole(reported.get(attribute), 0, 100)
            if attribute not in reported and state in ("open", "closed"):
                # HA sends only what changed. A shade told again to go where it says it goes
                # already comes to "open" with no position: it still has the one it had.
                now = _reads(before, name)
            return state in _MOVING or (now is not None and abs(now - args["percent"]) <= 2)

        return _action(
            feature, name, {"percent": "percent"},
            {(p,): DetailCall("cover", service, feature.entity, name=data, amount=p) for p in range(101)},
            frozenset({"open", "closed", "opening", "closing"}), frozenset({attribute}), admit, confirm, 25.0, there,
        )

    return [
        make("position", "set_cover_position", "position", "current_position"),
        make("tilt", "set_cover_tilt_position", "tilt_position", "current_tilt_position"),
    ]


def add_room_details(policy: Policy) -> Policy:
    """``policy`` with the extra commands of each room item that already has the matching grant."""
    from panel_gateway.room_picks import (
        effect_details,
        effect_keys,
        fan_details,
        fan_keys,
    )
    from panel_gateway.room_players import player_details, with_player
    from panel_gateway.room_tilt import tilt_details, tilt_keys

    features = dict(policy.features)
    added: set[str] = set()
    for view_id, view in policy.views.items():
        if view_id == "home":
            continue
        for key in view.features:
            feature = features[key]
            if not isinstance(feature, ConnectedFeature):
                continue
            granted = {action.action_id.removeprefix(key + ".") for action in feature.actions}
            kind = (feature.kind, feature.group)
            if kind == ("light", "lights") and "level" in granted:
                actions, details = [*_light_actions(feature), *effect_keys(feature)], effect_details
            elif kind == ("fan", "fans") and "level" in granted:
                actions, details = fan_keys(feature), fan_details
            elif kind == ("cover", "covers") and {"shade_open", "shade_close"} <= granted and (view_id, feature.entity) in KNOWN_SHADES:
                actions, details = [*_shade_actions(feature), *tilt_keys(feature)], tilt_details
            elif kind == ("media_player", "media") and "volume" in granted:
                feature, extra = with_player(feature, granted)
                actions, details = extra, player_details
            else:
                continue
            reads = _READS[feature.kind]
            features[key] = replace(
                feature, actions=(*feature.actions, *actions), attributes=feature.attributes | reads,
                details=details, unbound=reads - feature.attributes,
            )
            added.update(action.action_id for action in actions)
    everyday = policy.profiles[PROFILE_ID]
    profile = Profile(PROFILE_ID, everyday.views, everyday.actions | added)
    return Policy(features, policy.views, {**policy.profiles, PROFILE_ID: profile})
