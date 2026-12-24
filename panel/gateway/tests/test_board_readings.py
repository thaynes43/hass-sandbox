"""The readings a message on the Board can hold (D-04). Every device, value and message here is made up."""

from __future__ import annotations

import importlib.util
import random
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import board_readings as live
from panel_gateway.card_context import CardContext
from panel_gateway.connected import load_policy
from panel_gateway.history_view import said
from panel_gateway.policy import Policy
from panel_gateway.room_glance import _reading
from panel_gateway.upstream import UpstreamError
from tests.fakes import settle
from tests.harness import Harness, async_test
from tests.test_connected import _item, binding

# The controller that fills the placeholders in is another app of this repository. Its own code judges ours.
_SPEC = importlib.util.spec_from_file_location(
    "board_template_resolver",
    Path(__file__).resolve().parents[3] / "appdaemon/apps/vestaboard_apps/_shared/template_resolver.py",
)
assert _SPEC and _SPEC.loader
RESOLVER: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(RESOLVER)

States = dict[str, tuple[str, Mapping[str, object]]]


def policy(home: list[dict[str, Any]] | None = None, **rooms: list[dict[str, Any]]) -> Policy:
    data = binding()
    data["views"]["home"] = home or data["views"]["home"]
    for room, items in rooms.items():
        data["views"]["rooms/" + room.replace("_", "-")] = items
    return load_policy(data)


HOUSE = policy(
    [
        _item("sky", "weather.made_up", "weather", ["temperature"], "Some forecast"),
        _item("heat", "climate.made_up", "climate", ["current_temperature", "hvac_action"], "Attic"),
        _item("song", "media_player.made_up", "music", ["media_title"], "Attic Speaker"),
        _item("days", "sensor.made_up_countdown", "countdown", [], "Countdown Publisher"),
        _item("gate", "cover.made_up_gate", "garage", [], "Gate"),
        _item("food", "sensor.made_up_food", "lunch", [], "Food"),
        _item("eye", "camera.made_up", "cameras", [], "Eye"),
    ],
    shed=[
        _item("shed_air", "sensor.made_up_shed", "sensors", [], "Shed temperature"),
        _item("shed_night", "light.made_up_night", "lights", [], "Night Light"),
        _item("shed_gate", "cover.made_up_gate", "covers", [], "Gate"),
        _item("shed_tilt", "scene.made_up", "scenes", [], "Tilt"),
    ],
    entrance=[
        _item("hall_night", "light.made_up_hall", "lights", [], "Night Light"),
        _item("hall_night_2", "light.made_up_hall_2", "lights", [], "Night light"),
        _item("hall_door", "binary_sensor.made_up_door", "sensors", [], "Door [inner]"),
    ],
)
LIST = {reading.name: reading for reading in live.readings(HOUSE)}


def placed(entity: str, state: str | None, attributes: Mapping[str, object], attribute: str | None = None) -> tuple[str, str] | None:
    reading = live.Reading("Made up", "shed", entity, attribute, entity.partition(".")[0])
    return live.told(reading, {} if state is None else {entity: (state, attributes)})


def on_the_board(template: str, states: States) -> str:
    def state(entity: str, attribute: str | None = None) -> object:
        found = states.get(entity)
        return None if found is None else found[0] if attribute is None else found[1].get(attribute)

    return str(RESOLVER.resolve_template(template, state)[0])


# --- the list --------------------------------------------------------------------------


def test_the_list_is_what_the_cards_show_under_their_own_groups() -> None:
    groups: dict[str, list[str]] = {}
    for reading in live.readings(HOUSE):
        groups.setdefault(reading.group, []).append(reading.name)
    assert {group: groups[group] for group in ("Weather", "Climate", "Music", "Countdown", "Garage")} == {
        "Weather": ["Weather", "Weather temperature", "Weather humidity", "Weather wind", "Weather pressure"],
        "Climate": ["Attic mode", "Attic temperature", "Attic action"],
        "Music": ["Attic Speaker", "Attic Speaker title"],
        "Countdown": ["Countdown"],
        "Garage": ["Gate"],
    }
    assert groups["Shed"] == ["Shed temperature", "Shed Night Light", "Gate"]
    # Pictures, lists and buttons have no reading.
    assert not {"Lunch", "Cameras"} & groups.keys() and "Tilt" not in LIST
    # A room has the name of its button on the display.
    router = (Path(__file__).resolve().parents[2] / "client/src/core/router.ts").read_text()
    rooms = re.findall(r"^  \['[a-z-]+', '([^']+)'\],$", router, re.MULTILINE)
    assert len(rooms) == 12 and set(rooms) == groups.keys() - {"Weather", "Climate", "Music", "Countdown", "Garage"}


