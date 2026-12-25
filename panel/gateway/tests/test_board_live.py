"""Messages with live values (D-04): from a display's request to what the Board's controller shows. All of it is made up."""

from __future__ import annotations

import asyncio
import importlib
import json
import random
import re
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient

from panel_gateway import board_actions as board
from panel_gateway import board_readings
from panel_gateway.board_frame import COLOR_TO_CHAR
from panel_gateway.card_http import PATH, mount_card_actions
from panel_gateway.lan_controls import LanControls
from tests import test_board_actions as base
from tests.harness import ORIGIN, async_test, of_type
from tests.test_board_actions import HELLO, OTHER, grid, saved
from tests.test_board_readings import HOUSE, RESOLVER, TEMPERATURE
from tests.test_board_readings import policy as room
from tests.test_connected import _item as item_of
from tests.test_device_controls import PLAYER, SHADE
from tests.test_lan_controls import FIRST, READER, LanHarness
from tests.test_room_details import COVER, LIGHT
from tests.test_room_details import SPEAKER as PLAYS
from tests.test_room_details import compiled as with_details
from tests.test_room_device_policy import FAN, LAMP, grant

REPO = Path(__file__).resolve().parents[3]
LAYOUTS: list[dict[str, Any]] = json.loads((REPO / "panel/client/tests/board-live.json").read_text())
SHED, GATE, SPEAKER = "sensor.made_up_shed", "cover.made_up_gate", "media_player.made_up"
FOREIGN = "sensor.not_on_any_display"
READINGS = board_readings.readings(HOUSE)


class Context(base.Context):
    def __init__(self) -> None:
        super().__init__()
        self.house: dict[str, tuple[str, Mapping[str, object]]] = {
            SHED: ("69.44", TEMPERATURE), GATE: ("open", {}), SPEAKER: ("playing", {"media_title": "A Song"}), FOREIGN: ("secret", {}),
        }
        self.peeked: list[frozenset[str]] = []
        self.away = False

    async def peek(self, entities: frozenset[str]) -> Mapping[str, tuple[str, Mapping[str, object]]]:
        self.peeked.append(entities)
        if self.away or not entities <= HOUSE.entity_ids:
            raise ValueError("unavailable")
        return {entity: self.house[entity] for entity in entities if entity in self.house}


def ask(ctx: Context, **body: Any) -> dict[str, Any]:
    return asyncio.run(board.handle(ctx, body, READINGS))


def refused(ctx: Context, code: str, **body: Any) -> None:
    with pytest.raises(ValueError) as error:
        ask(ctx, **body)
    assert str(error.value) == code and ctx.calls == []


def sent(ctx: Context, **body: Any) -> tuple[str, dict[str, Any]]:
    assert ask(ctx, **body) == {"status": "sent"}
    data = ctx.calls.pop()[3]
    assert not ctx.calls
    return data["command"], json.loads(data["payload"])


def rev(ctx: Context) -> str:
    return str(ask(ctx, op="read")["board"]["rev"])


def items(ctx: Context) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = ask(ctx, op="library", category="message", page=0, sort="new", creator="", stars="0")["items"]
    return rows


def item(ctx: Context) -> str:
    return str(items(ctx)[0]["item"])


def live(text: Any = "SHED [Shed temperature]", every: Any = 5) -> dict[str, Any]:
    return {"text": text, "every": every}


def pick(ctx: Context, key: Any = "", before: Any = "", after: Any = "") -> dict[str, Any]:
    return ask(ctx, op="readings", key=key, before=before, after=after)


SEND = {"op": "send", "frame": HELLO, "minutes": 30, "stay": False}
SAVE = {"op": "save", "frame": "NEW".ljust(132), "name": "New", "creator": "Ada", "category": "message", "rating": 4}


# --- what a display may ask ------------------------------------------------------------


def test_the_picker_shows_the_groups_and_then_one_with_its_values() -> None:
    ctx = Context()
    first = pick(ctx)["rows"]
    assert first == [(group, group, "") for group in dict.fromkeys(reading.group for reading in READINGS)] and ctx.peeked == []
    assert [name for _, name, _ in first[:3]] == ["Weather", "Climate", "Music"] and "Kitchen & Dining" in dict.fromkeys(row[1] for row in first)
    shed = pick(ctx, "Shed")
    # Its first key leads back and says where this is.
    assert shed == {"rows": [
        ("", "‹ All", "Shed"), ("[Shed temperature]", "Shed temperature", "69°F"), ("[Shed Night Light]", "Shed Night Light", "N/A"), ("[Gate]", "Gate", "Open"),
    ]}
    # Only what is listed was read, and no answer names a device of Home Assistant.
    assert ctx.peeked == [{SHED, GATE, "light.made_up_night"}]
    assert not any(entity in json.dumps([first, shed]) for entity in HOUSE.entity_ids)
    for wrong in ("shed", "rooms/shed", SHED, "Gate", "[Shed]", "[]", 7, None, ["Weather"], "x" * 2001):
        refused(ctx, "rejected", op="readings", key=wrong, before="", after="")
    for wrong in (7, None, ["a"], "x" * 2001):
        refused(ctx, "rejected", op="readings", key="[Gate]", before=wrong, after="")
        refused(ctx, "rejected", op="readings", key="[Gate]", before="", after=wrong)
    # A gateway without readings has an empty list and takes no name.
    assert asyncio.run(board.handle(ctx, {"op": "readings", "key": "", "before": "", "after": ""})) == {"rows": []}
    with pytest.raises(ValueError, match="rejected"):
        asyncio.run(board.handle(ctx, {**SEND, "rev": rev(ctx), "live": live("[Gate]")}))


