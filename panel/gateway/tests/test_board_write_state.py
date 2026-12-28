"""AppDaemon 1.33.1 says whether the displayed frame really hangs on the board. That changes what is said of it, and nothing else."""

from __future__ import annotations

import pytest

from panel_gateway.board_status import WAITS
from tests.test_board_actions import ALL, APPS, HELLO, Context, ask, grid, rev, sent

FIELD = "current_frame_write"


@pytest.mark.parametrize("source", ["user", "calendar_clock"])
@pytest.mark.parametrize("state", ["written", "trying", "asleep", None])
def test_whether_a_frame_is_written_changes_only_what_is_said(state: str | None, source: str) -> None:
    assert f'"{FIELD}": ' in (APPS / "vestaboard_configuration/vestaboard_configuration_app.py").read_text()
    older, newer = Context(), Context()
    for ctx in (older, newer):
        ctx.published |= {"current_source": source, "current_frame": grid(HELLO), "current_frame_id": "made-up"}
    newer.published[FIELD] = state
    before_it = ask(older, op="read")
    assert ask(newer, op="read") == {**before_it, "board": {
        **before_it["board"], "waits": WAITS.get(state or "", ""), "done": "It is on the board now." if state else "Sent. Check the board."}}
    library = {"op": "library", "category": "message", "page": 0, **ALL}
    assert ask(newer, **library) == ask(older, **library)
    # What was read before the change still counts after it, so a message can be sent while another one is being written.
    before = rev(newer)
    newer.published[FIELD] = "written"
    assert sent(newer, op="send", rev=before, frame=HELLO, minutes=5, stay=False)[0] == "push_frame"
