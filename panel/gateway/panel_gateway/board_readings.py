"""Live values on the Board: the readings a message can hold (D-04).

A message names a reading in brackets, ``[Shed temperature]``. The list comes from the policy's own
bindings, so a display offers what its cards show and there is no second list to maintain. A display
sends names only. Here each name becomes the placeholder that the Board's controller fills in at the
time it shows the message, and again every few minutes (``appdaemon/apps/vestaboard_apps/_shared/
template_resolver.py``):

* ``{lock.front}``: the state as it is, for one that is a word already.
* ``{sensor.shed|0°F}``: at most that many decimals, then the unit. A state that is no number is
  shown with spaces for its underscores.
* ``{binary_sensor.door|on=Open;off=Closed}``: the words of the panel's own tiles (``room_glance``).

``filled`` does the same here for the preview. A missing value is ``N/A`` in both.

A saved message can hold a placeholder that is no reading of these displays. It stays as it is, has a
name of its own for the editor, and its value is not told.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from panel_gateway.connected import ConnectedFeature
from panel_gateway.policy import Policy
from panel_gateway.room_glance import _BINARY, _CONTACTS, _rounded

MISSING = "N/A"
OTHER = "Other reading"
MAX_READINGS = 20
MAX_TEXT = 2000
_MAX_VALUE = 132

# These cards show lists and pictures. Their state says at most that there are some.
_LISTS = frozenset({"board", "calendar", "cameras", "lunch", "movies", "photos", "schedule"})
_KINDS = frozenset({
    "binary_sensor", "climate", "cover", "fan", "input_boolean", "input_text", "light", "lock", "media_player", "sensor",
    "switch", "timer", "weather",
})
# Cards of one reading: what stands on the card, not what the publisher is called.
_TITLES = {
    ("countdown", "sensor"): "Countdown", ("health", "sensor"): "Health", ("notifications", "sensor"): "Notifications",
    ("locks", "input_text"): "Entry locks", ("weather", "weather"): "Weather",
}
# A room is called as on the display (``ROOMS`` in the client's router.ts). The others are their address in words.
_ROOMS = {
    "bed-bath-beyond": "Bed, Bath, & Beyond", "driveway-garage": "Driveway & Garage", "kitchen-dining": "Kitchen & Dining",
    "study-foyer": "Study & Foyer",
}
_SKIES = (
    "clear-night=Clear night;partlycloudy=Partly cloudy;lightning-rainy=Lightning and rain;"
    "snowy-rainy=Snow and rain;windy-variant=Windy and cloudy"
)
_WORDS = "1"  # a number with at most one decimal, and any other state in plain words
# What else the card or the sheet of a kind says: the attribute, and how. A name in angle brackets is the attribute with the unit.
_MORE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "climate": (
        ("temperature", "current_temperature", "1°"), ("target", "temperature", "1°"),
        ("heats to", "target_temp_low", "1°"), ("cools to", "target_temp_high", "1°"),
        ("humidity", "current_humidity", "0%"), ("action", "hvac_action", _WORDS),
    ),
    "cover": (("position", "current_position", "0%"),),
    "media_player": (("title", "media_title", ""), ("artist", "media_artist", "")),
    "weather": (
        ("temperature", "temperature", "1<temperature_unit>"), ("humidity", "humidity", "0%"),
        ("wind", "wind_speed", "0 <wind_speed_unit>"), ("pressure", "pressure", "2 <pressure_unit>"),
    ),
}
_NUMBER_FORM = re.compile(r"([0-9])(.*)")
_UNIT = re.compile(r"<(\w+)>")
# Letters of a unit that the Board has no tile for.
_TILES = str.maketrans({"\u00b5": "u", "\u03bc": "u", "\u00b2": "2", "\u00b3": "3", "{": None, "}": None, "|": None})
_BRACKETS = str.maketrans("[]", "()")
_MARK = re.compile(r"\[([^\[\]\n]+)\]")
_PLACEHOLDER = re.compile(r"\{([a-z_]+\.[a-z0-9_]+)(?:\.([a-z0-9_]+))?(?:\|([^{}|]+))?\}")  # as in template_resolver.py

Source = tuple[str, str | None]  # the entity, and the attribute when it is not the state
State = tuple[str, Mapping[str, object]]


@dataclass(frozen=True)
class Reading:
    name: str
    group: str  # the card or the room, as the display calls it
    entity: str
    attribute: str | None
    how: str

    @property
    def source(self) -> Source:
        return self.entity, self.attribute


def _under(prefix: str, name: str) -> str:
    return name if not prefix or name.casefold().startswith(prefix.casefold()) else f"{prefix} {name}"


def _named(rows: Iterable[tuple[tuple[str, str, str], str, Source, str]]) -> tuple[Reading, ...]:
    """Every row with a name that no other reading has: with its part of the room in front, then the room, then a number."""
    left = list(rows)
    order = [(group, source) for _, group, source, _ in left]
    found: dict[tuple[str, Source], Reading] = {}
    taken: dict[str, Source] = {}
    levels: tuple[Callable[[str, str, str], str], ...] = (
        lambda room, part, name: name, lambda room, part, name: _under(part, name), lambda room, part, name: _under(room, _under(part, name)),
    )
    for level in levels:
        names = [level(*parts).translate(_BRACKETS) for parts, *_ in left]
        # One device can stand in two groups. That is one reading, and no reason for a longer name.
        many = Counter(name for name, _ in {(name.casefold(), source) for name, (_, _, source, _) in zip(names, left, strict=True)})
        again = []
        for name, row in zip(names, left, strict=True):
            _, group, source, how = row
            if many[name.casefold()] > 1 or taken.get(name.casefold(), source) != source:
                again.append(row)
            else:
                taken[name.casefold()] = source
                found[group, source] = Reading(name, group, *source, how)
        left = again
    for parts, group, source, how in left:
        base, number = levels[-1](*parts).translate(_BRACKETS), 1
        while taken.setdefault((name := base if number == 1 else f"{base} {number}").casefold(), source) != source:
            number += 1
        found[group, source] = Reading(name, group, *source, how)
    return tuple(found[key] for key in dict.fromkeys(order))


def readings(policy: Policy) -> tuple[Reading, ...]:
    """What the cards and rooms of ``policy`` show, in their order."""
    rows: list[tuple[tuple[str, str, str], str, Source, str]] = []
    for view_id, view in policy.views.items():
        slug = view_id.partition("/")[2]
        room = slug.replace("-", " ").title()
        features = [feature for key in view.features if isinstance(feature := policy.features[key], ConnectedFeature)]
        for feature in sorted(features, key=lambda feature: feature.room_card[2] if feature.room_card else 0):
            if feature.kind not in _KINDS or feature.group in _LISTS:
                continue
            name = _TITLES.get((feature.group, feature.kind), feature.label)
            part, group = feature.room_card[1] if feature.room_card else "", _ROOMS.get(slug, room) or feature.group.title()
            rows.append(((room, part, f"{name} mode" if feature.kind == "climate" else name), group, (feature.entity, None), feature.kind))
            rows += [
                ((room, part, f"{name} {more}"), group, (feature.entity, attribute), how)
                for more, attribute, how in _MORE.get(feature.kind, ())
                if feature.kind == "weather" or attribute in feature.attributes
            ]
    return _named(rows)


def _form(reading: Reading, attributes: Mapping[str, object]) -> str | None:
    """How the value is written: ``""`` for as it is, and None for one that is no reading after all."""
    if reading.attribute is not None:
        return _UNIT.sub(lambda unit: str(attributes.get(unit[1]) or ""), reading.how).translate(_TILES).rstrip()
    device, unit = attributes.get("device_class"), attributes.get("unit_of_measurement")
    if reading.how == "sensor":
        if device == "timestamp":
            return None
        if not isinstance(unit, str) or not unit:
            return _WORDS
        # The tiles show these two without a decimal.
        return ("0" if unit in ("°F", "%") else _WORDS) + ("" if unit[0] in "°%" else " ") + unit.translate(_TILES)
    if reading.how == "binary_sensor":
        name = device if isinstance(device, str) else ""
        on, off = _CONTACTS.get(name) or _BINARY.get(name, ("On", "Off"))
        return f"on={on};off={off}"
    return {"weather": _SKIES, "climate": _WORDS}.get(reading.how, "")


def filled(raw: object, form: str) -> str:
    """``raw`` as the Board's controller writes it."""
    state = "" if raw is None else str(raw)
    if raw is None or state in ("unavailable", "unknown"):
        return MISSING
    if not form:
        return state[:_MAX_VALUE]
    if "=" in form:
        words = dict(pair.split("=", 1) for pair in form.split(";"))
        return words.get(state, state.replace("_", " "))[:_MAX_VALUE]
    number = _NUMBER_FORM.fullmatch(form)
    try:
        value = float(state)
    except ValueError:
        value = math.nan
    if number is None or not math.isfinite(value):
        return state.replace("_", " ")[:_MAX_VALUE]
    places = int(number[1])
    text = f"{_rounded(value * 10**places) / 10**places:.{places}f}"
    return (text.rstrip("0").rstrip(".") if places else text) + number[2]