@pytest.mark.parametrize(("text", "wanted"), [
    ("|", "[Gate]|"), ("now|", "now [Gate]|"), ("now |", "now [Gate]|"), ("now |5", "now [Gate]| 5"), ("a|, b", "a [Gate]|, b"), ("one\n|two", "one\n[Gate]| two"),
    ('("|', '("[Gate]|'), ("|[Shed] shut", "[Gate]| [Shed] shut"), ("[Sh|ed] shut", "[Shed] [Gate]| shut"), ("[Shed|] shut", "[Shed] [Gate]| shut"),
    ("[Shed]| shut", "[Shed] [Gate]| shut"), ("[Shed][|Shed]", "[Shed][Shed] [Gate]|"), ("[Shed] a|b [Shed]", "[Shed] a [Gate]| b [Shed]"), ("[\n|]", "[\n[Gate]|]"),
])
def test_a_reading_goes_in_at_the_cursor_between_words_and_never_inside_another(text: str, wanted: str) -> None:
    before, _, after = text.partition("|")
    answer = pick(Context(), "[Gate]", before, after)
    assert (f"{answer['before']}|{answer['after']}", answer["values"]) == (wanted, [("Gate", "OPEN")])


def test_a_reading_that_cannot_be_put_into_words_is_not_put_in_a_text() -> None:
    ctx = Context()
    ctx.house[SHED] = ("2031-01-06T12:00:00+00:00", {"device_class": "timestamp"})
    assert "[Shed temperature]" not in dict.fromkeys(row[0] for row in pick(ctx, "Shed")["rows"])
    refused(ctx, "unavailable", op="readings", key="[Shed temperature]", before="", after="")


# What a room shows of a device beside its state: the attributes the room reads, and one that has them all.
EXTRA: dict[str, tuple[str, dict[str, object], list[tuple[str, str]]]] = {
    "light.made_up": ("on", {"effect": "slow_glow", "effect_list": "None\nslow_glow"}, [("Lamp effect", "Slow glow")]),
    "fan.made_up": ("on", {"percentage": 0, "preset_mode": "Breeze", "preset_modes": "Breeze", "direction": "reverse"}, [
        ("Lamp speed", "0%"), ("Lamp mode", "Breeze"), ("Lamp direction", "Reverse"),
    ]),
    "cover.made_up": ("open", {"current_position": 40, "current_tilt_position": 0}, [("Lamp position", "40%"), ("Lamp tilt", "0%")]),
    "media_player.made_up": ("on", {"media_title": "A Song", "source": "Made_up 1", "source_list": "Made_up 1"}, [
        ("Lamp title", "A Song"), ("Lamp source", "Made up 1"),
    ]),
    "media_player.made_up_7": ("on", {"source": "7", "source_list": "7"}, [("Lamp source", "7")]),
}


@pytest.mark.parametrize("entity", EXTRA)
def test_what_only_some_devices_have_is_listed_for_those_that_report_it(entity: str, monkeypatch: pytest.MonkeyPatch) -> None:
    state, attributes, wanted = EXTRA[entity]
    policy = room(shed=[item_of("lamp", entity, "lights", [], "Lamp")])
    feature = next(feature for feature in policy.features.values() if getattr(feature, "entity", "") == entity)
    policy = replace(policy, features={**policy.features, feature.key: replace(feature, attributes=frozenset(attributes))})
    ctx, house = Context(), board_readings.readings(policy)

    async def peek(_entities: frozenset[str]) -> Mapping[str, tuple[str, Mapping[str, object]]]:
        return {entity: (state, attributes)}

    monkeypatch.setattr(ctx, "peek", peek)
    group = next(reading.group for reading in house if reading.entity == entity)

    def rows() -> list[tuple[str, str]]:
        listed = asyncio.run(board.handle(ctx, {"op": "readings", "key": group, "before": "", "after": ""}, house))["rows"]
        return [(name, value) for _, name, value in listed[2:]]

    assert rows() == wanted
    # The board's controller writes the same.
    for reading in house:
        if reading.entity == entity:
            place, value = board_readings.told(reading, {entity: (state, attributes)}) or ("", "")
            written = RESOLVER.resolve_template(place, lambda _, name=None: state if name is None else attributes.get(name))[0]
            assert written == value != "N/A"
    # Without the attribute there is no row for it. A message that has it already keeps it, for a device that is away.
    attributes = {key: value for key, value in attributes.items() if key in ("media_title", "current_position")}
    always = [name for name, _ in wanted if name in ("Lamp title", "Lamp position")]
    assert [name for name, _ in rows()] == always
    for name, _ in wanted:
        answer = asyncio.run(board.handle(ctx, {"op": "readings", "key": f"[{name}]", "before": "", "after": ""}, house))
        assert answer["before"] == f"[{name}]" and (name in always or answer["values"] == [(name, "N/A")])


