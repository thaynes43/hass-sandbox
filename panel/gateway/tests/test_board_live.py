"""Messages with live values (D-04): from a display's request to what the Board's controller shows. All of it is made up."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient

from panel_gateway import board_actions as board
from panel_gateway import board_readings
from panel_gateway.board_frame import COLOR_TO_CHAR
from panel_gateway.card_http import PATH, mount_card_actions
from tests import test_board_actions as base
from tests.harness import ORIGIN, async_test, of_type
from tests.test_board_actions import HELLO, OTHER, grid, saved
from tests.test_board_readings import HOUSE, RESOLVER, TEMPERATURE
from tests.test_lan_controls import FIRST, READER, LanHarness
from tests.test_room_device_policy import FAN, LAMP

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


def item(ctx: Context) -> str:
    return str(ask(ctx, op="library", category="message", page=0, sort="new", creator="", stars="0")["items"][0]["item"])


def live(text: Any = "SHED [Shed temperature]", every: Any = 5, of: Any = None) -> dict[str, Any]:
    return {"text": text, "every": every, "of": of}


SEND = {"op": "send", "frame": HELLO, "minutes": 30, "stay": False}
SAVE = {"op": "save", "frame": "NEW".ljust(132), "name": "New", "creator": "Ada", "category": "message", "rating": 4}


# --- what a display may ask ------------------------------------------------------------


def test_the_picker_lists_the_groups_and_then_one_with_its_values() -> None:
    ctx = Context()
    first = ask(ctx, op="readings", group="")
    assert first == {"groups": list(dict.fromkeys(reading.group for reading in READINGS)), "rows": []} and ctx.peeked == []
    assert first["groups"][:3] == ["Weather", "Climate", "Music"] and "Kitchen & Dining" in first["groups"]
    shed = ask(ctx, op="readings", group="Shed")
    assert shed == {**first, "rows": [("Shed temperature", "69°F"), ("Shed Night Light", "N/A"), ("Gate", "open")]}
    # Only what is listed was read, and no answer names a device of Home Assistant.
    assert ctx.peeked == [{SHED, GATE, "light.made_up_night"}]
    assert not any(entity in json.dumps([first, shed]) for entity in HOUSE.entity_ids)
    for wrong in ("shed", "rooms/shed", SHED, 7, None, ["Weather"]):
        refused(ctx, "rejected", op="readings", group=wrong)
    # A gateway without readings has an empty list and takes no name.
    assert asyncio.run(board.handle(ctx, {"op": "readings", "group": ""})) == {"groups": [], "rows": []}
    with pytest.raises(ValueError, match="rejected"):
        asyncio.run(board.handle(ctx, {**SEND, "rev": rev(ctx), "live": live("[Gate]")}))


# --- sending and saving ----------------------------------------------------------------


def test_names_go_to_the_controller_as_placeholders_beside_the_previewed_cells() -> None:
    ctx = Context()
    command, payload = sent(ctx, **SEND, rev=rev(ctx), live=live("SHED [Shed temperature]\nGATE [Gate]"))
    assert command == "push_frame" and payload == {
        "frame": grid(HELLO), "ttl_minutes": 30, "should_expire": True,
        "template": "SHED {sensor.made_up_shed|0°F}\nGATE {cover.made_up_gate}", "refresh_interval_minutes": 5,
    }
    assert ctx.peeked == [frozenset({SHED, GATE})]
    assert RESOLVER.resolve_template(payload["template"], lambda e, a=None: ctx.house[e][0])[0] == "SHED 69°F\nGATE open"
    # Without a time between, the values are filled in once, when it is sent.
    assert sent(ctx, **SEND, rev=rev(ctx), live=live(every=None))[1]["refresh_interval_minutes"] is None
    # A plain message is as before, whether or not the display knows of live values.
    plain = {"frame": grid(HELLO), "ttl_minutes": 30, "should_expire": True}
    assert sent(ctx, **SEND, rev=rev(ctx)) == ("push_frame", plain) == sent(ctx, **SEND, rev=rev(ctx), live=None)


@pytest.mark.parametrize("wrong", [
    live("PLAIN"), live("[Unknown]"), live("[Shed temperature] {sensor.made_up_shed}"), live(f"[{SHED}]"), live("[Shed temperature] x"),
    live("[Shed temperature] abc"),  # these letters are colors in a frame, and in a text they are nothing
    live(every=0), live(every=61), live(every="5"), live(every=True), live(every=2.0), live(of="x"), live(of=7),
    live(text=7), live("[Shed temperature]" + " " * 2000), 
    {"text": "[Gate]", "every": 5}, {**live(), "template": "{sensor.made_up_shed}"}, "[Gate]", [], {}, 5, False,
])
def test_anything_else_in_a_live_part_is_refused(wrong: Any) -> None:
    ctx = Context()
    refused(ctx, "rejected", **SEND, rev=rev(ctx), live=wrong)
    refused(ctx, "rejected", **SAVE, live=wrong)


def test_a_message_holds_twenty_readings_at_most() -> None:
    ctx = Context()
    many = tuple(board_readings.Reading(f"Gate {n}", "garage", GATE, None, "cover") for n in range(21))
    for count in (20, 21):
        body = {**SEND, "rev": rev(ctx), "live": live("".join(f"[{reading.name}]" for reading in many[:count]))}
        if count == 20:
            asyncio.run(board.handle(ctx, body, many))
            assert json.loads(ctx.calls.pop()[3]["payload"])["template"] == "{cover.made_up_gate}" * 20
        else:
            with pytest.raises(ValueError, match="rejected"):
                asyncio.run(board.handle(ctx, body, many))


def test_only_these_requests_can_have_a_live_part() -> None:
    ctx = Context()
    refused(ctx, "rejected", op="send_saved", rev=rev(ctx), item=item(ctx), minutes=5, live=live())
    refused(ctx, "rejected", op="delete", item=item(ctx), live=None)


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
    assert "template" not in sent(ctx, **SAVE, live=None)[1]
    wanted = {**SAVE, "op": "saved"}
    assert ask(ctx, **wanted, live=live("NOW [Gate]", 10)) == {"saved": False, "item": None}
    ctx.library = [saved("new", "New", "NEW".ljust(132), creator="Ada", rating=4, template="NOW {cover.made_up_gate}", refresh_interval_minutes=10)]
    assert ask(ctx, **wanted, live=live("NOW [Gate]", 10)) == {"saved": True, "item": item(ctx)}
    # Another text or time with the same cells is not that message yet.
    for other in (live("NOW [Gate]", 11), live("NOW [Gate]", None), live("NOW  [Gate]", 10), None):
        assert ask(ctx, **wanted, live=other)["saved"] is False
    assert ask(ctx, **wanted | {"frame": None}, live=None)["saved"] is True
    ctx.library = [saved("new", "New", "NEW".ljust(132), creator="Ada", rating=4)]
    assert ask(ctx, **wanted, live=None)["saved"] is True and ask(ctx, **wanted, live=live())["saved"] is False


# --- saved messages --------------------------------------------------------------------

SAVED = f"Load {{{FOREIGN}}}% at {{{SHED}}}°F, {{{SPEAKER}.media_title}} {{{GATE}|open=UP}}"


def saved_live(ctx: Context) -> str:
    ctx.library = [saved("id-live", "Live", template=SAVED, refresh_interval_minutes=15)]
    return item(ctx)


def test_a_saved_message_is_told_in_names_and_only_in_values_the_displays_have() -> None:
    ctx = Context()
    answer = ask(ctx, op="value", item=saved_live(ctx))
    assert answer == {
        "text": "Load [Other reading]% at [Shed temperature]°F, [Attic Speaker title] [Gate]", "every": 15,
        "values": [("Other reading", None), ("Shed temperature", "69.44"), ("Attic Speaker title", "A Song"), ("Gate", "UP")],
    }
    assert ctx.peeked == [frozenset({SHED, SPEAKER, GATE})] and "secret" not in json.dumps(answer) and "sensor." not in json.dumps(answer)
    # Home Assistant away: no value, and still the message.
    ctx.away = True
    assert ask(ctx, op="value", item=item(ctx))["values"] == [(name, None) for name, _ in answer["values"]]
    refused(ctx, "conflict", op="value", item="0" * 24)


def test_a_device_on_two_cards_has_the_name_of_the_first() -> None:
    ctx = Context()
    ctx.library = [saved("id-live", "Live", template="{cover.made_up_gate}")]
    twice = (READINGS[0], *(board_readings.Reading(name, "garage", GATE, None, "cover") for name in ("Big gate", "Gate by the shed")))
    assert asyncio.run(board.handle(ctx, {"op": "value", "item": item(ctx)}, twice))["text"] == "[Big gate]"


def test_a_saved_message_is_sent_whatever_it_holds() -> None:
    ctx = Context()
    ctx.away = True
    assert sent(ctx, op="send_saved", rev=rev(ctx), item=saved_live(ctx), minutes=5) == ("push_library_frame", {"frame_id": "id-live", "ttl_minutes": 5})
    assert ctx.peeked == []


def test_changing_a_saved_message_keeps_every_placeholder_it_had() -> None:
    ctx = Context()
    token = saved_live(ctx)
    edit = {"op": "edit", "item": token, "frame": OTHER, "name": "Live", "creator": "Someone", "rating": 3}
    text = "LOAD [Other reading]% AT [Shed temperature]°F, [Attic Speaker title] [Gate] [Attic temperature]"
    ctx.house["climate.made_up"] = ("heat", {"current_temperature": 61})
    command, payload = sent(ctx, **edit, live=live(text, None, token))
    assert command == "update_frame" and payload == {
        "frame_id": "id-live", "name": "Live", "rating": 3, "frame": grid(OTHER), "refresh_interval_minutes": None,
        "template": SAVED.replace("Load", "LOAD").replace("at", "AT", 1) + " {climate.made_up.current_temperature|1°}",
    }
    # As a new message too, and only while the one it was copied from is still that one.
    assert FOREIGN in sent(ctx, **SAVE, live=live(text, 5, token))[1]["template"]
    ctx.library[0]["template"] = "OTHER"
    refused(ctx, "conflict", **SEND, rev=rev(ctx), live=live(text, 5, token))
    refused(ctx, "rejected", **SEND, rev=rev(ctx), live=live(text, 5))
    assert sent(ctx, **SEND, rev=rev(ctx), live=live("[Gate]", 5, token))[1]["template"] == "{cover.made_up_gate}"


def test_live_values_can_be_taken_out_of_a_saved_message() -> None:
    ctx = Context()
    edit = {"op": "edit", "item": saved_live(ctx), "frame": OTHER, "name": "Live", "creator": "Someone", "rating": 3}
    refused(ctx, "rejected", **edit)  # a display that does not know of them
    cleared = {"template": None, "refresh_interval_minutes": None}
    assert sent(ctx, **edit, live=None)[1] == {"frame_id": "id-live", "name": "Live", "rating": 3, "frame": grid(OTHER), **cleared}
    # A name, a creator or a rating changes nothing of them.
    assert sent(ctx, **edit | {"frame": None}, live=None)[1] == {"frame_id": "id-live", "name": "Live", "rating": 3}
    # The original card keeps the words of a plain message too, and would open the old ones.
    ctx.library = [saved("id-plain", "Plain", template="OLD WORDS")]
    plain = {**edit, "item": item(ctx)}
    assert sent(ctx, **plain)[1].items() >= cleared.items()
    ctx.library = [saved("id-plain", "Plain", template="{Not a reading}")]
    assert ask(ctx, op="library", category="message", page=0, sort="new", creator="", stars="0")["items"][0]["live"] is False


# --- through the endpoint --------------------------------------------------------------


class Rig(LanHarness):
    def __init__(self) -> None:
        super().__init__()
        self.ha.states[board.CONFIGURATION] = "ok"
        mount_card_actions(self.app, self.gateway, {"board": board.for_home(self.config.policy)})


@async_test
async def test_a_control_display_reads_a_room_and_sends_its_value_and_a_viewer_gets_nothing() -> None:
    async with Rig() as r:
        epochs = {}
        for address in (FIRST, READER):
            client = await r.display(address, view="home")
            epochs[address] = of_type(client.drain(), "snapshot")[-1]["epoch"]
        answer = await post(r, epochs[FIRST], FIRST, op="readings", group="")
        groups = answer.json()["groups"]
        assert answer.status_code == 200 and groups
        rows = {}
        for group in groups:
            rows[group] = (await post(r, epochs[FIRST], FIRST, op="readings", group=group)).json()["rows"]
        names = {reading.entity: reading for reading in board_readings.readings(r.config.policy) if reading.attribute is None}
        assert {LAMP, FAN} <= names.keys()
        assert [names[LAMP].name, r.ha.states[LAMP]] in rows[names[LAMP].group]
        for body in ({"op": "readings", "group": ""}, {"op": "value", "item": "0" * 24}, {"op": "read"}):
            refusal = await post(r, epochs[READER], READER, **body)
            assert refusal.status_code == 403 and refusal.content == b""
        assert not r.ha.service_calls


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
    text = case["live"]
    for name, value in case["values"].items():
        text = text.replace(f"[{name}]", "???" if value is None else value)
    color = {char: code for code, char in COLOR_TO_CHAR.items()}.get(case["border"])
    assert controller().text_to_grid(text, justify="center", align="center", border=color) == grid("".join(case["rows"]))