def source_of(place: str) -> Source:
    match = _PLACEHOLDER.fullmatch(place)
    if match is None:
        raise ValueError("rejected")
    return match[1], match[2]


def has_values(template: object) -> bool:
    return isinstance(template, str) and _PLACEHOLDER.search(template) is not None


def value_of(place: str, states: Mapping[str, State]) -> str:
    """What a placeholder of a saved message shows now."""
    match = _PLACEHOLDER.fullmatch(place)
    if match is None:
        raise ValueError("rejected")
    state, attributes = states.get(match[1], (None, {}))
    return filled(state if match[2] is None else attributes.get(match[2]), match[3] or "")


def told(reading: Reading, states: Mapping[str, State]) -> tuple[str, str] | None:
    """The placeholder of a reading and its value now, or None for one that cannot be put into words."""
    state, attributes = states.get(reading.entity, (None, {}))
    form = _form(reading, attributes)
    if form is None:
        return None
    raw = state if reading.attribute is None else attributes.get(reading.attribute)
    place = ".".join(filter(None, reading.source))
    return "{" + place + (f"|{form}" if form else "") + "}", filled(raw, form)


def named_in(text: str) -> list[str]:
    """The readings a message names, each once."""
    return list(dict.fromkeys(_MARK.findall(text)))