def test_an_effect_is_listed_only_while_the_light_says_which() -> None:
    reading = board_readings.Reading("Lamp effect", "Shed", "light.made_up", "effect", "1")
    for effect, listed in (("slow_glow", True), ("None", True), (None, False)):
        states = {"light.made_up": ("on", {"effect_list": ["None", "slow_glow"], "effect": effect})}
        assert board_readings.offered(reading, states) is listed
    # A player that is off still has a source: it is chosen before there is one.
    source = board_readings.Reading("Lamp source", "Shed", "media_player.made_up", "source", "1")
    assert board_readings.offered(source, {"media_player.made_up": ("off", {"source_list": ["Made up 1"]})})


# --- sending and saving ----------------------------------------------------------------


def test_names_go_to_the_controller_as_placeholders_beside_the_previewed_cells() -> None:
    ctx = Context()
    command, payload = sent(ctx, **SEND, rev=rev(ctx), live=live("SHED [Shed temperature]\nGATE [Gate]"))
    assert command == "push_frame" and payload == {
        "frame": grid(HELLO), "ttl_minutes": 30, "should_expire": True, "own_time": True,
        "template": "SHED {sensor.made_up_shed|0°F}\nGATE {cover.made_up_gate}", "refresh_interval_minutes": 5,
    }
    assert ctx.peeked == [frozenset({SHED, GATE})]
    assert RESOLVER.resolve_template(payload["template"], lambda e, a=None: ctx.house[e][0])[0] == "SHED 69°F\nGATE open"
    # Without a time between, the values are filled in once, when it is sent.
    assert sent(ctx, **SEND, rev=rev(ctx), live=live(every=None))[1]["refresh_interval_minutes"] is None
    # A plain message is as before, whether or not the display knows of live values.
    plain = {"frame": grid(HELLO), "ttl_minutes": 30, "should_expire": True, "own_time": True}
    assert sent(ctx, **SEND, rev=rev(ctx)) == ("push_frame", plain)


@pytest.mark.parametrize("wrong", [
    live("PLAIN"), live("[Unknown]"), live("{sensor.made_up_shed}"), live(f"[{SHED}]"), live(""),
    live(every=0), live(every=61), live(every="5"), live(every=True), live(every=2.0),
    live(text=7), live("[Shed temperature]" + " " * 2000),
    {"text": "[Gate]"}, {**live(), "of": None}, {**live(), "template": "{sensor.made_up_shed}"}, "[Gate]", [], {}, 5, False, None,
])
def test_anything_else_in_a_live_part_is_refused(wrong: Any) -> None:
    ctx = Context()
    refused(ctx, "rejected", **SEND, rev=rev(ctx), live=wrong)
    refused(ctx, "rejected", **SAVE, live=wrong)


def test_what_is_typed_around_a_name_is_what_the_board_can_show_and_never_a_placeholder() -> None:
    ctx = Context()
    for text, wanted in (
        ("{sensor.made_up_shed} [Gate]", "SENSOR.MADE UP SHED {cover.made_up_gate}"), ("{[Gate]}", "{cover.made_up_gate}"), ("abc [gate] [Gate]", "ABC GATE {cover.made_up_gate}"),
        ("Café “ok”… \U0001f389[Gate]\r\n\n", 'CAFE "OK"... {cover.made_up_gate}'), ("{[Gate]|0}[Gate]", "{cover.made_up_gate} 0 {cover.made_up_gate}"),
        ("\n\n  Gate \t is   [Gate]  \n   now  ", "\n\nGATE IS {cover.made_up_gate}\nNOW"),
        ("[Gate]Gate", "{cover.made_up_gate}GATE"),
        ("\u00df\u200d[Gate]", "SS{cover.made_up_gate}"),
    ):
        assert sent(ctx, **SEND, rev=rev(ctx), live=live(text))[1]["template"] == wanted, text


def test_a_message_holds_twenty_readings_at_most() -> None:
    ctx = Context()
    many = tuple(board_readings.Reading(f"Gate {n}", "Garage", GATE, None, "cover") for n in range(21))
    for count in (20, 21):
        body = {**SEND, "rev": rev(ctx), "live": live("".join(f"[{reading.name}]" for reading in many[:count]))}
        if count == 20:
            asyncio.run(board.handle(ctx, body, many))
            assert json.loads(ctx.calls.pop()[3]["payload"])["template"] == "{cover.made_up_gate}" * 20
        else:
            with pytest.raises(ValueError, match="rejected"):
                asyncio.run(board.handle(ctx, body, many))


