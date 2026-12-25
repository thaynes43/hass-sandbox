"""The Board shows what its flaps show, and the controller's frame only while they are not known. Synthetic data only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.board_frame import CELLS
from panel_gateway.board_shown import SHOWN, board_item, shown_frame
from panel_gateway.board_status import WAITS
from panel_gateway.connected import load_policy
from tests.harness import Harness, async_test, of_type
from tests.test_board_frame import BOARD, HI_CELLS, OTHER_BOARD, _policy, _published
from tests.test_connected import TEMP, binding

ROWS = ["FLAPS 72°".ljust(22), *[" " * 22] * 4, " " * 19 + "🟥🟪⬛"]
TEXT = "\n".join(ROWS)
FLAPS = "FLAPS 72°" + " " * 120 + "afh"


def test_the_boards_own_text_becomes_its_132_flaps() -> None:
    assert shown_frame(TEXT) == FLAPS and len(FLAPS) == CELLS
    assert shown_frame("\n".join(["🟥🟧🟨🟩🟦🟪⬜⬛■❤\ufe0f".ljust(23), *[" " * 22] * 5])) == "abcdefghg°" + " " * 122
    assert shown_frame("\n".join([" " * 22] * 6)) == " " * CELLS, "a blank board is a reading"


@pytest.mark.parametrize("state", [
    None, 7, "", "unavailable", "unknown", TEXT[:-1], TEXT + "\n", TEXT.replace("F", "f"), TEXT.replace("F", "a"),
    TEXT.replace("F", "é"), "\n".join(ROWS[:3]), "x" * 9999,
])
def test_anything_but_one_whole_board_is_no_reading(state: object) -> None:
    assert shown_frame(state) is None


def test_only_the_publisher_on_home_stands_for_the_board() -> None:
    assert board_item(_policy()) == "board" and board_item(load_policy(binding())) is None


@async_test
async def test_home_shows_the_flaps_and_falls_back_to_the_controllers_frame() -> None:
    async with Harness(states={BOARD: "ok", OTHER_BOARD: "ok", TEMP: "20", SHOWN: TEXT}, policy=_policy()) as h:
        h.ha.attributes = {BOARD: _published(), OTHER_BOARD: _published()}
        client = await h.client(view="home")
        await h.clock.advance(0)
        frames: list[Any] = [m["model"]["board"]["boardFrame"] for m in of_type(client.drain(), "snapshot")]
        assert frames[-1] == FLAPS and SHOWN not in str(frames)
        assert [SHOWN] in h.ha.active_scopes(), "read beside the view, not in it"

        async def seen(state: str) -> str | None:
            h.ha.set_state(SHOWN, state)
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            assert list(diff["changes"]) == ["board"]
            frame: str | None = diff["changes"]["board"].get("boardFrame")
            return frame

        assert await seen("unavailable") == HI_CELLS
        assert await seen(TEXT.replace("72", "73")) == FLAPS.replace("72", "73")
        # Why the controller's frame does not hang there yet is told beside that frame alone, and that it is written always.
        async def waits(change: dict[str, Any]) -> str | None:
            h.ha.push_raw_event({"c": {BOARD: change}})
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            words: str | None = diff["changes"]["board"]["boardStatus"].get("waits")
            return words

        assert await waits({"+": {"a": {"current_frame_write": "trying"}}}) == ""
        h.ha.set_state(SHOWN, "unavailable")
        await h.clock.advance(0)
        (blind,) = of_type(client.drain(), "diff")
        assert (blind["changes"]["board"]["boardFrame"], blind["changes"]["board"]["boardStatus"]["waits"]) == (HI_CELLS, WAITS["trying"])
        h.ha.set_state(SHOWN, TEXT)
        await h.clock.advance(0)
        client.drain()
        assert await waits({"+": {"a": {"current_frame_write": "written"}}}) is None
        h.ha.set_state(BOARD, "error")
        await h.clock.advance(0)
        (away,) = of_type(client.drain(), "diff")
        assert "boardFrame" not in away["changes"]["board"]
        await client.send({"type": "view", "viewId": "rooms/kitchen-dining", "requestId": "view-1"})
        await h.clock.advance(0)
        assert not h.gateway.upstream.optional, "no other view reads it"


@async_test
async def test_home_does_not_wait_for_a_board_that_reports_nothing() -> None:
    async with Harness(states={BOARD: "ok", OTHER_BOARD: "ok", TEMP: "20"}, policy=_policy()) as h:
        h.ha.attributes = {BOARD: _published(), OTHER_BOARD: _published()}
        (snapshot,) = (await h.client(view="home")).drain()
        assert snapshot["available"] is True and snapshot["model"]["board"]["boardFrame"] == HI_CELLS
