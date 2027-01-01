"""Suggestions and AI results of the Board (OP1484). Every idea and result here is made up."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import board_actions as board
from panel_gateway import board_ideas as ideas
from panel_gateway.board_frame import CELLS, valid_frame
from panel_gateway.board_status import WAITS
from panel_gateway.calendar_feed import HOME_ZONE
from tests.test_board_actions import (
    APPS,
    HELLO,
    NOW,
    Context,
    ask,
    automation,
    grid,
    refused,
    sent,
)

ID = "0a1b2c3d"
ALIKE = {"request_id": ID, "idea": "a red kite", "asked_at": NOW}
READY = {**ALIKE, "status": "ready", "characters": grid(HELLO), "title": "Red kite", "text": "", "border": "", "from": ""}
AI = APPS / "_shared"


def desk(kind: str, *requests: Any, kept: Any = ()) -> Context:
    ctx = Context()
    other = {"ideas": [], "left": 3, "requests": []}
    ctx.published["ai_studio"] = json.dumps({"message": other, "picture": other, kind: {**other, "requests": list(requests), "ideas": list(kept)}})
    return ctx


def asked(kind: str, *requests: Any) -> list[dict[str, Any]]:
    return list(ask(desk(kind, *requests), op="read")["ai"][kind]["asked"])


def test_the_suggestions_are_drawable_and_need_no_board() -> None:
    ctx = Context()
    ctx.states.clear()
    ctx.live = False
    lists = ask(ctx, op="ideas")
    assert ctx.calls == [] and "ideas" in board._SHARED
    names = [name for name, _, _ in lists["pictures"]]
    assert len(names) == len(set(names)) > 40
    for _, frame, image in lists["pictures"]:
        assert valid_frame(frame) and len(frame) == CELLS and set(frame) <= set(" abcdefgh") and frame.strip()
        png = base64.b64decode(image.removeprefix("data:image/png;base64,"))
        assert png.startswith(b"\x89PNG") and int.from_bytes(png[16:20]) == 200 and int.from_bytes(png[20:24]) == 92
        pixels = zlib.decompress(png[png.index(b"IDAT") + 4:])
        assert len(pixels) == 92 * 201 and max(pixels) == ideas._BOARD
    assert len(json.dumps(lists)) < 40_000


def test_the_words_fit_the_board_and_have_a_border_the_client_knows() -> None:
    lists = ideas.suggestions(6)
    for name, text, border, _ in lists["words"]:
        lines = text.split("\n")
        assert name and len(lines) <= 4 and all(len(line) <= 20 for line in lines) and border in "abcdefg"
    for entries in lists["ideas"].values():
        assert all(0 < len(text) <= ideas.MAX_IDEA and board._text(text, ideas.MAX_IDEA) for text, _ in entries)
    outlines = [entry[-1] for entry in (*lists["words"], *lists["ideas"]["message"], *lists["ideas"]["picture"])]
    assert len(set(outlines)) == len(outlines) and all(re.fullmatch(r"[MmLlHhVvQqAaCcTtZz0-9 .,-]+", path) for path in outlines)


def test_a_season_brings_its_drawings_first_and_takes_them_away() -> None:
    def names(month: int) -> list[str]:
        return [name for name, _, _ in ideas.suggestions(month)["pictures"]]
    assert names(12)[0] == "Christmas tree" and "Christmas tree" not in names(6)
    assert "Unicorn" in names(6) and "Unicorn" in names(12)


def test_the_month_is_that_of_the_home() -> None:
    ctx = Context()
    ctx.now = 1_796_097_600.0  # 1 December in UTC, still 30 November at home
    assert "Christmas tree" not in [name for name, _, _ in ask(ctx, op="ideas")["pictures"]]
    ctx.now += 86_400
    assert "Christmas tree" in [name for name, _, _ in ask(ctx, op="ideas")["pictures"]]


def test_the_drawings_are_those_of_the_controllers_library() -> None:
    copy = Path(ideas.__file__).with_name("board_drawings.json")
    assert copy.read_bytes() == (APPS / "automations/art_from_library/art_library.json").read_bytes()


def test_every_reason_and_limit_of_the_ai_apps_is_known_here() -> None:
    for kind in ideas.KINDS:
        reasons = {reason: asked(kind, {**ALIKE, "status": "failed", "reason": reason})[0] for reason in ideas._WHY}
        assert len({row["why"] for row in reasons.values()}) == len(reasons)
        for reason, row in reasons.items():
            assert row["over"] is (reason in ("limit", "off", "unsuitable")) and row["busy"] is False and "frame" not in row
            assert ("tomorrow" in row["why"]) is (reason == "limit") and row["why"].endswith(".")
            assert ("still work" in row["why"]) is (reason in ("limit", "off"))
            assert row.get("head") == (ideas.DONE if reason == "limit" else None)
    # The queue of the board has reasons as well, for its log only: they are none of an AI app.
    published = {
        reason for source in APPS.rglob("*.py") if source.name != "frame_queue.py"
        for reason in re.findall(r'(?:AiFailed\(|reason=|"reason": )"(\w+)"', source.read_text())
    }
    assert published and published <= ideas._WHY.keys()
    apps = "".join(source.read_text() for source in AI.glob("*.py"))
    assert f"MAX_IDEA = {ideas.MAX_IDEA}\nMAX_IDEAS = {ideas.MAX_IDEAS}\n" in apps


def test_a_result_is_shown_as_the_board_will_show_it() -> None:
    assert asked("picture", READY) == [{"id": ID, "busy": False, "frame": HELLO, "from": ""}]
    text = "WHY DID THE\nKITE LAUGH?"
    row = asked("message", {**READY, "text": text, "border": "yellow", "from": "A Made Up Film, 1999"})[0]
    assert row["words"] == {"text": text, "border": "c"} and row["from"] == "A Made Up Film, 1999"
    assert asked("message", {**READY, "text": "HI", "border": "black"})[0]["words"]["border"] == ""
    assert asked("picture", {**ALIKE, "status": "working"}) == [{"id": ID, "busy": True}]


@pytest.mark.parametrize("characters", [None, "", [], grid(" " * CELLS), grid(HELLO)[:5], [[99] * 22] * 6, "x"])
def test_a_result_nobody_can_see_is_a_failure_and_not_a_picture(characters: Any) -> None:
    row = asked("picture", {**READY, "characters": characters})[0]
    assert "frame" not in row and row["why"] and row["over"] is False


def test_an_unknown_reason_or_status_still_ends_with_words() -> None:
    for change in ({"status": "failed", "reason": "new_one"}, {"status": "failed", "reason": ["limit"]}, {"status": "other"}, {"status": "failed"}):
        assert asked("message", {**ALIKE, **change})[0]["why"] == "AI did not answer. Try again."


def test_broken_parts_of_the_desk_leave_the_rest() -> None:
    ctx = desk("message", None, 3, {"request_id": 4}, READY, kept=[None, {"text": 5}, {"text": "a joke", "by_itself": True}, {"text": "a riddle"}])
    row = ask(ctx, op="read")["ai"]["message"]
    assert [made["id"] for made in row["asked"]] == [ID] and row["kept"] == {"a joke": True, "a riddle": False}
    ctx.published["ai_studio"] = json.dumps({"message": 3})
    ctx.published["automations"] = []
    assert ask(ctx, op="read")["ai"] == {kind: {"asked": [], "kept": {}} for kind in ideas.KINDS}


def test_a_saved_idea_that_cannot_be_shown_is_left_out_and_the_board_goes_on(caplog: pytest.LogCaptureFixture) -> None:
    ideas._left_out.cache_clear()
    good = {"text": "A joke", "by_itself": True}
    broken = [{"text": ""}, {"text": "  "}, {"text": "x" * 121}, {"text": "bell\a"}, {"text": 5}, {}, None, "A joke", {"text": "a  JOKE"}, good]
    ctx = desk("message", READY, kept=[good, *broken, {"text": "x" * 120}, {"text": " two\n lines "}])
    published = json.loads(ctx.published["ai_studio"])
    ctx.published["ai_studio"] = json.dumps({**published, "song": {"ideas": [good], "left": 3, "requests": []}})
    desks = [ask(ctx, op="read")["ai"] for _ in range(3)][-1]
    assert desks.keys() == set(ideas.KINDS)
    assert desks["message"]["kept"] == {"A joke": True, "x" * 120: False, "two lines": False} and desks["message"]["asked"][0]["frame"] == HELLO
    assert [record.getMessage() for record in caplog.records] == [f"board: {len(broken)} saved ideas for a message cannot be shown and are left out"]
    caplog.clear()
    assert ask(desk("message", kept=[good]), op="read")["ai"]["message"]["kept"] == {"A joke": True} and not caplog.records


def test_every_ready_idea_can_be_saved() -> None:
    for kind, entries in ideas.suggestions(12)["ideas"].items():
        for text, _ in entries:
            ctx = desk(kind)
            assert ask(ctx, op="keep", kind=kind, idea=text, on=True, auto=False) == {"status": "sent"}
            assert list(ask(desk(kind, kept=[{"text": text}]), op="read")["ai"][kind]["kept"]) == [text]


def test_one_idea_too_many_is_refused_before_it_is_sent() -> None:
    full = [{"text": f"idea {number}"} for number in range(ideas.MAX_IDEAS)]
    ctx = desk("picture", kept=full)
    refused(ctx, "conflict", op="keep", kind="picture", idea="one more", on=True, auto=False)
    # What is saved already can still be changed and taken away, and the other kind has room of its own.
    for kind, idea, on in (("picture", "Idea 3", True), ("picture", "idea 3", False), ("message", "one more", True)):
        assert ask(ctx, op="keep", kind=kind, idea=idea, on=on, auto=False) == {"status": "sent"}


def test_only_the_kind_that_is_used_up_is_closed_until_the_count_is_new() -> None:
    ctx = Context()

    def closed(**left: object) -> dict[str, Any]:
        ctx.published["ai_studio"] = json.dumps({kind: {"ideas": [], "left": count, "requests": []} for kind, count in left.items()})
        return {kind: row["out"] for kind, row in ask(ctx, op="read")["ai"].items() if "out" in row}

    assert closed(message=59, picture=0) == {"picture": "AI is done for today"}
    assert closed(message=0, picture=30) == {"message": "AI is done for today"}
    # Midnight, and a controller that has just started and does not know yet.
    assert closed(message=60, picture=30) == closed(message=None, picture=None) == {}


def test_a_saved_idea_says_when_the_automation_comes_to_it() -> None:
    noon = datetime(2031, 3, 5, 12, tzinfo=HOME_ZONE).timestamp()

    def after(on: bool = True, due: float | None = None) -> str:
        return ideas.by_itself("picture", "AI art", on, due, noon)[1]
    assert after(on=False, due=noon + 60) == "It waits: AI art is off in Automations."
    assert "its next picture" in after() and after() == after(due=noon - 60)
    assert "comes at 12:01 PM. This idea is one of those" in after(due=noon + 60)
    assert "comes tomorrow at 12:30 AM" in after(due=noon + 12.5 * 3600)
    assert "comes Saturday at 9:00 AM" in after(due=noon + 69 * 3600)
    # The automations are found by the names the screen has for them, and an app without one has nothing to say.
    ctx = desk("picture")
    ctx.now = noon
    desks = ask(ctx, op="read")["ai"]
    assert all(len(desks[kind]["when"]) == 2 and kind in desks[kind]["when"][0] for kind in ideas.KINDS)
    ctx.published["automations"] = [automation("message_generated_by_ai", on=False)]
    desks = ask(ctx, op="read")["ai"]
    assert "when" not in desks["picture"] and desks["message"]["when"][1] == "It waits: AI message is off in Automations."


def test_a_send_that_will_not_behave_as_expected_is_told_before() -> None:
    ctx, older = desk("picture"), Context()
    for each in (ctx, older):
        assert ask(each, op="read")["board"]["warn"] == ""
        each.published["current_source"] = "user"
    # Since the app has a desk each message has its whole time.
    assert ask(ctx, op="read")["board"]["warn"] == "" and ask(older, op="read")["board"]["warn"] == ideas.SHORTER
    ctx.published["sleeping"] = True
    assert ask(ctx, op="read")["board"]["warn"] == ideas.ASLEEP


def test_a_reading_says_when_the_board_has_not_taken_the_frame_yet() -> None:
    ctx = Context()
    before = ask(ctx, op="read")["board"]
    there, sent = "It is on the board now.", "Sent. Check the board."
    assert (before["waits"], before["done"]) == ("", sent), "an AppDaemon before 1.33.1 does not tell, so nobody says that it hangs there"
    for told, waits, asleep, done in (
        ("trying", WAITS["trying"], WAITS["asleep"], there), ("asleep", WAITS["asleep"], WAITS["asleep"], there), ("written", "", "", there),
        # Nobody knows whether this one hung there before the board fell asleep.
        (None, "", ideas.ASLEEP, sent), (["trying"], "", ideas.ASLEEP, sent), ("other", "", ideas.ASLEEP, sent),
    ):
        ctx.published |= {"current_frame_write": told, "sleeping": False}
        # Nothing else changes, so a display that knows the message goes on as before and a send is not refused.
        assert ask(ctx, op="read")["board"] == {**before, "waits": waits, "done": done}
        ctx.published["sleeping"] = True
        assert ask(ctx, op="read")["board"]["waits"] == asleep


@pytest.mark.parametrize("raw", [None, "", "{", "[]", "null", "x" * 65_537])
def test_an_older_appdaemon_gets_an_honest_sentence_and_no_command(raw: str | None) -> None:
    ctx = Context()
    if raw is not None:
        ctx.published["ai_studio"] = raw
    result = ask(ctx, op="read")
    assert result["ai"] == {"off": ideas.NO_DESK} and "send" in result["grants"]
    for body in ({"op": "make", "idea": "a red kite", "id": ID}, {"op": "stop", "id": ID}, {"op": "keep", "idea": "a red kite", "on": True, "auto": False}):
        refused(ctx, "unavailable", kind="picture", **body)


def test_the_ai_commands_are_exact() -> None:
    ctx = desk("picture")
    idea = "a red kite"
    assert sent(ctx, op="make", kind="picture", idea=idea, id=ID) == ("ai_make", {"kind": "picture", "idea": idea, "request_id": ID})
    assert sent(ctx, op="stop", kind="message", id=ID) == ("ai_stop", {"kind": "message", "request_id": ID})
    keep = {"op": "keep", "kind": "message", "idea": idea}
    assert sent(ctx, **keep, on=True, auto=True) == ("ai_keep_idea", {"kind": "message", "idea": idea, "by_itself": True})
    assert sent(ctx, **keep, on=True, auto=False)[1]["by_itself"] is False
    assert sent(ctx, **keep, on=False, auto=False) == ("ai_forget_idea", {"kind": "message", "idea": idea})
    for change in ({"kind": "sound"}, {"kind": ["picture"]}, {"idea": ""}, {"idea": " a"}, {"idea": "a\nb"}, {"idea": "x" * 121}, {"id": "ab"}, {"id": "A" * 8}, {"id": "a" * 33}, {"id": None}):
        refused(ctx, "rejected", **{"op": "make", "kind": "picture", "idea": idea, "id": ID, **change})
    refused(ctx, "rejected", **keep, on=1, auto=False)
    refused(ctx, "rejected", **keep, on=False, auto=True)


def test_a_first_try_waits_for_the_ai_app_and_not_for_the_board_to_change() -> None:
    """An AI result needs no revision: the screen matches it by its own number and sends it like any other."""
    ctx = desk("picture")
    before = ask(ctx, op="read")["board"]["rev"]
    ctx.published["ai_studio"] = desk("picture", READY).published["ai_studio"]
    assert ask(ctx, op="read")["board"]["rev"] == before
    frame = ask(ctx, op="read")["ai"]["picture"]["asked"][0]["frame"]
    assert sent(ctx, op="send", rev=before, frame=frame, minutes=30, stay=False)[0] == "push_frame"


def test_every_ai_operation_is_a_plain_request() -> None:
    ctx = desk("picture")
    with pytest.raises(ValueError, match="rejected"):
        asyncio.run(board.handle(ctx, {"op": "make", "kind": "picture", "idea": "a kite", "id": ID, "live": 1}))
