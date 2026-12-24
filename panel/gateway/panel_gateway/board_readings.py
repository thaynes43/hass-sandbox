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

A saved message can hold a placeholder that is no reading of these displays, or one that is written
otherwise. It stays as it is and has a name of its own for the editor. A value that no display shows is
not told.
"""

from __future__ import annotations

import math
import re
import unicodedata
import zlib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from panel_gateway.board_frame import CODE_TO_CHAR, COLUMNS, ROWS
from panel_gateway.connected import ConnectedFeature
from panel_gateway.policy import Policy
from panel_gateway.room_glance import _BINARY, _CONTACTS, _rounded

MISSING = "N/A"
OTHER = "Other reading"
AS_SAVED = " as saved"
UNREAD = "???"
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
    "cover": (("position", "current_position", "0%"), ("tilt", "current_tilt_position", "0%")),
    "fan": (("speed", "percentage", "0%"), ("mode", "preset_mode", _WORDS), ("direction", "direction", _WORDS)),
    "light": (("effect", "effect", _WORDS),),
    "media_player": (("title", "media_title", ""), ("artist", "media_artist", ""), ("source", "source", _WORDS)),
    "weather": (
        ("temperature", "temperature", "1<temperature_unit>"), ("humidity", "humidity", "0%"),
        ("wind", "wind_speed", "0 <wind_speed_unit>"), ("pressure", "pressure", "2 <pressure_unit>"),
    ),
}
# Not every light, fan, shade or player has these. One that has says so, here with its list of names.
# Most lights never say which effect they show, so an effect is there only while one is reported.
_OWN = {
    "current_tilt_position": "current_tilt_position", "direction": "direction", "effect": "effect", "percentage": "percentage",
    "preset_mode": "preset_modes", "source": "source_list",
}
_NUMBER_FORM = re.compile(r"([0-9])(.*)")
_UNIT = re.compile(r"<(\w+)>")
# Letters of a unit that the Board has no tile for.
_TILES = str.maketrans({"\u00b5": "u", "\u03bc": "u", "\u00b2": "2", "\u00b3": "3", "{": None, "}": None, "|": None})
_BRACKETS = str.maketrans("[]", "()")
_MARK = re.compile(r"\[([^\[\]\n]+)\]")
_OPEN, _CLOSE = re.compile(r"\[[^\[\]\n]*\Z"), re.compile(r"[^\[\]\n]*\]")
# What a keyboard types for signs the Board does have, as in board-text.ts.
_SAME = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2026": "...", "\t": " ", "\u00a0": " "}
TILES = "".join(CODE_TO_CHAR.values())
_NO_TILE = "\ue000"  # in a value for a display: a sign that the controller leaves empty, without ending the word there
_BORDER = re.compile(r"([a-h])\1{21}(?:\1.{20}\1){4}\1{22}")
_COLORS = re.compile("[a-h]")
_HERE = "\ue001"  # where a name stood in a typed text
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
        words = dict(pair.split("=", 1) for pair in form.split(";") if "=" in pair)
        return words.get(state, state.replace("_", " "))[:_MAX_VALUE]
    number = _NUMBER_FORM.fullmatch(form)
    try:
        value = float(state)
    except ValueError:
        value = math.nan
    if number is None or not math.isfinite(value * 1e9):  # so that no number of places leaves the range either
        return state.replace("_", " ")[:_MAX_VALUE]
    places = int(number[1])
    text = f"{_rounded(value * 10**places) / 10**places:.{places}f}"
    return ((text.rstrip("0").rstrip(".") if places else text) + number[2])[:_MAX_VALUE]


def source_of(place: str) -> Source:
    match = _PLACEHOLDER.fullmatch(place)
    if match is None:
        raise ValueError("rejected")
    return match[1], match[2]


def placeholders(template: str) -> list[str]:
    return [match[0] for match in _PLACEHOLDER.finditer(template)]


def has_values(template: object) -> bool:
    return isinstance(template, str) and bool(placeholders(template))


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


def says_how(reading: Reading, states: Mapping[str, State]) -> bool:
    """Whether the entity tells now how its value is written, where that is not the same for all of its kind.

    A weather report that is away has lost its units. A sensor that is away still has its own, but one that Home
    Assistant does not have, as while it starts, says nothing.
    """
    state, attributes = states.get(reading.entity, (None, {}))
    if units := _UNIT.findall(reading.how):
        return state not in (None, "unavailable", "unknown") or all(attributes.get(unit) for unit in units)
    return state is not None or reading.how not in ("sensor", "binary_sensor")


def offered(reading: Reading, states: Mapping[str, State]) -> bool:
    """Whether the list has it: not what this device does not report. A message can hold it all the same, for a device that is away."""
    sign = _OWN.get(reading.attribute or "")
    return sign is None or states.get(reading.entity, ("", {}))[1].get(sign) not in (None, "", [])


def named_in(text: str) -> list[str]:
    """What a text has in brackets, each once."""
    return list(dict.fromkeys(_MARK.findall(text)))


def put(before: str, after: str, name: str) -> tuple[str, str]:
    """The text on both sides of the cursor with a name put there: between words, and never inside another name."""
    start, end = _OPEN.search(before), _CLOSE.match(after)
    if start and end:
        before, after = before + end[0], after[end.end():]
    if before and not before[-1].isspace() and before[-1] not in "(\"'":
        before += " "
    return f"{before}[{name}]", (" " if after[:1].isalnum() or after[:1] == "[" else "") + after


def template(text: str, places: Mapping[str, str]) -> str:
    """``text`` with a placeholder for each name. All else is what the Board can show, so never a brace: as the display draws it.

    One space between words: the controller lays out no more (``text_to_grid``), but it counts them (``shortened``).
    """
    parts = _MARK.split(text.replace("\r\n", "\n").replace("\r", "\n").rstrip())
    names = iter([part for part in parts[1::2] if part in places])
    typed = "".join(_HERE if at % 2 and part in places else _typed(f"[{part}]" if at % 2 else part) for at, part in enumerate(parts))
    lines = "\n".join(" ".join(line.split()) for line in typed.split("\n"))
    return re.sub(_HERE, lambda _: places[next(names)], lines)


def shortened(text: str, values: Mapping[str, str]) -> Mapping[str, str]:
    """The values as the controller fills them in (``resolve_template``): cut when they and the text are longer than the Board."""
    room = COLUMNS * ROWS - len(_MARK.sub(lambda mark: "" if mark[1] in values else mark[0], text))
    taken = sum(map(len, values.values()))
    if taken <= room:
        return values
    return {name: value[:max(1, int(room * (len(value) / taken)))] if room > 0 else "" for name, value in values.items()}


def _typed(text: str) -> str:
    """As ``layoutText`` in the client's board-text.ts: accents go, a sign without a tile is a space."""
    letters = (raw for raw in unicodedata.normalize("NFD", text) if raw != "\u200d" and not unicodedata.category(raw).startswith("M"))
    return "".join(char if char in TILES or char == "\n" else " " for raw in letters for char in _SAME.get(raw, raw).upper())


