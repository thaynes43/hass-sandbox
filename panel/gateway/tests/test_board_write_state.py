"""AppDaemon 1.33.1 says whether the displayed frame really hangs on the board. This gateway goes on as before, with and without it."""

from __future__ import annotations

import pytest

from tests.test_board_actions import ALL, APPS, HELLO, Context, ask, grid, rev, sent

FIELD = "current_frame_write"


@pytest.mark.parametrize("source", ["user", "calendar_clock"])
@pytest.mark.parametrize("state", ["written", "trying", "asleep", None])
def test_whether_a_frame_is_written_changes_no_answer(state: str | None, source: str) -> None:
    assert f'"{FIELD}": ' in (APPS / "vestaboard_configuration/vestaboard_configuration_app.py").read_text()
    older, newer = Context(), Context()
    for ctx in (older, newer):
        ctx.published |= {"current_source": source, "current_frame": grid(HELLO), "current_frame_id": "made-up"}
    newer.published[FIELD] = state
    for body in ({"op": "read"}, {"op": "library", "category": "message", "page": 0, **ALL}):
        assert ask(newer, **body) == ask(older, **body)
    # What was read before the change still counts after it, so a message can be sent while another one is being written.
    before = rev(newer)
    newer.published[FIELD] = "written"
    assert sent(newer, op="send", rev=before, frame=HELLO, minutes=5, stay=False)[0] == "push_frame"