def test_a_name_stands_for_one_reading_only() -> None:
    assert LIST["Entrance Night Light"].entity == "light.made_up_hall"
    assert LIST["Entrance Night light 2"].entity == "light.made_up_hall_2"
    assert LIST["Shed Night Light"].entity == "light.made_up_night"
    seen: dict[str, live.Source] = {}
    for reading in live.readings(HOUSE):
        assert seen.setdefault(reading.name.casefold(), reading.source) == reading.source
    # Brackets mark a name in the text, so none may be in one.
    assert "Door (inner)" in LIST


def test_a_part_of_the_room_names_a_device_before_the_room_does() -> None:
    rows = [
        (("Attic", "Bath", "Night Light"), "rooms/attic", ("light.a", None), "light"),
        (("Attic", "Hall", "Night Light"), "rooms/attic", ("light.b", None), "light"),
        (("Cellar", "Bath", "Fan"), "rooms/cellar", ("fan.c", None), "fan"),
        (("Attic", "Bath", "Fan"), "rooms/attic", ("fan.d", None), "fan"),
        (("Attic", "Hall", "Hall Night Light"), "rooms/attic", ("light.e", None), "light"),
    ]
    names = {reading.entity: reading.name for reading in live._named(rows)}
    assert names == {
        "light.a": "Bath Night Light", "light.e": "Hall Night Light", "light.b": "Attic Hall Night Light",
        "fan.c": "Cellar Bath Fan", "fan.d": "Attic Bath Fan",
    }


# --- wording: the panel's, and what the controller makes of it -------------------------

TEMPERATURE = {"device_class": "temperature", "unit_of_measurement": "°F"}


@pytest.mark.parametrize(("entity", "state", "attributes"), [
    ("sensor.x", "69.44", TEMPERATURE), ("sensor.x", "69.5", TEMPERATURE), ("sensor.x", "-0.4", TEMPERATURE), ("sensor.x", "-3.5", TEMPERATURE),
    ("sensor.x", "57.80", {"unit_of_measurement": "%"}), ("sensor.x", "583.0", {"unit_of_measurement": "ppm"}),
    ("sensor.x", "0.25", {"unit_of_measurement": "W"}), ("sensor.x", "1234567.89", {"unit_of_measurement": "W"}),
    ("sensor.x", "12.06", {}), ("sensor.x", "power_off", {"device_class": "enum"}), ("sensor.x", "12D 3H 4M", {}),
    *(("binary_sensor.x", state, {"device_class": device}) for state in ("on", "off")
      for device in ("door", "garage_door", "window", "lock", "motion", "occupancy", "moisture", "problem", "connectivity", None)),
    *(("lock.x", state, {}) for state in ("locked", "unlocked", "jammed", "locking")),
    *(("cover.x", state, {}) for state in ("open", "closed", "opening")),
    ("light.x", "on", {}), ("switch.x", "off", {}), ("fan.x", "on", {}), ("timer.x", "active", {}), ("media_player.x", "playing", {}),
    ("input_boolean.x", "on", {}), ("input_text.x", "All made up", {}),
])
def test_the_words_are_those_of_the_tiles(entity: str, state: str, attributes: dict[str, object]) -> None:
    found = placed(entity, state, attributes)
    assert found is not None
    placeholder, value = found
    tile = _reading({"kind": entity.partition(".")[0], "state": state, "attributes": attributes})[0]
    # The Board has capitals only.
    assert value.upper() == tile.upper()
    assert on_the_board(placeholder, {entity: (state, attributes)}) == value


@pytest.mark.parametrize(("name", "state", "attributes", "value"), [
    ("Weather", "partlycloudy", {}, "Partly cloudy"), ("Weather", "clear-night", {}, "Clear night"), ("Weather", "sunny", {}, "sunny"),
    ("Weather temperature", "sunny", {"temperature": 41.27, "temperature_unit": "°F"}, "41.3°F"),
    ("Weather humidity", "sunny", {"humidity": 94.5}, "95%"),
    ("Weather wind", "sunny", {"wind_speed": 7.39, "wind_speed_unit": "mph"}, "7 mph"), ("Weather wind", "sunny", {"wind_speed": 7.39}, "7"),
    ("Weather pressure", "sunny", {"pressure": 30.31, "pressure_unit": "inHg"}, "30.31 inHg"),
    ("Attic mode", "heat_cool", {}, "heat cool"), ("Attic temperature", "heat", {"current_temperature": 67.7}, "67.7°"),
    ("Attic action", "heat", {"hvac_action": "idle"}, "idle"), ("Attic action", "heat", {}, "N/A"),
    ("Attic Speaker title", "playing", {"media_title": "Made_Up Song"}, "Made_Up Song"),
    *((name, state, {"current_temperature": 60}, "N/A") for name in ("Weather", "Attic mode", "Shed temperature", "Gate")
      for state in ("unavailable", "unknown")),
    ("Attic temperature", "unavailable", {}, "N/A"),
])
def test_the_preview_shows_what_the_controller_will_write(name: str, state: str, attributes: dict[str, object], value: str) -> None:
    reading = LIST[name]
    found = live.told(reading, {reading.entity: (state, attributes)})
    assert found is not None and found[1] == value
    assert on_the_board(found[0], {reading.entity: (state, attributes)}) == value