def test_a_request_that_only_reads_makes_no_other_display_wait_and_refuses_no_change() -> None:
    """Each of them can wait for Home Assistant, and somebody can send something meanwhile. `read` never waits."""
    assert board.for_home(HOUSE).SHARED == {"readings", "library", "ideas", "saved"}
    ctx = Context()
    answer = board.handle(ctx, {"op": "read"}, HOUSE)
    with pytest.raises(StopIteration):  # it is through in one go
        answer.send(None)


def test_only_these_requests_can_have_a_live_part() -> None:
    ctx = Context()
    refused(ctx, "rejected", op="send_saved", rev=rev(ctx), item=item(ctx), minutes=5, live=live())
    refused(ctx, "rejected", op="delete", item=item(ctx), live=live())


def test_a_board_that_changed_during_the_reading_is_a_conflict() -> None:
    ctx = Context()
    before, peek = rev(ctx), ctx.peek

    async def slow(entities: frozenset[str]) -> Mapping[str, tuple[str, Mapping[str, object]]]:
        ctx.published["current_source"] = "user"
        return await peek(entities)

    ctx.peek = slow  # type: ignore[method-assign]
    refused(ctx, "conflict", **SEND, rev=before, live=live())


def test_a_live_message_is_saved_and_known_again() -> None:
    ctx = Context()
    command, payload = sent(ctx, **SAVE, live=live("NOW [Gate]", 10))
    assert command == "save_frame" and (payload["template"], payload["refresh_interval_minutes"]) == ("NOW {cover.made_up_gate}", 10)
    assert "template" not in sent(ctx, **SAVE)[1]
    wanted = {**SAVE, "op": "saved"}
    assert ask(ctx, **wanted, live=live("NOW [Gate]", 10)) == {"saved": False}
    ctx.library = [saved("new", "New", "NEW".ljust(132), creator="Ada", rating=4, template="NOW {cover.made_up_gate}", refresh_interval_minutes=10)]
    assert ask(ctx, **wanted, live=live("NOW [Gate]", 10)) == {"saved": True}
    # Another text or time with the same cells is not that message yet.
    for other in (live("NOW [Gate]", 11), live("NOW [Gate]", None), live("NOW, [Gate]", 10)):
        assert ask(ctx, **wanted, live=other)["saved"] is False
    assert ask(ctx, **wanted, live=live("NOW   [Gate] ", 10))["saved"] is True  # the board shows no more than one space
    assert ask(ctx, **wanted)["saved"] is False  # its live values were to go
    assert ask(ctx, **wanted | {"frame": None})["saved"] is True
    # The original card keeps the words of a plain message too.
    for words in (None, "NEW"):
        ctx.library = [saved("new", "New", "NEW".ljust(132), creator="Ada", rating=4, template=words)]
        assert ask(ctx, **wanted)["saved"] is True and ask(ctx, **wanted, live=live())["saved"] is False


# --- saved messages --------------------------------------------------------------------

SAVED = f"Load {{{FOREIGN}}}% at {{{SHED}}}°F, {{{SPEAKER}.media_title}} {{{GATE}|open=UP}}"
OTHERS = board_readings.saved_places([SAVED], READINGS)
LOAD = next(name for name, place in OTHERS.items() if place == f"{{{FOREIGN}}}")


def saved_live(ctx: Context) -> str:
    ctx.library = [saved("id-live", "Live", template=SAVED, refresh_interval_minutes=15)]
    return item(ctx)


def test_a_saved_message_is_told_in_names_and_drawn_with_the_values_the_displays_have() -> None:
    ctx = Context()
    saved_live(ctx)
    ctx.peeked.clear()
    answer = items(ctx)[0]
    assert re.fullmatch(r"Other reading \d{3}", LOAD)
    # A placeholder that is not written as the picker writes it has a name that says so, and keeps its own form.
    assert answer["words"] == {"text": f"Load [{LOAD}]% at [Shed temperature as saved]°F, [Attic Speaker title] [Gate as saved]", "border": ""}
    assert answer["live"] == {
        "every": 15,
        "values": [(LOAD, "???"), ("Shed temperature as saved", "69.44"), ("Attic Speaker title", "A SONG"), ("Gate as saved", "UP")],
        "note": "New values when it is sent, then every 15 min. The board fills in ???, which cannot be read here.",
    }
    assert [row.strip() for row in re.findall(".{22}", answer["frame"]) if row.strip()] == ["LOAD ???% AT 69.44°F,", "A SONG UP"]
    assert ctx.peeked == [frozenset({SHED, SPEAKER, GATE})]
    assert not any(secret in json.dumps(answer) for secret in ("secret", "sensor.", "made_up"))
    # Home Assistant away: no value, and still the message.
    ctx.away = True
    away = items(ctx)[0]
    # How a reading is written now is not known then, so none is taken for the picker's.
    assert away["words"]["text"] == answer["words"]["text"].replace("title]", "title as saved]")
    assert {value for _, value in away["live"]["values"]} == {"???"} and "LOAD ???% AT ???°F," in away["frame"]
    # Every name it has then is known when it is saved again.
    for text in (away["words"]["text"], answer["words"]["text"]):
        ctx.away = False
        assert sent(ctx, **SAVE, live=live(text))[1]["template"].startswith(f"LOAD {{{FOREIGN}}}% AT {{{SHED}}}°F")


