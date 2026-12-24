"""What a thermostat says on Home, in a room's tile and on the climate sheet. Every reading is made up."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.climate_facts import climate_reading
from panel_gateway.upstream import attribute_value

# The display's own tests draw these words, so they are held here to be the gateway's.
CASES: list[dict[str, Any]] = json.loads((Path(__file__).resolve().parents[2] / "client/tests/climate-words.json").read_text())
PAIR = {"target_temp_low": 66, "target_temp_high": 72}


def says(state: str = "heat", **sent: Any) -> dict[str, Any]:
    return climate_reading("Sample", state, sent)


@pytest.mark.parametrize("case", CASES, ids=lambda case: f"{case['state']} {json.dumps(case['attributes'])}"[:70])
def test_the_words_are_those_the_display_is_tested_with(case: dict[str, Any]) -> None:
    sent = case["attributes"]
    assert climate_reading("Sample", case["state"], sent) == case["words"]
    # Whatever order they came in.
    assert climate_reading("Sample", case["state"], dict(reversed(sent.items()))) == case["words"]


def test_a_reading_in_every_place() -> None:
    assert says("heat_cool", current_temperature=70.25, **PAIR, hvac_action="heating", current_humidity=41.5, unit_of_measurement="°F") == {
        "tile": {"value": "70.3°", "tone": "on", "detail": "Heating to 66°–72° · 42% humidity", "glance": "70.3° → 66°–72°"},
        "glance": {
            "label": "Sample", "mode": "Heat cool", "tone": "on", "current": "70.3", "target": "66–72°F", "unit": "°F", "active": "heating",
            "doing": "Heating",
        },
        "sheet": {
            "live": True, "tone": "on", "mode": "Heat cool", "temps": [["Current", "70.3°"], ["Target", "66° – 72°"]], "gap": "Within target range",
            "status": [["Mode", "Heat cool"], ["Activity", "Heating"], ["Current humidity", "42%"]], "rows": [["Unit", "°F"]],
        },
    }


def sheet(state: str = "heat", **sent: Any) -> dict[str, Any]:
    found: dict[str, Any] = says(state, **sent)["sheet"]
    return found


def test_the_sheet_says_what_was_not_sent_and_never_guesses_it() -> None:
    bare = sheet()
    assert bare["temps"] == [["Current", None], ["Target", None]] and bare["status"] == [["Mode", "Heat"], ["Activity", "Not reported"]]
    assert sheet("heat_cool", current_temperature=66)["temps"] == [["Current", "66°"], ["Target", None]]
    blank = sheet(temperature=69, hvac_action="")
    assert blank["temps"] == [["Current", None], ["Target", "69°"]] and blank["status"][1] == ["Activity", "Not reported"]
    # An off mode with a running action is shown as sent, and a word nobody has seen in its own words.
    assert sheet("off", hvac_action="heating")["status"] == [["Mode", "Off"], ["Activity", "Heating"]]
    assert sheet("made_up_mode", hvac_action="made_up_fault")["status"] == [["Mode", "Made up mode"], ["Activity", "Made up fault"]]
    assert [sheet(state)["tone"] for state in ("off", "heat", "made_up_mode", "unavailable")] == ["idle", "on", "on", "na"]


def test_a_state_that_cannot_be_read_keeps_what_was_sent_as_rows() -> None:
    for state in ("unavailable", "unknown", "", " _ "):
        said = sheet(state, current_temperature=68, temperature=70, hvac_action="heating", current_humidity=40)
        assert (said["live"], said["tone"]) == (False, "na") and said["status"][1:] == [["Activity", "Heating"], ["Current humidity", "40%"]]
        assert said["rows"] == [["Temperature", "70°"], ["Current temperature", "68°"]]
        assert sheet(state, **PAIR)["rows"] == [["Heat target", "66°"], ["Cool target", "72°"]]


def test_the_sheet_has_a_degree_sign_and_the_scale_as_a_row() -> None:
    for unit in ("°F", "°C", "K"):
        said = sheet(current_temperature=20.55, temperature=-3, unit_of_measurement=unit)
        assert said["temps"] == [["Current", "20.6°"], ["Target", "-3°"]] and said["rows"] == [["Unit", unit]]


def test_a_pair_is_one_target_and_a_single_target_goes_before_it() -> None:
    assert sheet("heat_cool", target_temp_high="72.5", current_temperature=68, target_temp_low=66.04)["temps"] == [["Current", "68°"], ["Target", "66° – 72.5°"]]
    # The pair is read from what was sent, never from the mode's name. Nothing is put in order or corrected.
    for mode in ("heat", "cool", "off", "auto", "made_up_mode"):
        assert sheet(mode, target_temp_low=-3, target_temp_high=-5)["temps"] == [["Current", None], ["Target", "-3° – -5°"]], mode
    single = sheet("heat_cool", temperature=70, target_temp_low=66, target_temp_high="made_up", current_temperature=69)
    assert single["temps"] == [["Current", "69°"], ["Target", "70°"]] and single["rows"] == [["Heat target", "66°"], ["Cool target", "made_up"]]
    odd = sheet("heat_cool", temperature="n/a", **PAIR)
    assert odd["temps"] == [["Current", None], ["Target", "66° – 72°"]] and odd["rows"] == [["Temperature", "n/a"]]
    # Half a pair names the target it has and says that the other is not reported.
    assert sheet("heat_cool", target_temp_low=66)["temps"] == [["Current", None], ["Heat target", "66°"], ["Cool target", None]]
    high = sheet("heat_cool", current_temperature=70, target_temp_low="error", target_temp_high=72)
    assert high["temps"] == [["Current", "70°"], ["Heat target", None], ["Cool target", "72°"]] and high["rows"] == [["Heat target", "error"]]


def test_the_comparison_uses_the_numbers_shown_and_is_left_out_when_any_is_missing() -> None:
    assert sheet(current_temperature=67.5, temperature=70)["gap"] == "2.5° below target"
    assert sheet("cool", current_temperature="70.3", temperature="70.1")["gap"] == "0.2° above target"
    assert sheet(current_temperature=70.04, temperature=70)["gap"] == "At target"
    for now, gap in ((66, "Within target range"), (72, "Within target range"), (65, "1° below heat target"), (73.5, "1.5° above cool target")):
        assert sheet("heat_cool", current_temperature=now, **PAIR)["gap"] == gap
    missing: list[tuple[str, dict[str, Any]]] = [
        ("heat", {}), ("heat", {"temperature": 70}), ("heat", {"current_temperature": 70}), ("heat", {"current_temperature": "error", "temperature": 70}),
        *((state, {"current_temperature": 60, "temperature": 70}) for state in ("off", "unavailable", "unknown")),
        ("auto", {"current_temperature": 70, "target_temp_low": 66}), ("auto", {"current_temperature": 70, "target_temp_low": 72, "target_temp_high": 66}),
    ]
    for state, sent in missing:
        assert sheet(state, **sent)["gap"] is None, (state, sent)


def test_home_has_the_scale_that_was_reported_and_both_ends_of_a_pair() -> None:
    def shows(state: str, **sent: Any) -> tuple[Any, ...]:
        glance = says(state, **sent)["glance"]
        return glance["current"], glance["target"], glance["unit"], glance["mode"]

    assert shows("heat", current_temperature=68.44, temperature=70.5, unit_of_measurement="°F") == ("68.4", "70.5°F", "°F", "Heat")
    assert shows("cool", current_temperature="21.04", temperature="20.5", unit_of_measurement="°C") == ("21", "20.5°C", "°C", "Cool")
    assert shows("heat", current_temperature=289.5, temperature=290, unit_of_measurement="K") == ("289.5", "290K", "K", "Heat")
    assert shows("off", current_temperature=0, temperature=0, unit_of_measurement="F") == ("0", "0°", "°", "Off")
    for mode in ("auto", "heat_cool"):
        assert shows(mode, target_temp_low=66.5, target_temp_high=72)[:2] == (None, "66.5–72°")
        assert shows(mode, **PAIR, temperature=70)[1] == "70°"
    for mode, pair in (("heat", PAIR), ("off", PAIR), ("auto", {**PAIR, "target_temp_high": 65}), ("auto", {"target_temp_low": 66}), ("auto", {"target_temp_high": 72})):
        assert shows(mode, **pair)[1] is None


def test_heating_or_cooling_is_named_only_while_the_mode_allows_it() -> None:
    one = {"temperature": 70}
    rows: list[tuple[str, str, dict[str, Any], str]] = [
        ("heat", "heating", one, "Heating"), ("cool", "cooling", one, "Cooling"), ("heat_cool", "cooling", PAIR, "Cooling"), ("auto", "heating", PAIR, "Heating"),
        ("heat", "cooling", one, "Heat"), ("heat", "idle", one, "Heat"), ("off", "heating", one, "Off"), ("unavailable", "heating", one, "Unavailable"),
    ]
    for state, action, target, doing in rows:
        glance = says(state, **target, hvac_action=action)["glance"]
        assert (glance["doing"], glance["active"]) == (doing, action if doing.lower() == action else ""), (state, action)


def test_a_tile_shows_both_targets_of_an_automatic_mode_and_never_a_made_up_range() -> None:
    now = {"current_temperature": 68, "hvac_action": "idle", "current_humidity": 41}
    for state in ("heat_cool", "auto"):
        assert says(state, **now, **PAIR)["tile"] == {"value": "68°", "tone": "on", "glance": "68° → 66°–72°", "detail": "Idle to 66°–72° · 41% humidity"}
        # Inverted, partial, a yes or no, no number or out of all bounds: no range.
        for low, high in ((74, 64), (64, None), (None, 74), (True, 74), ("", 74), (64, "74°"), (-77, 74), (64, 213)):
            pair = {name: value for name, value in (("target_temp_low", low), ("target_temp_high", high)) if value is not None}
            assert says(state, **now, **pair)["tile"] == {"value": "68°", "tone": "on", "detail": "Idle · 41% humidity"}, (state, low, high)
    text = says("auto", current_temperature="68.44", target_temp_low="63.96", target_temp_high=" 74.25 ")["tile"]
    assert (text["glance"], text["detail"]) == ("68.4° → 64°–74.3°", "Auto to 64°–74.3°")
    # Without the temperature now the pair stands alone. A single target goes before it, unless it is no number.
    assert says("heat_cool", **PAIR)["tile"] == {"value": "Heat cool", "tone": "on", "glance": "66°–72°", "detail": "Heat cool to 66°–72°"}
    assert says("heat_cool", **PAIR, **now, temperature=70)["tile"]["glance"] == "68° → 70°"
    assert says("auto", **PAIR, **now, temperature="unknown")["tile"]["glance"] == "68° → 66°–72°"
    # Only the automatic modes read the pair.
    for state in ("heat", "cool", "dry", "made_up"):
        assert says(state, **now, **PAIR)["tile"] == {"value": "68°", "tone": "on", "detail": "Idle · 41% humidity"}
    assert says("off", current_temperature=68, **PAIR, current_humidity=41)["tile"] == {
        "value": "68°", "tone": "idle", "glance": "68° · Off", "detail": "Off · 41% humidity",
    }


def test_home_leaves_the_maker_out_of_the_name() -> None:
    names = {"Sample lower Ecobee": "Sample lower", "Sample ECOBEE": "Sample", "Ecobee": "Ecobee", "Ecobee upstairs": "Ecobee upstairs"}
    assert {label: climate_reading(label, "heat", {})["glance"]["label"] for label in names} == names


def test_without_a_reading_nothing_is_a_number() -> None:
    for state, word in (("unavailable", "Unavailable"), ("unknown", "Unknown"), ("", "Not reported"), (" _ ", "Not reported")):
        said = says(state, current_temperature=68, temperature=70, hvac_action="heating")
        assert said["tile"] == {"value": word, "tone": "na", "detail": ""}
        assert (said["glance"]["current"], said["glance"]["target"], said["glance"]["tone"], said["glance"]["doing"]) == (None, None, "na", word)
        assert said["sheet"]["temps"] == [["Current", None], ["Target", None]] and said["sheet"]["gap"] is None


def test_a_half_is_rounded_up_as_the_display_rounds_its_own_numbers() -> None:
    for sent, shown in ((68.25, "68.3"), (68.35, "68.4"), (68.05, "68.1"), (-0.04, "0"), (-3.25, "-3.2"), (70.0, "70"), (" 69.96 ", "70"), ("7e1", "70")):
        assert says(current_temperature=sent)["tile"]["value"] == f"{shown}°"
    assert says(current_humidity=40.5)["tile"]["detail"] == "Heat · 41% humidity"
    # A share of more than the whole is said as it came, and never as a share.
    for share in (120, 100.5, -1, "120"):
        said = says(current_humidity=share)
        assert said["tile"]["detail"] == "Heat" and said["sheet"]["status"][2] == ["Current humidity", str(share)]


def test_only_a_number_is_set_large_and_everything_sent_is_said_once() -> None:
    names = {"temperature": "Temperature", "current_temperature": "Current temperature", "target_temp_low": "Heat target", "target_temp_high": "Cool target"}
    for value in ("error°", "error", "°", " ", "NaN", "Infinity", "1e999", True):
        text = "Yes" if value is True else value
        sheet = says("heat_cool", **dict.fromkeys(names, value))["sheet"]
        assert sheet["temps"] == [["Current", None], ["Target", None]] and sheet["rows"] == [[name, text] for name in names.values()]
        # One good number among them is the only thing set large, and the others stay rows.
        for one in names:
            sheet = says("heat_cool", **{**dict.fromkeys(names, value), one: 71})["sheet"]
            assert [text for _, text in sheet["temps"] if text] == ["71°"], (one, value)
            assert sheet["rows"] == [[name, text] for key, name in names.items() if key != one]


def test_no_value_that_may_leave_stops_the_words() -> None:
    odd = [None, True, False, "", " ", "\n", "x" * 255, "1" * 255, "1e999", "-1e999", "nan", "inf", "0x40", "٧٠", "°", 1e15, -1e15, 10**15, 0, -0.0, 1e-300, 5e-324]
    names = ["current_temperature", "temperature", "target_temp_low", "target_temp_high", "current_humidity", "humidity", "hvac_action", "unit_of_measurement"]
    for value in odd:
        assert value is None or attribute_value(value) == value
        for state in ("heat", "heat_cool", "off", "unavailable", "x" * 255):
            for sent in ({name: value for name in names}, *({**PAIR, "temperature": 70, "current_temperature": 68, name: value} for name in names)):
                said = says(state, **{name: each for name, each in sent.items() if each is not None})
                assert json.loads(json.dumps(said, allow_nan=False)) == said