def test_any_form_a_saved_message_can_have_is_read_as_the_controller_reads_it() -> None:
    """Such a message can be older than this list, or written by hand. One that cannot be read must not close the library."""
    pick = random.Random(7)
    pairs = ("on=Open", "off=Closed", "=", "=x", "on=", "a=b=c", "", " on=Open", "off", "0", "1", "2°F", "0.5", " W", "%")
    values = ("on", "off", "", "0", "1", "72.45", "-0.5", "0.5", "-0.04", "2.675", "1e3", "1e20", "nan", "inf", "not_home", "unknown",
              "unavailable", " 7 ", "1_000", "\u0663", "72,5", "x" * 200, "1" * 140, None, True, 12, 2.675, ["a"], {"b": 1})
    forms = {"on=Open;off=Closed;", "on=Open;off", ";", "=", "0", "9", "10"}
    while len(forms) < 1500:
        forms.add(";".join(pick.choices(pairs, k=pick.randint(1, 4))))
        forms.add("".join(pick.choices("019.,\u00b0F%=;_ on", k=pick.randint(1, 5))))
    for form in sorted(forms - {""}):
        for value in pick.sample(values, 6):
            place = f"{{sensor.made_up.it|{form}}}"
            written = RESOLVER.resolve_template(place, lambda entity, attribute, value=value: value)[0]
            assert live.value_of(place, {"sensor.made_up": ("on", {"it": value})}) == written, (place, value)
    assert live.value_of("{sensor.made_up|9}", {"sensor.made_up": ("1e308", {})}) == "1e308"  # which the controller cannot round


@pytest.mark.parametrize("sky", [
    "clear-night", "cloudy", "exceptional", "fog", "hail", "lightning", "lightning-rainy", "partlycloudy", "pouring", "rainy", "snowy",
    "snowy-rainy", "sunny", "windy", "windy-variant",
])
def test_the_weather_has_the_words_of_its_history(sky: str) -> None:
    assert live.told(LIST["Weather"], {"weather.made_up": (sky, {})})[1].upper() == said({"kind": "weather"}, sky)[0].upper()  # type: ignore[index]


def test_a_device_that_reports_nothing_is_not_available() -> None:
    assert placed("lock.x", None, {}) == ("{lock.x}", "N/A")


def test_a_time_stamp_is_no_reading() -> None:
    assert placed("sensor.x", "2031-01-06T12:00:00+00:00", {"device_class": "timestamp"}) is None


@pytest.mark.parametrize(("unit", "shown"), [("µg/m³", " ug/m3"), ("a|b{c}", " abc"), ("°C", "°C")])
def test_a_unit_never_breaks_its_placeholder(unit: str, shown: str) -> None:
    found = placed("sensor.x", "7", {"unit_of_measurement": unit})
    assert found is not None and found[1] == "7" + shown
    assert on_the_board(found[0], {"sensor.x": ("7", {})}) == found[1]


# --- text and template -----------------------------------------------------------------

PLACES = {"Shed": "{sensor.made_up_shed|0°F}", "Gate": "{cover.made_up_gate}"}


def test_names_become_placeholders_and_come_back() -> None:
    text = "SHED [Shed]\n\nGATE IS [Gate], [Shed]!"
    assert live.named_in(text) == ["Shed", "Gate"]
    template = live.template(text, PLACES)
    assert template == "SHED {sensor.made_up_shed|0°F}\n\nGATE IS {cover.made_up_gate}, {sensor.made_up_shed|0°F}!"
    assert live.placeholders(template) == [PLACES["Shed"], PLACES["Gate"], PLACES["Shed"]]
    assert live.as_text(template, {place: name for name, place in PLACES.items()}) == text


@pytest.mark.parametrize("text", [
    "", "NO READING", "[Unknown]", "{sensor.secret}", "{", "}{", "[Shed", "Shed]", "[", "[Shed [", "é{sensor.é}", "\t{", "[sensor.made_up_shed]",
    "[]", "[She\nd]", "{sensor.secret|0}", "\uff5bsensor.secret\uff5d", "\\{sensor.secret}",
])
def test_nothing_typed_is_ever_a_placeholder(text: str) -> None:
    for typed in (text, f"[Shed]{text}", f"{text}[Shed]", f"{{{text}}}", f"{text}[[Shed]]{text}"):
        template = live.template(typed, PLACES)
        assert set(live.placeholders(template)) <= {PLACES["Shed"]}, typed
        assert set(template.replace(PLACES["Shed"], "")) <= {*live.TILES, "\n"}, typed