def saved_places(templates: Iterable[str | None], house: Iterable[Reading]) -> dict[str, str]:
    """A name for every placeholder in the library, for one that is not written as this gateway writes it.

    A message that is changed keeps it so, also when no display shows that reading. The name goes by the
    placeholder alone, so it means the same thing for as long as a message has it.
    """
    house = tuple(house)
    known = {reading.source: reading.name for reading in reversed(house)}
    names = {reading.name: "" for reading in house}
    for place in sorted({place for saved in templates for place in placeholders(saved or "")}):
        reading, number = known.get(source_of(place)), zlib.crc32(place.encode()) % 900 + 100
        base = f"{reading}{AS_SAVED}" if reading else OTHER
        name = base if reading else f"{base} {number}"
        while names.setdefault(name, place) != place:
            number += 1
            name = f"{base} {number}"
    return {name: place for name, place in names.items() if place}


def as_text(saved: str, names: Mapping[str, str]) -> str:
    """A saved template with the names of its placeholders."""
    text, end = "", 0
    for match in _PLACEHOLDER.finditer(saved):
        text += f"{saved[end:match.start()].translate(_BRACKETS)}[{names[match[0]]}]"
        end = match.end()
    return text + saved[end:].translate(_BRACKETS)


def tiles(value: str | None) -> str:
    """A value as the controller puts it on the Board, for a display to lay out: its tiles, and spaces and line ends where a word ends."""
    return "".join(
        char if char == "\n" else " " if char.isspace() else upper if len(upper := char.upper()) == 1 and upper in TILES else _NO_TILE
        for char in (UNREAD if value is None else value)
    )


def frame_text(frame: str | None) -> dict[str, str] | None:
    """A saved frame as text to type over, with its border. None when it has other colors, which need the drawing editor."""
    if frame is None:
        return None
    border = match[1] if (match := _BORDER.fullmatch(frame)) else ""
    edge = len(border)
    rows = [frame[at + edge:at + COLUMNS - edge].strip() for at in range(COLUMNS * edge, COLUMNS * (ROWS - edge), COLUMNS)]
    text = "\n".join(rows).strip("\n")
    return None if _COLORS.search(text) else {"text": text, "border": border}


def drawn(text: str, border: str) -> str:
    """The cells of a text with its values filled in (``tiles``), as the Board's controller lays them out (``text_to_grid``)."""
    edge = 1 if border else 0
    height, width = ROWS - 2 * edge, COLUMNS - 2 * edge
    rows: list[str] = []
    for line in text.split("\n"):
        row = ""
        for word in line.split():
            if row and len(row) + 1 + len(word) > width:
                rows.append(row)
                row = ""
            row = f"{row} {word}" if row else word
        rows.append(row)
    rows = [tiles(row[:width]).replace(_NO_TILE, " ") for row in rows[:height]]
    top = (height - len(rows)) // 2
    rows = [""] * top + rows + [""] * (height - top - len(rows))
    cells = "".join(border + (" " * ((width - len(row)) // 2) + row).ljust(width) + border for row in rows)
    return border * COLUMNS * edge + cells + border * COLUMNS * edge
