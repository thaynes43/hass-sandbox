"""Home's weather in finished words. Every value here is made up: no real place, reading or forecast."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.forecast import CONDITIONS
from panel_gateway.row_words import add_row_words
from panel_gateway.weather_sky import SKY, add_sky, sky_icon

NOON = datetime(2031, 3, 10, 16, tzinfo=UTC)  # Monday, noon at the house
# The row that the display's own tests are written with.
SHARED = json.loads((Path(__file__).resolve().parents[2] / "client/tests/weather-row.json").read_text())


def day(date: str, condition: str | None = "rainy", high: float | None = 64, low: float | None = 47, chance: float | None = 40, **more: Any) -> dict[str, Any]:
    return {"date": f"2031-03-{date}", "condition": condition, "high": high, "low": low, "precipitation": chance, **more}


def weather(*days: dict[str, Any], state: str | None = "partlycloudy", label: str = "Test outdoors", sent: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    attributes = {"temperature": 61.4, "humidity": 48} if sent is None else sent
    return {"label": label, "group": "weather", "kind": "weather", "state": state, "attributes": attributes, **({"forecast": list(days)} if days else {}), **more}


def sky(*days: dict[str, Any], **more: Any) -> dict[str, Any]:
    row = weather(*days, **more)
    add_sky({"w": row}, NOON)
    return row[SKY]  # type: ignore[no-any-return]


def reading(**more: Any) -> tuple[str, str | None, str]:
    words = sky(**more)
    return words["value"], words.get("condition"), words["detail"]


def test_the_row_the_display_is_tested_with_is_what_leaves_here() -> None:
    row = json.loads(json.dumps(SHARED["sent"]))
    add_sky({"w": row}, datetime.fromisoformat(SHARED["now"]))
    add_row_words({"w": row})
    assert {key: row[key] for key in row if key not in SHARED["sent"]} == SHARED["row"]
    assert {code: sky_icon(code) for code in SHARED["icons"]} == SHARED["icons"]
    # It knows every condition a forecast can have, and the one that only the night has.
    assert set(SHARED["icons"]) == CONDITIONS | {"partlycloudy-night"}


def test_a_condition_has_a_name_and_nothing_unknown_becomes_a_sunny_day() -> None:
    for state, name in (
        ("lightning-rainy", "Lightning and rain"), ("windy-variant", "Windy and cloudy"), ("Sunny", "Sunny"), (" fog ", "Fog"),
        ("freezing_drizzle", "Freezing drizzle"), ("constructor", "Constructor"),
    ):
        assert reading(state=state)[1] == name
    for state in ("  ", "none", "<b>", "9lives", "a" * 41):
        assert reading(state=state) == ("61.4°", None, "48% humidity"), state
    # Only an exact condition is drawn.
    for state in ("unknown", "notcloudy", "home", "Sunny", "<svg>", "constructor"):
        assert "icon" not in sky(state=state), state
    assert sky_icon(None) is None


def test_the_temperature_leads_in_its_own_scale_and_without_one_the_condition_does() -> None:
    for unit, shown in (("°F", "16°F"), ("°C", "16°C"), ("K", "16 K"), ("mph", "16°"), ("C", "16°"), (False, "16°"), (None, "16°")):
        assert reading(sent={"temperature": "16", "unit_of_measurement": unit}) == (shown, "Partly cloudy", "")
    assert reading(sent={"humidity": 48}) == ("Partly cloudy", None, "48% humidity")
    assert reading(sent={"temperature": "0x10"}, state="made-up sky") == ("Made up sky", None, "")
    assert reading(sent={}, state="<b>") == ("<b>", None, "")
    for humidity in (-1, 101, "x", True):
        assert reading(sent={"temperature": 0, "humidity": humidity}) == ("0°", "Partly cloudy", "")


def test_a_day_says_what_was_reported_and_leaves_out_the_rest() -> None:
    bare, dry, wet, odd = sky(
        day("11", None, None, None, None), day("12", "sunny", -0.4, -12.6, 0), day("13", chance=None, amount="0.6 in"), day("14", high=30, low=35, chance=99.5),
    )["days"]
    assert bare == {"date": "2031-03-11", "short": "Tue", "name": "Tuesday", "monthDay": "Mar 11", "said": "No forecast values reported"}
    # The place of a chance of 0% stays empty. Only the calendar's line says it.
    assert (dry["high"], dry["low"], dry["range"], dry.get("precipitation")) == ("0°", "-13°", [-12.6, -0.4], None)
    assert dry["said"] == "Sunny, high 0°, low -13°, 0% chance of precipitation"
    assert (wet["precipitation"], wet["said"]) == ("0.6 in", "Rainy, high 64°, low 47°, 0.6 in precipitation")
    # Values the wrong way round are said, and give no range to draw.
    assert (odd["high"], odd["low"], odd["precipitation"], odd.get("range")) == ("30°", "35°", "100%", None)


def test_a_day_keeps_the_scale_of_its_source_and_the_calendar_says_none() -> None:
    for unit, scale in (("°F", "°F"), ("°C", "°C"), ("K", " K"), ("m/s", "°"), (None, "°")):
        (one,) = sky(day("10"), sent={"unit_of_measurement": unit})["days"]
        assert (one["high"], one["low"]) == (f"64{scale}", f"47{scale}")
        assert one["said"] == "Rainy, high 64°, low 47°, 40% chance of precipitation"


def test_after_dark_a_clear_or_partly_cloudy_sky_has_the_moon() -> None:
    days = [day(f"{n:02}", condition) for n, condition in ((9, "sunny"), (10, "sunny"), (11, "partlycloudy"), (12, "sunny"), (13, "rainy"))]
    dark = sky(*days, state="sunny", night=True)
    assert (dark["condition"], dark["icon"]) == ("Clear night", "moon")
    assert sky(state="partlycloudy", night=True)["icon"] == "weather-partlycloudy-night"
    assert sky(state="rainy", night=True)["icon"] == "weather-rainy"
    # Today and, for after midnight, tomorrow. The display takes it only while that day is today.
    assert [one.get("dark", {}).get("icon") for one in dark["days"]] == ["moon", "moon", "weather-partlycloudy-night", None, None]
    assert [one.get("icon") for one in dark["days"]] == ["weather", "weather", "weather-partlycloudy", "weather", "weather-rainy"]
    assert dark["days"][1]["dark"]["said"] == "Clear night, high 64°, low 47°, 40% chance of precipitation"
    light = sky(*days, state="sunny")
    assert light["icon"] == "weather" and not any("dark" in one for one in light["days"])


def test_the_reading_now_is_marked_only_while_it_is_current() -> None:
    assert sky(day("10"))["at"] == 61.4 and sky(day("10"), sent={"temperature": "58"})["at"] == 58
    assert "at" not in sky(day("10"), old="Updated 6 AM") and "at" not in sky(day("10"), sent={})


def test_the_calendar_names_the_source_only_when_there_are_several() -> None:
    def lines(*rows: dict[str, Any]) -> list[list[str]]:
        add_sky({f"w{n}": row for n, row in enumerate(rows)}, NOON)
        return [[one["said"].split(",")[0] for one in row[SKY]["days"]] for row in rows]

    assert lines(weather(day("10"), label="Roof"), weather(label="Silent")) == [["Rainy"], []]
    # One whose days are all over does not count either.
    assert lines(weather(day("10"), label="Roof"), weather(day("08"), label="Silent"))[0] == ["Rainy"]
    assert lines(weather(day("10"), label="Roof"), weather(day("10", None, None, None, None), day("11", "snowy"), label="Airport")) == [
        ["Roof: Rainy"], ["Airport: no forecast values reported", "Airport: Snowy"],
    ]
    # Two of the same name are numbered in the order they came, and no two sources ever share a name.
    names = [line[0].split(":")[0] for line in lines(*(weather(day("10"), label=label) for label in ("Roof", "Roof", "Roof (1)")))]
    assert names == ["Roof (2)", "Roof (3)", "Roof (1)"]


@pytest.mark.parametrize("row", [
    weather(state=None, sent={}), weather(state=""), {**weather(), "kind": "sensor"}, {**weather(), "group": "sensors"},
])
def test_only_a_weather_entry_with_a_reading_has_a_sky(row: dict[str, Any]) -> None:
    add_sky({"w": row}, NOON)
    assert SKY not in row


@pytest.mark.parametrize("other", [{"on": True}, {}, True, None, "text", ["weather"], {"kind": "weather"}, {"group": "weather"}, {"group": "weather", "kind": "weather"}])
def test_an_entry_of_another_shape_costs_neither_home_nor_the_weather_beside_it(other: object) -> None:
    row, kept = weather(day("10")), json.dumps(other)
    add_sky({"lamp": other, "w": row}, NOON)
    assert row[SKY]["days"][0]["condition"] == "Rainy" and json.dumps(other) == kept