def test_a_saved_placeholder_keeps_its_place() -> None:
    saved = "Load {sensor.elsewhere}% [now] {sensor.elsewhere} {sensor.other.level|0%} {cover.made_up_gate|open=UP}"
    gate = live.Reading("Gate", "Garage", "cover.made_up_gate", None, "cover")
    names = live.saved_places([saved, None, "PLAIN"], [gate])
    text = live.as_text(saved, {place: name for name, place in names.items()})
    assert re.fullmatch(r"Load (\[Other reading \d{3}\])% \(now\) \1 \[Other reading \d{3}\] \[Gate as saved\]", text)
    assert live.template(text, names) == saved.replace("Load", "LOAD").replace("[now]", "(NOW)")
    assert len(names) == 3


def test_a_name_from_the_library_is_never_the_name_of_a_reading() -> None:
    shown = [live.Reading(name, "Garage", entity, None, "cover") for name, entity in (("Gate", "cover.a"), ("Gate as saved", "cover.b"))]
    names = live.saved_places(["{cover.a|open=UP}"], shown)
    assert list(names.values()) == ["{cover.a|open=UP}"] and re.fullmatch(r"Gate as saved \d{3}", next(iter(names)))


# --- reading a room that nobody has open -----------------------------------------------


@async_test
async def test_a_room_nobody_has_open_is_read_once() -> None:
    shed, gate = "sensor.made_up_shed", "cover.made_up_gate"
    async with Harness(states={shed: "41", gate: "open", "sensor.elsewhere": "1"}, policy=HOUSE) as h:
        h.ha.attributes = {shed: dict(TEMPERATURE)}
        client = await h.client(view="home")
        client.drain()
        upstream = h.gateway.upstream
        assert shed not in upstream.subscribed
        before = h.ha.active_scopes()
        found = await upstream.peek(frozenset({shed, gate, "light.made_up_hall"}), upstream.generation)
        assert found[shed][0] == "41" and found[shed][1]["device_class"] == "temperature" and found[gate][0] == "open"
        assert "light.made_up_hall" not in found  # Home Assistant does not have it
        await settle()
        assert h.ha.active_scopes() == before and shed not in upstream.states
        # A change of it afterwards reaches nobody, and the open view keeps working.
        assert client.drain() == []


@async_test
async def test_only_bound_entities_of_this_connection_are_read() -> None:
    async with Harness(states={"sensor.elsewhere": "1", "cover.made_up_gate": "open"}, policy=HOUSE) as h:
        upstream = h.gateway.upstream
        asked = len(h.ha.subscriptions)
        for entities, generation in (
            ({"sensor.elsewhere"}, upstream.generation), ({"cover.made_up_gate", "sensor.elsewhere"}, upstream.generation),
            (set(), upstream.generation), ({"cover.made_up_gate"}, upstream.generation - 1),
        ):
            with pytest.raises(UpstreamError, match="unavailable"):
                await upstream.peek(frozenset(entities), generation)
        assert len(h.ha.subscriptions) == asked

        def context(valid: bool = True, restricted: bool = False) -> CardContext:
            none: frozenset[Any] = frozenset()
            return CardContext(upstream, upstream.generation, lambda: valid, none, {}, none, none, _restricted=restricted)

        assert (await context().peek(frozenset({"cover.made_up_gate"})))["cover.made_up_gate"][0] == "open"
        for ctx, entity in ((context(), "sensor.elsewhere"), (context(valid=False), "cover.made_up_gate"), (context(restricted=True), "cover.made_up_gate")):
            with pytest.raises(ValueError, match="unavailable"):
                await ctx.peek(frozenset({entity}))


@async_test
async def test_an_answer_that_never_comes_ends_in_time_and_leaves_nothing_open() -> None:
    import asyncio

    async with Harness(states={"cover.made_up_gate": "open"}, policy=HOUSE) as h:
        upstream = h.gateway.upstream
        before = h.ha.active_scopes()
        h.ha.hold_sub_events = True
        reading = asyncio.create_task(upstream.peek(frozenset({"cover.made_up_gate"}), upstream.generation))
        await h.clock.advance(6)
        with pytest.raises(UpstreamError, match="timeout"):
            await reading
        await settle()
        assert h.ha.active_scopes() == before and upstream._peeks == {} and upstream.available