def test_a_message_from_the_panel_opens_with_the_names_of_the_picker() -> None:
    ctx = Context()
    ctx.library = [
        saved("id-a", "A", "b" * 22 + " " * 110, template="SHED {sensor.made_up_shed|0°F}", refresh_interval_minutes=None),
        saved("id-b", "B", template="PLAIN"),
    ]
    first, second = sorted(items(ctx), key=lambda row: str(row["name"]))
    assert first["words"] == {"text": "SHED [Shed temperature]", "border": "b"}
    assert first["live"] == {"every": None, "values": [("Shed temperature", "69°F")], "note": "Live values are filled in when it is sent."}
    ctx.library[0]["characters"] = grid("b" + "c" * 21 + " " * 110)
    assert next(row for row in items(ctx) if row["name"] == "A")["words"]["border"] == ""  # colors, but no border
    assert first["frame"][:23] == "b" * 23 and "SHED 69°F" in first["frame"] and second["live"] is None and second["frame"] == HELLO
    # One that is made elsewhere in the library does not change what a name means here.
    before = board_readings.saved_places([SAVED], READINGS)
    after = board_readings.saved_places(["{sensor.a}", SAVED, "{sensor.zz|1}"], READINGS)
    assert before.items() <= after.items() and len(set(after)) == len(before) + 2


def test_an_attribute_that_no_card_shows_is_not_told_either() -> None:
    ctx = Context()
    ctx.house[SPEAKER] = ("playing", {"media_title": "A Song", "source": "secret"})
    ctx.library = [saved("id-live", "Live", template=f"{{{SPEAKER}.media_title}} {{{SPEAKER}.source}}")]
    row = items(ctx)[0]
    assert re.fullmatch(r"\[Attic Speaker title\] \[Other reading \d{3}\]", row["words"]["text"])
    assert [value for _, value in row["live"]["values"]] == ["A SONG", "???"] and "secret" not in json.dumps(row).casefold()


def test_two_ways_to_write_one_reading_have_two_names() -> None:
    names = board_readings.saved_places([f"{{{SHED}}} {{{SHED}|2}} {{{SHED}|1 F}}"], READINGS)
    assert len(names) == 3 and set(names.values()) == {f"{{{SHED}}}", f"{{{SHED}|2}}", f"{{{SHED}|1 F}}"}
    assert not set(names) & {reading.name for reading in READINGS}


def test_a_device_on_two_cards_has_the_name_of_the_first() -> None:
    ctx = Context()
    ctx.library = [saved("id-live", "Live", template="{cover.made_up_gate}")]
    twice = (READINGS[0], *(board_readings.Reading(name, "Garage", GATE, None, "cover") for name in ("Big gate", "Gate by the shed")))
    body = {"op": "library", "category": "message", "page": 0, "sort": "new", "creator": "", "stars": "0"}
    assert asyncio.run(board.handle(ctx, body, twice))["items"][0]["words"]["text"] == "[Big gate]"


def test_a_saved_message_is_sent_whatever_it_holds() -> None:
    ctx = Context()
    ctx.away = True
    token = saved_live(ctx)
    ctx.peeked.clear()
    assert sent(ctx, op="send_saved", rev=rev(ctx), item=token, minutes=5) == (
        "push_library_frame", {"frame_id": "id-live", "ttl_minutes": 5, "own_time": True})
    assert ctx.peeked == []
    # Also one whose saved picture cannot be drawn: the controller draws it from its text.
    unknown = grid(HELLO)
    unknown[0][0] = 43
    ctx.library = [saved("id-live", "Live", characters=unknown, template=SAVED)]
    assert sent(ctx, op="send_saved", rev=rev(ctx), item=item(ctx), minutes=5)[0] == "push_library_frame"


def test_a_saved_message_is_told_as_the_text_and_border_that_draw_it_again() -> None:
    """``board-text.test.ts`` draws the same frames from the same text."""
    for case in json.loads((REPO / "panel/client/tests/board-words.json").read_text()):
        assert board_readings.frame_text("".join(case["rows"])) == {"text": case["text"], "border": case["border"]}
    ctx = Context()
    framed = "c" * 22 + ("c" + "MADE UP".center(20) + "c") * 4 + "c" * 22
    ctx.library = [saved("id-a", "A", framed), saved("id-b", "B", framed, category="art")]
    page = {"op": "library", "page": 0, "sort": "new", "creator": "", "stars": "0"}
    assert [ask(ctx, **page, category=kind)["items"][0]["words"] for kind in ("message", "art")] == [{"text": "\n".join(["MADE UP"] * 4), "border": "c"}, None]
    # Colors that are no whole border need the drawing editor, and a picture that cannot be drawn has no words.
    for at, cell in ((30, "a"), (0, "a"), (131, " "), (43, " "), (25, "A")):
        assert (board_readings.frame_text(framed[:at] + cell + framed[at + 1:]) is None) is (at != 25)
    assert board_readings.frame_text(" " * 60 + "e" + " " * 71) is None and board_readings.frame_text(None) is None


