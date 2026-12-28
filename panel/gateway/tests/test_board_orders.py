"""What people do at the Board while the other program keeps it: every request goes to the real one, with a made-up day."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import board_actions, board_orders
from panel_gateway.board_keeper import Keeper
from panel_gateway.clock import MonotonicClock
from tests.boardkeeper_lab import TOKEN, Boardkeeper
from tests.test_board_actions import ALL, HELLO, OTHER, saved
from tests.test_board_live import GATE, SHED
from tests.test_board_live import Context as LiveContext
from tests.test_board_readings import HOUSE

MESSAGE = "MADE UP"
QUESTION = {"frame": HELLO, "minutes": 30, "stay": False}


class Context(LiveContext):
    """AppDaemon and a house without anything real in them. What goes to the board program is noted as such."""

    went = 0

    def goes(self) -> None:
        self.went += 1


class Display:
    def __init__(self, lab: Boardkeeper) -> None:
        self.lab, self.ctx = lab, Context()
        self.keeper = Keeper(lab.url, lambda: TOKEN, MonotonicClock(), lambda: None, wall=lambda: lab.now)
        self.handle = board_orders.for_home(HOUSE, self.keeper).handle

    def ask(self, op: str, **body: Any) -> dict[str, Any]:
        answer: dict[str, Any] = asyncio.run(self.handle(self.ctx, {"op": op, **body}))
        assert self.ctx.calls == [], "something went to the board of AppDaemon"
        return answer

    def said(self, op: str, **body: Any) -> str:
        """What it says of something that was done."""
        answer = self.ask(op, **body)
        assert answer.keys() == {"status", "said"} and answer["status"] == "sent" and self.ctx.went
        self.ctx.went = 0
        return str(answer["said"])

    def no(self, op: str, **body: Any) -> str:
        """Why it was not done: a code, or the words of the board."""
        try:
            answer = self.ask(op, **body)
        except ValueError as error:
            return str(error)
        assert answer.keys() == {"status", "said", "no"} and answer["status"] == "refused" and answer["no"] is True
        return str(answer["said"])

    def send(self, frame: str = HELLO, **more: Any) -> str:
        return self.said("send", **{"rev": self.rev, "frame": frame, "minutes": 30, "stay": False, **more})

    @property
    def rev(self) -> str:
        return str(self.ask("read")["board"]["rev"])

    @property
    def plan(self) -> dict[str, Any]:
        """The queue on the screen."""
        self.ask("read")
        model: dict[str, Any] = {"board": {}}
        self.keeper.overlay(model, "board", None)
        plan: dict[str, Any] = model["board"]["boardStatus"]["plan"]
        return plan

    def key(self, text: str, row: str | None = None) -> str | None:
        """What a key sends, with *row* chosen."""
        plan = self.plan
        if row is None:
            does: str | None = next(does for name, _, does in (*plan["keys"], *plan["all"]) if name == text)
            return does
        place = [name for name, _, _ in plan["all"]].index(text)
        does = next(one["does"][place] for one in plan["rows"] if one["name"] == row)
        return does

    def tap(self, text: str, row: str | None = None) -> str:
        return self.said("plan", do=self.key(text, row))

    def auto(self, name: str) -> dict[str, Any]:
        return next(row for row in self.ask("read")["autos"] if row["name"] == name)

    def set(self, name: str, **changes: Any) -> str:
        auto = self.auto(name)
        said = self.said("settings", auto=auto["auto"], rev=auto["rev"], set=changes)
        now = self.auto(name)["settings"]
        assert {key: now[key] for key in changes} == changes, "the form would say that nothing has changed"
        return said


@pytest.fixture
def display(tmp_path: Path) -> Iterator[Display]:
    lab = Boardkeeper(tmp_path)
    yield Display(lab)
    lab.close()


# What it reads.


def test_a_reading_has_the_board_of_the_other_program_and_the_library_of_appdaemon(display: Display) -> None:
    read = display.ask("read")
    assert read.keys() == {"board", "library", "creators", "art", "ai", "autos", "stay", "after", "grants"}
    board = read["board"]
    assert board["frame"] == display.keeper.board.frame and board["frame"] != OTHER  # type: ignore[union-attr]
    assert (board["manual"], board["sleeping"], board["warn"], board["waits"]) == (False, False, "", "")
    assert read["library"] == {"message": 1, "art": 1} and read["creators"] == ["Ada", "Someone", "Guest"]
    assert read["grants"] == ["send", "library", "schedule"]
    assert board["source"] == display.auto("School day")["auto"]
    display.send()
    assert display.ask("read")["board"].items() >= {"source": "manual", "manual": True, "frame": HELLO}.items()
    page = display.ask("library", category="message", page=0, **ALL)
    assert [item["name"] for item in page["items"]] == ["First"]


def test_without_appdaemon_the_board_still_works(display: Display) -> None:
    display.ctx.states.clear()
    read = display.ask("read")
    assert read["grants"] == ["send", "schedule"] and read["library"] is None and "off" in read["ai"]
    assert display.send() == "It is on the board now."
    display.ctx.states[board_actions.CONFIGURATION] = "ok"
    # The old controller is gone after the change. Its app for the library need not know what hangs there.
    display.ctx.published.update(current_source="none", sleeping=None)
    assert display.ask("read")["library"] == {"message": 1, "art": 1}
    token = display.ask("library", category="message", page=0, **ALL)["items"][0]["item"]
    asyncio.run(display.handle(display.ctx, {"op": "delete", "item": token}))
    assert json.loads(display.ctx.calls.pop()[3]["payload"]) == {"frame_id": "id-one"}


def test_without_the_other_program_nobody_pretends_to_know(display: Display) -> None:
    rev = display.rev
    display.lab.close()
    assert display.no("read") == display.no("send", **{**QUESTION, "rev": rev}) == "unavailable"
    # What it holds of the library does not depend on it.
    assert display.ask("library", category="message", page=0, **ALL)["items"]


@pytest.mark.parametrize("body", [
    {"op": "read", "more": 1}, {"op": "plan"}, {"op": "plan", "do": None}, {"op": "plan", "do": "clear"}, {"op": "plan", "do": "remove"}, {"op": "plan", "do": "remove school 2026"},
    {"op": "plan", "do": "school " + "a" * 24}, {"op": "plan", "do": "earlier " + "a" * 24}, {"op": "plan", "do": "look " + "a" * 24 + "\n"}, {"op": "plan", "do": "look " + "a" * 24, "card": "x"},
    *({"op": "send", **QUESTION, **odd} for odd in ({"minutes": 0}, {"minutes": 1441}, {"stay": 1}, {"wait": "yes"}, {"frame": " " * 132}, {"frame": "x"}, {"rev": 7})),
    {"op": "toggle", "auto": "quiet", "rev": "R", "on": 1}, {"op": "toggle", "auto": 7, "rev": "R", "on": True}, {"op": "settings", "auto": "quiet", "rev": "R", "set": {}},
    {"op": "settings", "auto": "quiet", "rev": "R", "set": {"on": False}}, {"op": "settings", "auto": "quiet", "rev": "R", "set": {"from": "7:00"}}, {"op": "settings", "auto": "quiet", "rev": "R", "set": [1]},
])
def test_only_what_makes_sense_is_asked(display: Display, body: dict[str, Any]) -> None:
    read = display.ask("read")
    if "rev" in body or body["op"] == "send":
        body = {"rev": read["autos"][0]["rev"] if body.get("rev") == "R" else read["board"]["rev"], **{key: value for key, value in body.items() if value != "R"}}
    assert display.no(**body) == "rejected"
    assert display.lab.shown == "School day" and not display.ctx.went


@pytest.mark.parametrize("op", ["message", "art", "art_clear"])
def test_nothing_can_reach_the_board_beside_the_other_program(display: Display, op: str) -> None:
    assert display.no(op, rev=display.rev, art=None, subject="x") == "unavailable"


# What people send.


def test_a_message_is_there_at_once_and_what_it_covers_comes_back(display: Display) -> None:
    assert display.send() == "It is on the board now."
    assert display.lab.shown == MESSAGE and "School day" in display.lab.interrupted
    status = display.plan
    assert status["why"] == "Somebody sent it" and (status["rows"][0]["name"], status["rows"][0]["note"]) == ("Weather", "Goes on · 8:01 AM")
    display.lab.go(31)
    assert display.lab.shown != MESSAGE


def test_a_message_can_wait_until_the_board_is_free(display: Display) -> None:
    assert display.send(wait=True) == "It shows at 8:00 AM."
    assert display.lab.shown == "School day" and display.lab.line == [MESSAGE]
    assert any(row["name"] == MESSAGE and row["note"].startswith("Waits · ") for row in display.plan["rows"])


def test_a_message_behind_a_reminder_says_when_it_shows(display: Display) -> None:
    display.lab.go(display.lab.now.replace(hour=15, minute=31))
    assert display.lab.shown == "Chess club"
    assert display.send() == "It shows at 3:35 PM."


def test_at_night_a_message_says_when_it_shows(display: Display) -> None:
    display.lab.go(display.lab.now.replace(hour=22, minute=1))
    assert display.ask("read")["board"].items() >= {"sleeping": True, "warn": "The board is asleep. It will not change until it wakes."}.items()
    assert display.send() == "The board sleeps. It shows at Tue 6:00 AM."
    assert display.send(OTHER, wait=True) == "The board sleeps. It shows at Tue 6:30 AM."


@pytest.mark.parametrize(("minutes", "stay", "wanted"), [(5, False, 5), (720, False, 720), (721, False, None), (1440, False, None), (5, True, None)])
def test_how_long_a_message_stays(display: Display, minutes: int, stay: bool, wanted: int | None) -> None:
    display.send(minutes=minutes, stay=stay)
    assert display.lab.keeper.state.shown.card.minutes == wanted


def test_what_replaces_something_else_than_the_person_saw_is_refused(display: Display) -> None:
    before = display.rev
    display.send()
    assert display.no("send", **{**QUESTION, "rev": before}) == "conflict"
    # The clock may go on meanwhile.
    display.lab.go_until("Clock")
    before = display.rev
    display.lab.go(3)
    assert display.rev == before


def test_a_saved_picture_goes_up_with_its_name(display: Display) -> None:
    token = display.ask("library", category="art", page=0, **ALL)["items"][0]["item"]
    assert display.said("send_saved", rev=display.rev, item=token, minutes=5) == "It is on the board now."
    assert display.lab.shown == "Picture" and display.ask("read")["board"]["frame"] == OTHER
    assert display.no("send_saved", rev=display.rev, item="a" * 24, minutes=5) == "conflict"


def test_live_values_are_filled_in_when_the_message_goes_out(display: Display) -> None:
    display.ctx.library.append(saved("id-live", "Shed", template="SHED {sensor.made_up_shed|0°F}", refresh_interval_minutes=5))
    page = display.ask("library", category="message", page=0, **ALL)
    item = next(item for item in page["items"] if item["name"] == "Shed")
    # Nobody fills them in again, so nobody is told so.
    assert item["live"]["note"] == "Live values are filled in when it is sent."
    house: dict[str, Any] = display.ctx.house
    house[SHED] = ("71.2", house[SHED][1])
    display.said("send_saved", rev=display.rev, item=item["item"], minutes=5)
    assert "SHED 71°F" in display.ask("read")["board"]["frame"]
    house[GATE] = ("closed", {})
    text = {"text": "GATE [Gate]", "every": 5}
    assert display.send(live=text) == "It is on the board now."
    assert "GATE CLOSED" in display.ask("read")["board"]["frame"] and display.lab.shown == MESSAGE
    display.ctx.away = True
    assert display.no("send_saved", rev=display.rev, item=item["item"], minutes=5) == "A live value cannot be read right now. Try again later, or take it out."
    shown = display.ask("library", category="message", page=0, **ALL)["items"]
    assert next(item for item in shown if item["name"] == "Shed")["live"]["note"] == "Live values are filled in when it is sent. ??? cannot be read right now."


# The queue.


def test_the_present_card_goes_and_does_not_come_back(display: Display) -> None:
    assert display.tap("Take it off") == "It is taken out."
    assert display.lab.shown == "Weather" and display.lab.interrupted == []
    # The clock is what hangs there when nothing else does.
    display.lab.go_until("Clock")
    assert display.key("Take it off") is None


def test_one_that_waits_comes_forward_and_the_present_one_waits_for_it(display: Display) -> None:
    assert display.tap("Show it now", "Weather") == "It is on the board now."
    assert display.lab.shown == "Weather" and display.lab.interrupted == ["School day"]
    # What comes by itself is there for a minute, and keeps its own time.
    assert display.tap("Show it now", "Robo’s 7th birthday") == "It is on the board for a minute."
    assert display.plan["why"] == "Somebody wanted to see it now"
    display.lab.go(1.5)
    assert display.lab.shown == "Weather"


def test_the_order_of_those_that_wait_can_be_changed(display: Display) -> None:
    for text in ("One", "Two", "Three"):
        display.lab.api.message({"words": text, "minutes": 30, "wait": True, "number": text})
    assert display.tap("Sooner", "Three") == "" and display.lab.line == ["One", "Three", "Two"]
    assert display.tap("Later", "One") == "" and display.lab.line == ["Three", "One", "Two"]
    assert display.key("Sooner", "Three") is None and display.key("Later", "Two") is None
    does = display.key("Sooner", "Two")
    display.lab.api.message({"words": "Four", "minutes": 30, "wait": True, "number": "4"})
    display.tap("Sooner", "Four")
    # Another one stands before it now than the person saw.
    assert display.no("plan", do=does) == "conflict" and display.lab.line == ["Three", "One", "Four", "Two"]


def test_one_is_taken_out_and_then_all(display: Display) -> None:
    for text in ("One", "Two", "Three"):
        display.lab.api.message({"words": text, "minutes": 30, "wait": True, "number": text})
    does = display.key("Take it out", "Two")
    assert display.said("plan", do=does) == "It is taken out." and display.lab.line == ["One", "Three"]
    assert display.no("plan", do=does) == "conflict", "a second tap was told as done"
    seen = display.key("Clear the queue")
    display.lab.api.message({"words": "Four", "minutes": 30, "wait": True, "number": "4"})
    assert display.no("plan", do=seen) == "conflict" and len(display.lab.line) == 3, "a message that nobody saw there was taken out"
    assert display.tap("Clear the queue") == "All that waited is taken out."
    assert display.lab.line == display.lab.interrupted == [] and display.lab.shown == "School day"


def test_all_is_taken_out_also_if_somebody_takes_one_of_them_meanwhile(display: Display, monkeypatch: pytest.MonkeyPatch) -> None:
    def three() -> str | None:
        for text in ("One", "Two", "Three"):
            display.lab.api.message({"words": text, "minutes": 30, "wait": True, "number": f"{text} {display.lab.now}"})
        display.lab.go(1)
        return display.key("Clear the queue")

    does, tell, told = three(), display.keeper.tell, list[str]()

    async def after_one(path: str, **body: Any) -> Any:
        told.append(path)
        if len(told) == 2:
            await happens(body["card"])
        return await tell(path, **body)

    async def somebody_was_faster(card: str) -> None:
        await tell("/v1/remove", card=card)

    async def it_goes_away(card: str) -> None:
        display.lab.close()

    happens = somebody_was_faster
    monkeypatch.setattr(display.keeper, "tell", after_one)
    assert display.said("plan", do=does) == "All that waited is taken out." and display.lab.line == display.lab.interrupted == []
    does = three()
    told.clear()
    happens = it_goes_away
    # One of them is out, so this is not told like a tap that did nothing.
    assert display.no("plan", do=does) == "unconfirmed" and len(display.lab.line) == 2


def test_no_school_today_is_true_at_once_and_can_be_taken_back(display: Display) -> None:
    assert display.tap("No school today") == "Noted: no school today."
    assert display.lab.api.board()["no_school"] is True and "NO SCHOOL" in " ".join(display.ask("read")["board"]["frame"].split())
    assert [text for text, _, _ in display.plan["keys"]] == ["Take it off", "There is school today"]
    assert display.tap("There is school today") == "Noted: there is school today."
    assert display.lab.api.board()["no_school"] is False


def test_a_board_without_a_school_has_no_such_key(tmp_path: Path) -> None:
    lab = Boardkeeper(tmp_path, sources=lambda all_of_them: [one for one in all_of_them if one.key != "school"])
    display = Display(lab)
    assert [text for text, _, _ in display.plan["keys"]] == ["Take it off"]
    assert display.no("plan", do="no_school") == "This board knows no school."
    lab.close()


def test_what_has_changed_since_somebody_saw_it_is_never_told_as_done(display: Display, monkeypatch: pytest.MonkeyPatch) -> None:
    display.lab.api.message({"words": "One", "minutes": 30, "wait": True, "number": "1"})
    display.lab.api.message({"words": "Two", "minutes": 30, "wait": True, "number": "2"})
    tapped = [display.key(text, row) for text, row in (("Show it now", "One"), ("Sooner", "Two"), ("Take it out", "One"), ("Take it off", None), ("Clear the queue", None), ("No school today", None))]
    now = json.loads(json.dumps(display.lab.api.board()))

    async def nothing(path: str, **told: Any) -> Any:
        """The program answers, and the board is as it was."""
        return display.keeper.board

    display.ask("read")
    monkeypatch.setattr(display.keeper, "tell", nothing)
    assert [display.no("plan", do=does) for does in tapped] == ["conflict"] * 6
    assert display.no("send", **{**QUESTION, "rev": display.rev}) == "unconfirmed"
    assert json.loads(json.dumps(display.lab.api.board())) == now


def test_a_display_that_has_gone_sends_nothing(display: Display) -> None:
    does, rev = display.key("Take it off"), display.rev
    display.ctx.live = False
    assert display.no("plan", do=does) == display.no("send", **{**QUESTION, "rev": rev}) == "unavailable"
    assert display.lab.shown == "School day" and not display.ctx.went


# The quiet hours and what comes at all.


def test_the_form_begins_with_the_quiet_hours_and_has_every_kind_of_card(display: Display) -> None:
    autos = display.ask("read")["autos"]
    assert [auto["name"] for auto in autos][:4] == ["Quiet hours", "Clock", "Quote of the day", "Weather"]
    names = [auto["name"] for auto in autos]
    assert len(set(names)) == len(names) == 14, "two of them have the same name"
    for auto in autos:
        assert auto["settings"].keys() == {field["key"] for field in auto["fields"]}
        assert board_actions._TOKEN.fullmatch(auto["rev"]) and type(auto["on"]) is bool and (auto["next"] is None or type(auto["next"]) is int)
    assert (autos[0]["about"], autos[0]["show"]) == ("The board sleeps from 10:00 PM to 6:00 AM.", "")
    riddle, weather = display.auto("Riddle"), display.auto("Weather")
    assert riddle["about"] == "Only from 3:30 PM to 8:00 PM" and riddle["show"] == "Show 1 min"
    assert riddle["settings"] == {"minutes": 0, "rest": 180, "only": True, "from": "15:30", "to": "20:00"}
    assert weather["next"] == int(display.lab.now.replace(hour=8, minute=0, second=0).timestamp())
    display.lab.go(180)
    assert display.auto("Quote of the day")["about"].startswith("Last on the board ")


def test_quiet_hours_are_set_turned_off_and_on_again(display: Display) -> None:
    assert display.set("Quiet hours", **{"from": "20:30"}) == ""
    assert display.lab.api.board()["quiet"] == ["20:30", "06:00"]
    quiet = display.auto("Quiet hours")
    assert display.said("toggle", auto="quiet", rev=quiet["rev"], on=False) == ""
    off = display.auto("Quiet hours")
    assert display.lab.api.board()["quiet"] is None and (off["on"], off["about"]) == (False, "The board never sleeps.")
    assert display.no("toggle", auto="quiet", rev=quiet["rev"], on=False) == "conflict"
    # The hours are still those from before.
    display.said("toggle", auto="quiet", rev=off["rev"], on=True)
    assert display.lab.api.board()["quiet"] == ["20:30", "06:00"]
    display.said("toggle", auto="quiet", rev=display.auto("Quiet hours")["rev"], on=False)
    display.set("Quiet hours", to="07:00")
    assert display.lab.api.board()["quiet"] == ["20:30", "07:00"]
    assert display.no("settings", auto="quiet", rev=display.auto("Quiet hours")["rev"], set={"to": "20:30"}) == "From and To are the same time."


def test_a_kind_of_card_is_turned_off_and_on(display: Display) -> None:
    weather = display.auto("Weather")
    assert display.said("toggle", auto=weather["auto"], rev=weather["rev"], on=False) == ""
    assert "Weather" not in display.lab.interrupted and display.auto("Weather")["on"] is False
    assert display.no("toggle", auto=weather["auto"], rev=weather["rev"], on=False) == "conflict"
    assert display.no("toggle", auto="a" * 24, rev=weather["rev"], on=False) == "conflict"
    display.said("toggle", auto=weather["auto"], rev=display.auto("Weather")["rev"], on=True)
    assert display.auto("Weather")["rev"] == weather["rev"]


def test_the_settings_of_a_kind_of_card(display: Display) -> None:
    def setting(key: str) -> Mapping[str, Any]:
        return next(row["setting"] for row in display.lab.api.sources()["sources"] if row["source"] == key)

    display.set("Riddle", minutes=10, rest=60)
    assert setting("riddle") == {"on": True, "minutes": 10, "rest": 60, "hours": ["15:30", "20:00"]}
    display.set("Riddle", minutes=0, **{"from": "16:00"})
    assert setting("riddle") == {"on": True, "minutes": None, "rest": 60, "hours": ["16:00", "20:00"]}
    display.set("Riddle", only=False)
    assert setting("riddle")["hours"] is None
    # The form keeps the hours, also those that somebody typed and turned off with them.
    display.set("Riddle", only=True)
    assert setting("riddle")["hours"] == ["16:00", "20:00"]
    display.set("Riddle", only=False, to="21:00")
    assert setting("riddle")["hours"] is None
    # Whoever sets a time wants it to count.
    riddle = display.auto("Riddle")
    display.said("settings", auto=riddle["auto"], rev=riddle["rev"], set={"to": "19:00"})
    assert setting("riddle")["hours"] == ["16:00", "19:00"]
    riddle = display.auto("Riddle")
    for wrong in ({"minutes": -1}, {"rest": 1441}, {"minutes": True}, {"minutes": 7.5}, {"only": 1}, {"on": False}, {"more": 1}, {"from": "24:00"}, {"from": 7}):
        assert display.no("settings", auto=riddle["auto"], rev=riddle["rev"], set=wrong) == "rejected"
    assert display.no("settings", auto=riddle["auto"], rev=riddle["rev"], set={"from": "19:00"}) == "From and To are the same time."
    assert display.auto("Riddle") == riddle


def test_a_look_at_what_a_kind_of_card_has_now(display: Display) -> None:
    quote = display.auto("Quote of the day")
    assert display.said("show", auto=quote["auto"], rev=quote["rev"], board=display.rev) == "It is on the board for a minute."
    assert display.ask("read")["board"]["source"] == quote["auto"]
    chores = display.auto("Family: today")
    assert display.no("show", auto=chores["auto"], rev=chores["rev"], board=display.rev) == "There is nothing to show now: Family: today"
    assert display.no("show", auto=quote["auto"], rev=quote["rev"], board="a" * 24) == "conflict"
