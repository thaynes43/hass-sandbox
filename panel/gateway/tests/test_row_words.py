"""What an ordinary row says on Home, in a room and in a sheet. Every reading is made up."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.row_words import (
    _FACTS,
    FACTS,
    SAID,
    add_row_facts,
    add_row_words,
    row_facts,
    row_words,
)

# The display's own tests draw these words, so they are held here to be the gateway's.
CASES: list[dict[str, Any]] = json.loads((Path(__file__).resolve().parents[2] / "client/tests/row-words.json").read_text())


def row(state: str | None = "on", *, group: str = "sensors", kind: str = "sensor", label: str = "Sample", **sent: Any) -> dict[str, Any]:
    return {"label": label, "group": group, "kind": kind, "state": state, "attributes": sent}


def said(state: str | None = "on", **given: Any) -> tuple[str, str, str] | None:
    words = row_words(row(state, **given))
    return None if words is None else (words["value"], words["detail"], words["tone"])


@pytest.mark.parametrize("case", CASES, ids=lambda case: json.dumps({key: case[key] for key in case if key not in ("words", "facts")})[:80])
def test_the_words_are_those_the_display_is_tested_with(case: dict[str, Any]) -> None:
    row = {"label": "", **{key: case[key] for key in case if key not in ("words", "facts")}}
    assert row_words(row) == case["words"] and row_facts(row) == case.get("facts", [])


def test_a_device_says_its_state_and_how_far_on_it_is() -> None:
    assert said(group="lights", kind="light", brightness=128) == ("On", "50%", "on")
    assert said("off", group="lights", kind="light", brightness=128) == ("Off", "", "idle")
    assert said(group="lights", kind="light") == ("On", "", "on")
    # A lit lamp is never said to be off because of the rounding, and only a real share is said.
    assert [said(kind="light", brightness=value)[1] for value in (0, 1, 2, 4, 127, 254, 255)] == ["0%", "1%", "1%", "2%", "50%", "100%", "100%"]  # type: ignore[index]
    assert [said(kind="light", brightness=value)[1] for value in (-1, 256, "x", "", True, None)] == [""] * 6  # type: ignore[index]
    assert said(kind="fan", percentage="66.4") == ("On", "66%", "on")
    assert said("made_up_state", kind="switch") == ("Made up state", "", "on")
    assert said("ok", kind="input_text", message="Made-up message") == ("Ok", "Made-up message", "on")


def test_a_binary_sensor_says_what_its_two_states_mean() -> None:
    assert said(kind="binary_sensor", device_class="motion") == ("Motion", "", "on")
    assert said("off", kind="binary_sensor", device_class="motion") == ("Clear", "", "idle")
    assert said("off", kind="binary_sensor", device_class="problem") == ("OK", "", "idle")
    assert said("off", kind="binary_sensor", device_class="made_up") == said("off", kind="binary_sensor") == ("Off", "", "idle")
    assert said("made_up", kind="binary_sensor", device_class="motion") == ("Made up", "", "on")


def test_the_weather_says_its_temperature_in_the_scale_it_came_in() -> None:
    assert said("partlycloudy", kind="weather", temperature=12, humidity=80.4) == ("12°", "Partlycloudy · 80% humidity", "idle")
    assert said("sunny", kind="weather", temperature="16", unit_of_measurement="K") == ("16 K", "Sunny", "idle")
    assert said("sunny", kind="weather", unit_of_measurement="mph", temperature=-0.04) == ("0°", "Sunny", "idle")
    assert said("snowy_rainy", kind="weather", humidity=101) == ("Snowy rainy", "", "idle")


def test_a_measurement_is_rounded_to_a_tenth_and_keeps_its_unit() -> None:
    for state, unit, shown in (
        ("21.46", "°C", "21.5°C"), ("412", "ppm", "412 ppm"), ("0.25", "", "0.3"), ("-0.04", "%", "0%"), ("-3.25", "°F", "-3.2°F"),
        ("72.0", "°F", "72°F"), ("1234567.89", None, "1234567.9"), (" .5 ", "W", "0.5 W"),
    ):
        assert said(state, unit_of_measurement=unit) == (shown, "", "idle"), state
    # What is no plain number is a text.
    assert said("0x1F") == ("0x1F", "", "on") and said("1e999") == ("1e999", "", "on")
    assert said("Test menu text") == ("Test menu text", "", "on")


def test_beside_a_thermostat_a_word_has_no_unit_and_a_blank_is_not_a_reading() -> None:
    assert said("67.46", group="climate", unit_of_measurement="°F") == ("67.5°F", "", "idle")
    assert said("error", group="climate", unit_of_measurement="°F") == ("Error", "", "on")
    for blank in ("", "  ", "_", "--"):
        assert said(blank, group="climate", unit_of_measurement="°F") == ("Not reported", "", "na"), blank


def test_a_player_is_named_by_what_plays() -> None:
    playing = row_words(row("playing", kind="media_player", media_title="Made-up song", media_artist="Made-up band", volume_level=0.3))
    assert playing == {"title": "Made-up song", "value": "Playing", "detail": "Made-up band · Sample · Volume 30%", "tone": "on"}
    assert row_words(row("idle", kind="media_player", volume_level=1.5)) == {"value": "Idle", "detail": "", "tone": "idle"}
    assert said("buffering", kind="media_player") == ("Buffering", "", "idle")


@pytest.mark.parametrize("group", ["lunch", "schedule", "countdown", "notifications"])
def test_a_text_is_shown_as_it_was_written(group: str) -> None:
    text = "Made-up line one, then a second clause that runs on. " * 4
    assert row_words(row(text, group=group)) == {"value": text.strip(), "detail": "", "tone": "idle", "note": True}
    assert said("made_up_text here", group=group) == ("made_up_text here", "", "idle")
    assert said("  ", group=group) == ("Nothing reported", "", "idle")
    assert said("12", group=group, unit_of_measurement="days") == ("12 days", "", "idle")
    assert said("Made-up text", group=group, message="Made-up more") == ("Made-up text", "Made-up more", "idle")
    # A missing one stays a text for its card, and is none to read.
    assert row_words(row(None, group=group)) == {"value": "Unavailable", "detail": "", "tone": "na", "note": False}
    assert row_words({**row(None, group=group), "unknown": True}) == {"value": "Unknown", "detail": "", "tone": "na", "note": False}
    # A device in the same group is none.
    for kind in ("light", "binary_sensor", "media_player"):
        assert "note" not in row_words(row(group=group, kind=kind)), kind  # type: ignore[operator]


def test_a_notification_that_is_only_switched_on_says_its_message() -> None:
    for state in ("on", "ACTIVE", "ok", "Ready", ""):
        assert said(state, group="notifications", message="Delivery") == ("Delivery", "", "idle"), state
    assert said("2 waiting", group="notifications", message="Delivery") == ("2 waiting", "Delivery", "idle")
    assert said("on", group="lunch", message="Delivery") == ("on", "Delivery", "idle")


def test_a_school_card_gives_the_reason_for_a_missing_text() -> None:
    why = {"value": "Made-up reason", "detail": "", "tone": "na", "note": True}
    for state in (None, "error"):
        assert row_words({**row(state, group="lunch"), "schoolCard": {"note": "Made-up reason", "rows": []}}) == why
    assert said("Pizza", group="lunch") == row_said({"schoolCard": {"note": "", "rows": [1]}}, "Pizza", group="lunch")


def row_said(more: dict[str, Any], state: str | None = "on", **given: Any) -> tuple[str, str, str] | None:
    words = row_words({**row(state, **given), **more})
    return None if words is None else (words["value"], words["detail"], words["tone"])


def test_a_photo_frame_is_named_by_the_filter_it_shows() -> None:
    for state, tone in (("playing", "on"), ("paused", "idle")):
        assert row_words({**row(state, group="photos"), "photoFilter": "  Made-up name "}) == {
            "title": "  Made-up name ", "value": state.capitalize(), "detail": "Filter on display", "tone": tone,
        }
    assert row_said({"photoFilter": "Made-up"}, "playing", group="photos", message="A note") == ("Playing", "Filter on display · A note", "on")


def test_a_scene_and_the_board_say_what_their_state_means() -> None:
    assert said("Dec 30, 2026 · 11:10 PM", group="scenes", kind="scene") == ("Dec 30, 2026 · 11:10 PM", "Last activated", "idle")
    assert said("on", group="sensors", kind="scene") == ("On", "", "on")
    assert said("ok", group="board") == ("Working", "", "on") and said("ok") == ("Ok", "", "on")


def test_what_the_display_words_itself_is_left_to_it() -> None:
    for kind in ("lock", "cover", "timer", "calendar", "climate"):
        assert row_words(row("open", kind=kind)) is None, kind
    # A health check is one plain word, and there are many.
    for kind in ("appdaemon", "checker", "dependency"):
        assert row_words(row("critical", group="health", kind=kind)) is None, kind
    for device in ("door", "garage_door", "window", "opening", "lock"):
        assert row_words(row("on", kind="binary_sensor", device_class=device)) is None, device
    # The words of a moment change with the clock, and the heartbeat's every few seconds.
    assert row_words(row("2031-01-06T15:00:00Z", kind="image")) is None and row_words(row("made up", device_class="timestamp")) is None
    assert row_words(row("2031-01-06 15:00:00", group="health", kind="input_datetime")) is None
    for kind in ("light", "sensor", "media_player", "binary_sensor", "input_text"):
        assert row_words(row(None, kind=kind)) is None, kind


def test_every_row_of_a_view_gets_its_words_and_nothing_else_changes() -> None:
    model: dict[str, Any] = {"a": row("21", unit_of_measurement="°C"), "b": row("locked", kind="lock"), "ringingSlots": [1]}
    before = json.loads(json.dumps(model))
    add_row_words(model)
    assert model["a"].pop(SAID) == {"value": "21°C", "detail": "", "tone": "idle"} and model == before


def facts(kind: str = "sensor", **sent: Any) -> list[list[str]]:
    return row_facts(row(None, kind=kind, **sent))


def test_a_sheet_lists_every_reading_in_one_order_and_by_its_name() -> None:
    sent: dict[str, Any] = {
        "hvac_action": "heating", "device_class": "garage_door", "message": "Hi", "volume_level": 0.5, "brightness": 255,
        "current_temperature": 20, "media_title": "A song", "percentage_step": 33.333, "duration": "0:05:00", "recurring": True,
    }
    assert facts(**sent) == [
        ["Current temperature", "20°"], ["Brightness", "100%"], ["Speed step", "33.3"], ["Title", "A song"], ["Volume", "50%"],
        ["Message", "Hi"], ["Duration", "0:05:00"], ["Type", "Garage door"], ["Activity", "Heating"], ["Recurring", "Yes"],
    ]
    assert facts(**dict(reversed(sent.items()))) == facts(**sent) and facts() == []
    assert len(set(_FACTS.values())) == len(_FACTS)  # A sheet tells its lines apart by their names.
    # A field without a name here is never listed, however much it looks like one.
    assert facts(last_updated="2031-05-06T12:05:09Z", lc=1935835509, entity_id="sensor.private", Last_changed="x", made_up=1) == []


def test_a_share_a_temperature_and_a_plain_number_are_worded_apart() -> None:
    assert facts(brightness=1, percentage="66.4", current_position=0, humidity=40.5) == [
        ["Humidity", "41%"], ["Brightness", "1%"], ["Speed", "66%"], ["Position", "0%"]]
    # One that is no share of the whole is said as it was sent.
    assert facts(brightness=300, volume_level=1.25, humidity="damp") == [["Humidity", "damp"], ["Brightness", "300"], ["Volume", "1.25"]]
    assert facts(temperature="70.04", target_temp_low=-0.04, target_temp_high="off") == [["Temperature", "70°"], ["Heat target", "0°"], ["Cool target", "off"]]
    assert facts(unit_of_measurement="ppm", message=21.46, brightness=True) == [["Unit", "ppm"], ["Brightness", "Yes"], ["Message", "21.5"]]


def test_the_weather_lists_its_temperature_in_its_own_scale() -> None:
    assert facts("weather", temperature="16", unit_of_measurement="°C", humidity=48) == [["Temperature", "16°C"], ["Humidity", "48%"]]
    assert facts("weather", temperature=61.44, unit_of_measurement="mph") == [["Temperature", "61.4°"]]
    assert facts("weather", temperature="mild") == []


def test_a_time_is_left_to_the_clock_of_the_display() -> None:
    at = "2031-05-06T12:05:09Z"
    assert facts("cover", last_changed=at) == [["Last changed", at, "time"]] and facts("timer", finishes_at=at) == [["Finishes", at, "time"]]
    assert facts(start_time="soon", last_changed=5, finishes_at="") == [["Starts", "soon", "time"], ["Finishes", ""], ["Last changed", "5"]]
    # An event's date alone, and a day that does not exist, stay as they were sent.
    for start, timed in ((at, True), ("2031-05-06 12:05:00", True), ("2031-05-06", False), ("2031-02-29T08:00:00Z", False), ("  ", False)):
        assert facts("calendar", start_time=start) == [["Starts", start, *(["time"] if timed else [])]], start


def test_the_photo_fetcher_lists_its_runs() -> None:
    last, upcoming = "2031-01-06T12:00:00Z", "2031-01-07T12:00:00Z"
    runs = {"lastFetch": last, "lastFetchCount": 0, "nextFetch": upcoming}
    lines = [["Last fetch", last, "time"], ["Photos fetched", "0"], ["Next fetch", upcoming, "time"]]
    assert row_facts(row("idle", group="photos") | runs) == lines
    assert row_facts(row("idle", group="photos", message="A note") | {"nextFetch": upcoming}) == [["Message", "A note"], lines[2]]


def test_every_row_of_a_view_gets_its_list_and_nothing_else_changes() -> None:
    model: dict[str, Any] = {"a": row("21", unit_of_measurement="°C"), "b": row("on"), "ringingSlots": [1]}
    before = json.loads(json.dumps(model))
    add_row_facts(model)
    assert model["a"].pop(FACTS) == [["Unit", "°C"]] and model == before