def test_changing_a_saved_message_keeps_every_placeholder_it_had() -> None:
    ctx = Context()
    token = saved_live(ctx)
    edit = {"op": "edit", "item": token, "frame": OTHER, "name": "Live", "creator": "Someone", "rating": 3}
    text = f"{items(ctx)[0]['words']['text']} [Attic temperature]"
    ctx.house["climate.made_up"] = ("heat", {"current_temperature": 61})
    command, payload = sent(ctx, **edit, live=live(text, None))
    assert command == "update_frame" and payload == {
        "frame_id": "id-live", "name": "Live", "rating": 3, "frame": grid(OTHER), "refresh_interval_minutes": None,
        "template": SAVED.replace("Load", "LOAD").replace("at", "AT", 1) + " {climate.made_up.current_temperature|1°}",
    }
    # As a new message too, and only while a message has it: its name never becomes words on the board.
    assert FOREIGN in sent(ctx, **SAVE, live=live(text))[1]["template"]
    ctx.library[0]["template"] = "OTHER"
    refused(ctx, "conflict", **SEND, rev=rev(ctx), live=live(text))
    refused(ctx, "conflict", **SEND, rev=rev(ctx), live=live("[Gate] [Gate as saved]"))
    assert sent(ctx, **SEND, rev=rev(ctx), live=live("[Gate]"))[1]["template"] == "{cover.made_up_gate}"


SKY = "weather.made_up"
UNITS = "[Weather temperature] [Shed temperature]"
WITH_UNITS = f"{{{SKY}.temperature|1°F}} {{{SHED}|0°F}}"
IN_HOUSE = {**Context().house, SKY: ("sunny", {"temperature": 41.27, "temperature_unit": "°F"})}
# A weather report that is away has lost its units. A sensor that is away still has its unit, until Home Assistant has no such sensor.
AWAY = (
    {**IN_HOUSE, SKY: ("unavailable", {}), SHED: ("unavailable", TEMPERATURE)}, {**IN_HOUSE, SKY: ("unknown", {})},
    {key: value for key, value in IN_HOUSE.items() if key != SKY}, {key: value for key, value in IN_HOUSE.items() if key != SHED},
)
PAGE = {"op": "library", "category": "message", "page": 0, "sort": "new", "creator": "", "stars": "0"}


@pytest.mark.parametrize("away", AWAY)
def test_a_value_that_was_never_read_here_is_not_written_without_its_unit(away: dict[str, tuple[str, Mapping[str, object]]]) -> None:
    ctx = Context()
    ctx.house = away
    for body in ({**SEND, "rev": rev(ctx)}, SAVE, {**SAVE, "op": "saved"}):
        refused(ctx, "unavailable", **body, live=live(UNITS))
    # What says how it is written without its entity can be saved all the same.
    ctx.house = {}
    assert sent(ctx, **SAVE, live=live("[Gate] [Attic temperature] [Weather humidity]"))[1]["template"] == (
        "{cover.made_up_gate} {climate.made_up.current_temperature|1°} {weather.made_up.humidity|0%}")
    # In a saved message it has a name of its own while its entity is away, and keeps its form.
    ctx.house = away
    ctx.library = [saved("id-live", "Live", template=WITH_UNITS, refresh_interval_minutes=5)]
    row = items(ctx)[0]
    assert " as saved]" in row["words"]["text"]
    edit = {"op": "edit", "item": row["item"], "frame": OTHER, "name": "Live", "creator": "Someone", "rating": 3}
    assert sent(ctx, **edit, live=live(row["words"]["text"]))[1]["template"] == WITH_UNITS


@pytest.mark.parametrize("away", AWAY)
@pytest.mark.parametrize("first", ["the picker", "the library", "a message"])
def test_a_value_that_was_read_here_keeps_its_unit_while_its_entity_is_away(first: str, away: dict[str, tuple[str, Mapping[str, object]]]) -> None:
    ctx = Context()
    ctx.house = IN_HOUSE
    house = board.for_home(HOUSE)

    def ask(**body: Any) -> dict[str, Any]:
        answer: dict[str, Any] = asyncio.run(house.handle(ctx, body))
        return answer

    def template() -> str:
        ask(**SEND, rev=rev(ctx), live=live(UNITS))
        return str(json.loads(ctx.calls.pop()[3]["payload"])["template"])

    if first == "the picker":
        for key in ("Weather", "[Shed temperature]"):
            ask(op="readings", key=key, before="", after="")
    elif first == "a message":
        assert template() == WITH_UNITS
    ctx.library = [saved("new", "New", "NEW".ljust(132), creator="Ada", rating=4, template=WITH_UNITS, refresh_interval_minutes=5)]
    if first == "the library":
        ask(**PAGE)
    ctx.house = away
    assert template() == WITH_UNITS
    assert ask(**{**SAVE, "op": "saved"}, live=live(UNITS)) == {"saved": True}
    # Its name is that of the picker still. One that Home Assistant does not have cannot be told now and goes by what is saved.
    assert ask(**PAGE)["items"][0]["words"]["text"].count(" as saved]") == len(IN_HOUSE) - len(away)
    # Another display is told the same, another gateway is not, and what the entity says next counts again.
    with pytest.raises(ValueError, match="unavailable"):
        asyncio.run(board.for_home(HOUSE).handle(ctx, {**SAVE, "live": live(UNITS)}))
    ctx.house = {**IN_HOUSE, SKY: ("sunny", {"temperature": 5.1, "temperature_unit": "°C"})}
    assert template() == WITH_UNITS.replace("1°F", "1°C")


