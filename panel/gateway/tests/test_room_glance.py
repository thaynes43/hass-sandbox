"""The finished words of a room header. Every label, state and attribute here is made up."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.room_glance import GLANCE_KEY, _reading, add_room_glance

_WORDS = Path(__file__).resolve().parents[2] / "client/tests/room-words.json"


def _row(kind: str, state: str | None, device: str | None = None, unit: str | None = None, phrase: str = "Hall: {}", **more: Any) -> dict[str, Any]:
    attributes = {"device_class": device, "unit_of_measurement": unit}
    return {
        "label": "Other room", "group": "sensors", "kind": kind, "state": state,
        "attributes": {key: value for key, value in attributes.items() if value is not None},
        "glanceLabel": "Plain name", "glanceOrder": 1, "glanceText": phrase, **more,
    }


def _said(row: dict[str, Any]) -> tuple[str, str]:
    model = {"row": dict(row)}
    add_room_glance(model)
    said = model["row"][GLANCE_KEY]
    assert set(said) == {"group", "text", "tone"}
    # A page opened before the last release reads the phrase, so it is still sent as it was.
    assert model["row"] == row | {GLANCE_KEY: said} and "glanceText" in row
    return said["text"], said["tone"]


@pytest.mark.parametrize(("kind", "state", "device", "unit", "value", "tone"), json.loads(_WORDS.read_text(encoding="utf-8")))
def test_a_header_says_of_a_state_what_the_rooms_tile_says(
    kind: str, state: str | None, device: str | None, unit: str | None, value: str, tone: str,
) -> None:
    # room-glance.test.ts reads the same file against the client's own words.
    assert _reading(_row(kind, state, device, unit)) == (value, tone)


@pytest.mark.parametrize(("row", "text", "tone"), [
    (_row("sensor", "73", "illuminance", "lx"), "73 lx", "idle"),
    (_row("binary_sensor", "off", "occupancy", phrase="Hall: Vacant"), "Vacant", "idle"),
    (_row("cover", "open", "shade", phrase="Hall: Shade {}"), "Shade Open", "idle"),
    (_row("cover", "open", "garage", phrase="Hall: Door {}"), "Door Open", "on"),
    (_row("cover", "closing", "shade", phrase="Hall: Shade {}"), "Shade Closing", "on"),
    (_row("sensor", "27.1", "temperature", "°F"), "27°F", "idle"),
    (_row("sensor", "52.6", "humidity", "%", "Yard: {} Hum"), "53% Hum", "idle"),
    (_row("binary_sensor", "on", phrase="Yard: Dark"), "Dark", "idle"),
    (_row("light", "on", phrase="Yard: Lamp {}"), "Lamp On", "warm"),
    (_row("light", "off", phrase="Yard: Lamp {}"), "Lamp Off", "idle"),
    (_row("binary_sensor", "on", phrase="Yard: Spa Connected"), "Spa Connected", "idle"),
    (_row("sensor", "Ready", phrase="Laundry: Washer Ready"), "Washer Ready", "idle"),
    (_row("media_player", "playing", phrase="Hall: Sonos {}"), "Sonos Playing", "on"),
])
def test_a_reading_has_the_cards_words_and_colour_marks_only_what_is_active(row: dict[str, Any], text: str, tone: str) -> None:
    assert _said(row) == (text, tone)


def test_a_missing_reading_names_itself_without_the_cards_words() -> None:
    for kind in ("light", "cover", "lock", "binary_sensor", "sensor", "media_player"):
        assert _said(_row(kind, None, phrase="Hall: Shade {}")) == ("Plain name Unavailable", "na")
        assert _said(_row(kind, None, phrase="Hall: Shade {}", unknown=True)) == ("Plain name Unknown", "na")


@pytest.mark.parametrize(("state", "device", "unit"), [
    *((state, "humidity", "%") for state in ("-1", "102", "NaN", "", "0x10", "1_0", "1e400")),
    ("-76.4", "temperature", "°F"), ("212.5", "temperature", "°F"), ("100.5", "temperature", "°C"),
    ("-1", "carbon_dioxide", "ppm"), ("-0.1", "illuminance", "anything"), ("warm", None, "°F"),
])
def test_a_meter_out_of_its_span_or_without_a_number_is_unknown(state: str, device: str | None, unit: str) -> None:
    assert _said(_row("sensor", state, device, unit)) == ("Plain name Unknown", "na")


@pytest.mark.parametrize(("device", "unit", "ends"), [
    ("temperature", "°F", ("-76", "212")), ("temperature", "°C", ("-60", "100")), ("humidity", "%", ("0", "100")),
])
def test_the_ends_of_a_span_are_readings(device: str, unit: str, ends: tuple[str, str]) -> None:
    assert [_said(_row("sensor", state, device, unit)) for state in ends] == [(state + unit, "idle") for state in ends]


def test_a_number_keeps_one_decimal_and_a_scale_is_never_guessed() -> None:
    assert _said(_row("sensor", "71.26", "temperature", "°F"))[0] == "71°F"
    assert _said(_row("sensor", "70.5", "temperature", "°F"))[0] == "71°F"
    assert _said(_row("sensor", "44.96", "humidity", "%"))[0] == "45%"
    assert _said(_row("sensor", "123.04", "volatile_organic_compounds_parts", "ppb"))[0] == "123 ppb"
    assert _said(_row("sensor", "33"))[0] == "33"  # A name never supplies a unit.
    assert _said(_row("sensor", "500", "temperature", "K"))[0] == "500 K"  # An unlisted unit has no span.


@pytest.mark.parametrize(("pending", "text"), [("locking", "Locking"), ("unlocking", "Unlocking"), ("error", "Error")])
def test_a_lock_says_what_it_was_asked_to_do(pending: str, text: str) -> None:
    assert _said(_row("lock", "locked", pending=pending)) == (text, "on")
    assert _said(_row("cover", "closed", pending=pending)) == ("Closed", "idle")  # Only a lock has a request.


def test_a_long_or_odd_text_is_one_line_and_bounded() -> None:
    assert _said(_row("sensor", "W" * 100))[0] == "W" * 31 + "…"
    assert _said(_row("sensor", "a\nb\t c"))[0] == "A b c"
    assert _said(_row("sensor", " "))[0] == "Unknown"
    assert _said(_row("sensor", "a" * 30 + "\U0001f3bcxx"))[0] == "A" + "a" * 29 + "\U0001f3bc…"  # A whole character, never half.
    assert _said(_row("sensor", "1e308", "illuminance", "lx"))[0] == "1e+308 lx"


def test_rows_without_a_fact_and_other_values_of_a_room_are_left_alone() -> None:
    model = {"lamp": {"kind": "light", "state": "on"}, "ringingSlots": [1, 2]}
    add_room_glance(model)
    assert model == {"lamp": {"kind": "light", "state": "on"}, "ringingSlots": [1, 2]}
