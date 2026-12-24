"""Template resolution for Vestaboard frames.

Frames can contain placeholders that are substituted with live Home Assistant
values at display time:

- ``{sensor.apc_2700w_load}``: the state as Home Assistant reports it.
- ``{weather.home.temperature}``: one attribute instead of the state.
- ``{sensor.temp|0°}``: a number with at most that many decimals (0 to 9),
  followed by the rest of the text as its unit.
- ``{binary_sensor.door|on=Open;off=Closed}``: a word for each state. A state
  without a word is shown as reported, with spaces for its underscores.

A missing value is ``N/A`` in every form, without its unit.

This module is pure Python — no AppDaemon dependency.  The caller wraps
``self.get_state(entity_id)`` in a ``state_getter`` callable and passes it in.
In a coroutine on AppDaemon's main thread ``get_state`` returns a task, so such
a caller awaits the values of ``find_template_readings`` first.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Optional

# {domain.entity}, then optionally .attribute, then optionally |format
_PLACEHOLDER = re.compile(r"\{([a-z_]+\.[a-z0-9_]+)(?:\.([a-z0-9_]+))?(?:\|([^{}|]+))?\}")
_NUMBER_FORMAT = re.compile(r"([0-9])(.*)")

# Vestaboard dimensions: 6 rows × 22 columns
_BOARD_ROWS = 6
_BOARD_COLS = 22
_DEFAULT_MAX_TOTAL_CHARS = _BOARD_ROWS * _BOARD_COLS  # 132

# Sentinel values from HA that mean "no real value available"
_UNAVAILABLE_STATES = frozenset({"unavailable", "unknown"})

# Called with the entity ID, and with the attribute as well when one is named.
StateGetter = Callable[..., Any]


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _plain_words(state: str) -> str:
    return state.replace("_", " ")


def _rounded(number: float, places: int) -> str:
    """At most *places* decimals, a half upward, and no zeros at the end."""
    scaled = number * 10**places
    whole = math.floor(scaled)
    text = f"{(whole + (scaled - whole >= 0.5)) / 10**places:.{places}f}"
    return text.rstrip("0").rstrip(".") if places else text


def _worded(state: str, form: str) -> str:
    """*state* in the words or the number format that a placeholder carries."""
    if "=" in form:
        words = dict(pair.split("=", 1) for pair in form.split(";") if "=" in pair)
        return words[state] if state in words else _plain_words(state)
    number_format = _NUMBER_FORMAT.fullmatch(form)
    try:
        number = float(state)
    except ValueError:
        number = math.nan
    if number_format is None or not math.isfinite(number):
        return _plain_words(state)
    return _rounded(number, int(number_format[1])) + number_format[2]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def find_template_readings(template: str) -> list[tuple[str, Optional[str]]]:
    """Every ``(entity_id, attribute)`` that *template* needs, each once, in order.

    The attribute is ``None`` for a placeholder that shows the state.
    """
    return list(dict.fromkeys(
        (match[1], match[2]) for match in _PLACEHOLDER.finditer(template)
    ))


def find_template_entities(template: str) -> list[str]:
    """Extract the entity IDs of all placeholders from *template*.

    Only patterns matching ``{domain.entity}`` (lower-case letters, digits, and
    underscores), with or without an attribute and a format, are returned.
    Duplicate entity IDs are deduplicated while preserving first-seen order.

    Args:
        template: A free-form string that may contain placeholders.

    Returns:
        Ordered list of unique entity IDs found in the template.

    Examples::

        find_template_entities("Load: {sensor.ups_load}W Temp: {sensor.temp|0°}")
        # → ["sensor.ups_load", "sensor.temp"]
    """
    return list(dict.fromkeys(entity_id for entity_id, _ in find_template_readings(template)))


def resolve_template(
    template: str,
    state_getter: StateGetter,
    max_total_chars: int = _DEFAULT_MAX_TOTAL_CHARS,
) -> tuple[str, dict[str, str]]:
    """Substitute the placeholders of *template* with live HA values.

    Unavailable or None values are replaced with ``"N/A"``.

    Overflow protection: if the fully-resolved string would exceed
    *max_total_chars*, the values are truncated proportionally (each value
    gets ``floor(budget * weight)`` characters, where weight is proportional to
    its share of the total excess).  The static parts of the template are never
    truncated.

    Args:
        template: Template string with zero or more placeholders.
        state_getter: Callable that accepts an entity_id and returns its current
            state, or ``None`` if not found.  For a placeholder that names an
            attribute it is called with ``(entity_id, attribute)``.
        max_total_chars: Maximum length of the resolved string.  Defaults to 132
            (6 rows × 22 columns).

    Returns:
        A 2-tuple of:
        - The fully-resolved string (possibly truncated to *max_total_chars*).
        - A dict mapping each placeholder, without its braces, to the value it
          was resolved to (useful for logging / debugging).  For a placeholder
          that is only an entity ID, the key is that ID.

    Examples::

        resolve_template("UPS LOAD: {sensor.ups_load}W", lambda eid: "85")
        # → ("UPS LOAD: 85W", {"sensor.ups_load": "85"})
        resolve_template("DOOR {binary_sensor.door|on=Open;off=Closed}", lambda eid: "off")
        # → ("DOOR Closed", {"binary_sensor.door|on=Open;off=Closed": "Closed"})
    """
    values: dict[str, str] = {}
    for match in _PLACEHOLDER.finditer(template):
        key = match[0][1:-1]
        if key in values:
            continue
        entity_id, attribute, form = match.groups()
        raw = state_getter(entity_id) if attribute is None else state_getter(entity_id, attribute)
        if raw is None or str(raw) in _UNAVAILABLE_STATES:
            values[key] = "N/A"
        else:
            values[key] = str(raw) if form is None else _worded(str(raw), form)
    if not values:
        return template, {}

    # Build static frame length (template with all placeholders replaced by "")
    static_len = len(_PLACEHOLDER.sub("", template))

    # Total characters consumed by the values (before any truncation)
    total_value_chars = sum(len(value) for value in values.values())

    # Apply overflow truncation if necessary
    if static_len + total_value_chars > max_total_chars:
        budget = max(0, max_total_chars - static_len)
        if total_value_chars > 0 and budget > 0:
            values = {
                key: value[:max(1, int(budget * (len(value) / total_value_chars)))]
                for key, value in values.items()
            }
        else:
            # No budget at all — collapse every value to empty string
            values = {key: "" for key in values}

    return _PLACEHOLDER.sub(lambda match: values[match[0][1:-1]], template), values


def resolve_entities(
    entities: list[dict],
    state_getter: Callable[[str], Optional[str]],
) -> list[dict]:
    """Enrich an AI prompt entity bundle with current HA state values.

    Each entry in *entities* is expected to have at minimum:

    .. code-block:: python

        {"entity_id": "sensor.ups_load", "description": "UPS load percentage"}

    The function adds a ``"current_value"`` key to each dict.  Unavailable or
    None states resolve to ``"N/A"``.  The original dicts are not mutated —
    new dicts are returned.

    Args:
        entities: List of ``{"entity_id": str, "description": str, ...}`` dicts.
        state_getter: Callable that accepts an entity_id and returns its current
            state string, or ``None`` if not found.

    Returns:
        New list of dicts with ``"current_value"`` added to each entry.

    Examples::

        enriched = resolve_entities(
            [{"entity_id": "sensor.temp", "description": "Indoor temperature"}],
            lambda eid: "72",
        )
        # [{"entity_id": "sensor.temp", "description": "Indoor temperature",
        #   "current_value": "72"}]
    """
    result: list[dict] = []
    for entry in entities:
        entity_id = entry.get("entity_id", "")
        raw = state_getter(entity_id) if entity_id else None
        if raw is None or raw in _UNAVAILABLE_STATES:
            current_value = "N/A"
        else:
            current_value = str(raw)
            # Apply value_map if present (e.g. {"off": "Dry", "on": "Leak"})
            value_map = entry.get("value_map")
            if isinstance(value_map, dict) and current_value in value_map:
                current_value = str(value_map[current_value])
        result.append({**entry, "current_value": current_value})
    return result


def has_template(text: Optional[str]) -> bool:
    """Return True if *text* contains at least one placeholder.

    Args:
        text: Any string, or ``None``.

    Returns:
        ``True`` if the text contains one or more placeholders, in any form.

    Examples::

        has_template("Hello world")          # False
        has_template("{sensor.temp} C")      # True
        has_template(None)                   # False
        has_template("{not_an_entity}")       # False (no dot)
    """
    if not text:
        return False
    return bool(_PLACEHOLDER.search(text))