def test_live_values_can_be_taken_out_of_a_saved_message() -> None:
    ctx = Context()
    edit = {"op": "edit", "item": saved_live(ctx), "frame": OTHER, "name": "Live", "creator": "Someone", "rating": 3}
    cleared = {"template": None, "refresh_interval_minutes": None}
    assert sent(ctx, **edit)[1] == {"frame_id": "id-live", "name": "Live", "rating": 3, "frame": grid(OTHER), **cleared}
    # A name, a creator or a rating changes nothing of them.
    assert sent(ctx, **edit | {"frame": None})[1] == {"frame_id": "id-live", "name": "Live", "rating": 3}
    # The original card keeps the words of a plain message too, and would open the old ones.
    ctx.library = [saved("id-plain", "Plain", template="OLD WORDS")]
    plain = {**edit, "item": item(ctx)}
    assert sent(ctx, **plain)[1].items() >= cleared.items()
    ctx.library = [saved("id-plain", "Plain", template="{Not a reading}")]
    assert ask(ctx, op="library", category="message", page=0, sort="new", creator="", stars="0")["items"][0]["live"] is None


# --- through the endpoint --------------------------------------------------------------


class Rig(LanHarness):
    def __init__(self, result: LanControls | None = None) -> None:
        super().__init__(result)
        self.ha.states[board.CONFIGURATION] = "ok"
        mount_card_actions(self.app, self.gateway, {"board": board.for_home(self.config.policy)})


@async_test
async def test_a_control_display_reads_a_room_and_sends_its_value_and_a_viewer_gets_nothing() -> None:
    async with Rig() as r:
        epochs = {}
        for address in (FIRST, READER):
            client = await r.display(address, view="home")
            epochs[address] = of_type(client.drain(), "snapshot")[-1]["epoch"]
        def step(key: str) -> dict[str, Any]:
            return {"op": "readings", "key": key, "before": "", "after": ""}

        answer = await post(r, epochs[FIRST], FIRST, **step(""))
        groups = [key for key, *_ in answer.json()["rows"]]
        assert answer.status_code == 200 and groups
        rows = {}
        for group in groups:
            rows[group] = (await post(r, epochs[FIRST], FIRST, **step(group))).json()["rows"]
        names = {reading.entity: reading for reading in board_readings.readings(r.config.policy) if reading.attribute is None}
        assert {LAMP, FAN} <= names.keys()
        lamp = names[LAMP].name
        assert [f"[{lamp}]", lamp, r.ha.states[LAMP].capitalize()] in rows[names[LAMP].group]
        put = await post(r, epochs[FIRST], FIRST, **step(f"[{lamp}]"))
        assert put.json() == {"before": f"[{lamp}]", "after": "", "values": [[lamp, r.ha.states[LAMP].upper()]]}
        for body in (step(""), step(f"[{lamp}]"), {"op": "read"}):
            refusal = await post(r, epochs[READER], READER, **body)
            assert refusal.status_code == 403 and refusal.content == b""
        assert not r.ha.service_calls