def template(text: str, places: Mapping[str, str], tiles: str) -> str:
    """``text`` with a placeholder for each name. Around them it can hold tiles and line ends only, so never a brace."""
    parts = _MARK.split(text)
    if len(parts) < 3 or not all(char in tiles or char == "\n" for part in parts[::2] for char in part) or not places.keys() >= {*parts[1::2]}:
        raise ValueError("rejected")
    return "".join(places[part] if at % 2 else part for at, part in enumerate(parts))


def as_text(saved: str, known: Mapping[Source, str]) -> tuple[str, dict[str, str]]:
    """A saved template with names in place of its placeholders, and the placeholder each name stands for."""
    places: dict[str, str] = {}
    others = set(known.values())

    def name(match: re.Match[str]) -> str:
        base = known.get((match[1], match[2]), OTHER)
        number, called = 1, base
        # A number makes a second name, but never the name of another reading.
        while (called != base and called in others) or places.setdefault(called, match[0]) != match[0]:
            number += 1
            called = f"{base} {number}"
        return f"[{called}]"

    text, end = "", 0
    for match in _PLACEHOLDER.finditer(saved):
        text += saved[end:match.start()].translate(_BRACKETS) + name(match)
        end = match.end()
    return text + saved[end:].translate(_BRACKETS), places