@async_test
async def test_the_picker_has_what_the_rooms_show_when_their_details_are_on() -> None:
    async with Rig(with_details(level_grants=[grant(LAMP), grant(FAN)])) as r:
        found = r.ha.attributes
        found[LAMP] = {**LIGHT, "supported_features": 4, "effect": "slow_glow", "effect_list": ["None", "slow_glow"]}
        found[SHADE] = COVER
        found[FAN] = {"percentage": 33, "supported_features": 12, "preset_mode": "Breeze", "preset_modes": ["Breeze"], "direction": "reverse"}
        found[PLAYER] = {**PLAYS, "source": "Made up", "source_list": ["Made up"]}
        r.ha.states.update({LAMP: "on", SHADE: "open", FAN: "on", PLAYER: "playing"})
        client = await r.display(FIRST, view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        for entity, wanted in {
            LAMP: {"effect": "Slow glow"}, SHADE: {"current_position": "40%", "current_tilt_position": "0%"}, PLAYER: {"source": "Made up"},
            FAN: {"percentage": "33%", "preset_mode": "Breeze", "direction": "Reverse"},
        }.items():
            names = {reading.attribute: reading for reading in board_readings.readings(r.config.policy) if reading.entity == entity}
            answer = await post(r, epoch, FIRST, op="readings", key=names[next(iter(wanted))].group, before="", after="")
            rows = {name: value for _, name, value in answer.json()["rows"]}
            assert {attribute: rows.get(names[attribute].name) for attribute in wanted} == wanted, entity
        # A light without effects has no row for one.
        lamp = {reading.attribute: reading for reading in board_readings.readings(r.config.policy) if reading.entity == LAMP}
        for plain in (LIGHT, {**LIGHT, "effect": None, "effect_list": []}):
            found[LAMP] = plain
            answer = await post(r, epoch, FIRST, op="readings", key=lamp["effect"].group, before="", after="")
            listed = [name for _, name, _ in answer.json()["rows"]]
            assert lamp[None].name in listed and lamp["effect"].name not in listed


async def post(r: Rig, epoch: int, address: str, **body: Any) -> Any:
    async with AsyncClient(transport=ASGITransport(app=r.app), base_url=ORIGIN) as client:
        return await client.post(PATH, content=json.dumps({"name": "board", "body": body}), headers={
            "origin": ORIGIN, "sec-fetch-site": "same-origin", "content-type": "application/json",
            "x-panel-epoch": str(epoch), "x-forwarded-for": address,
        })


# --- the display's layout is the controller's ------------------------------------------


def controller() -> Any:
    """The encoding of the AppDaemon apps, without their packages staying on the path."""
    path = str(REPO / "appdaemon")
    sys.path.insert(0, path)
    try:
        return importlib.import_module("providers.vestaboard.character_encoding")
    finally:
        sys.path.remove(path)


@pytest.mark.parametrize("case", LAYOUTS, ids=[case["about"] for case in LAYOUTS])
def test_the_controller_lays_a_live_message_out_as_the_display_did(case: dict[str, Any]) -> None:
    """``board-text.test.ts`` proves the same cells for the display."""
    places = {name: f"{{sensor.made_up_{at}}}" for at, name in enumerate(case["values"])}
    states = {}
    for name, (raw, tiles) in case["values"].items():
        assert f"[{name}]" in case["text"]
        assert board_readings.tiles(raw) == tiles  # what the display lays out
        states[places[name][1:-1]] = "???" if raw is None else raw
    # Through the step that cuts the values of a long text too.
    text = RESOLVER.resolve_template(board_readings.template(case["text"], places), states.get)[0]
    assert layout(text, case["border"]) == grid("".join(case["rows"]))


def test_the_controller_cuts_the_values_of_a_board_that_is_full_to_the_last_cell() -> None:
    """So the display does not offer one (``over`` in ``board-text.test.ts``)."""
    def written(first: int) -> str:
        text = "x" * first + "\n" + ("x" * 21 + "\n") * 4 + "y" * 17 + "     [Gate]"
        return str(RESOLVER.resolve_template(board_readings.template(text, {"Gate": "{cover.made_up_gate}"}), lambda _: "open")[0])

    assert [(len(written(first)), written(first)[-6:]) for first in (21, 22)] == [(132, "Y open"), (132, "YY ope")]


def layout(text: str, border: str) -> Any:
    color = {char: code for code, char in COLOR_TO_CHAR.items()}.get(border)
    return controller().text_to_grid(text, justify="center", align="center", border=color)


def test_the_library_draws_a_saved_message_as_the_controller_does() -> None:
    pick = random.Random(7)
    words = ["a", "Load", "69.4°F", "???", "é", "{", "x" * 19, "x" * 21, "x" * 25, "\n", "\n\n", " ", "  ", "\u00a0", "ß", "\ufb06", "*", "\t"]
    for _ in range(400):
        text = "".join(pick.choice(words) + pick.choice(["", " "]) for _ in range(pick.randrange(0, 14)))
        for border in ("", "c"):
            assert grid(board_readings.drawn(text, border)) == layout(text, border), repr(text)


def test_the_library_draws_a_saved_message_with_the_values_the_controller_leaves() -> None:
    ctx, cut = Context(), 0
    pick = random.Random(11)
    words = ["INSIDE", "x" * 9, " " * 9, "\n", " ", f"{{{SHED}}}", f"{{{GATE}|open=Open for now}}", f"{{{SPEAKER}.media_title}}"]
    for _ in range(300):
        template = f"{{{SHED}}}" + "".join(pick.choice(words) for _ in range(pick.randrange(20, 60)))
        ctx.library = [saved("id-long", "Long", template=template)]
        text, _values = RESOLVER.resolve_template(template, lambda entity, name=None: ctx.house[entity][1][name] if name else ctx.house[entity][0])
        cut += "69.44" not in text
        assert grid(items(ctx)[0]["frame"]) == layout(text, ""), repr(template)
    assert 60 < cut < 240
    # Opened, it has the whole values, and sent from there the board has them too.
    ctx.library = [saved("id-long", "Long", template="\n".join(["INSIDE".ljust(22) + f"{{{SHED}}}"] * 5 + ["GATE".ljust(22) + f"{{{GATE}}}"]))]
    opened = items(ctx)[0]
    assert not re.search("69|OPEN", opened["frame"]) and dict(opened["live"]["values"]) == {"Shed temperature as saved": "69.44", "Gate": "OPEN"}
    again = sent(ctx, **SEND, rev=rev(ctx), live=live(opened["words"]["text"]))[1]["template"]
    assert again == "\n".join([f"INSIDE {{{SHED}}}"] * 5 + [f"GATE {{{GATE}}}"])
