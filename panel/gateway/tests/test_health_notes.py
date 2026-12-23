"""Who may read a note in the alert history: the displays chosen for control, and nobody else.

A person or an agent writes a note, and no filter knows every secret in a sentence. All values are made up.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from panel_gateway.checker_rows import (
    ATTRIBUTE,
    PUBLISHER,
    checker_rows,
    compact_checkers,
    hide_notes,
)
from panel_gateway.lan_controls import compile_lan_controls
from tests.harness import async_test, of_type
from tests.test_connected import _item
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_room_device_policy import binding

WHEN, LATER = "2031-12-21T14:31:00", "2031-12-21T14:35:00"
CHANGE: dict[str, object] = {"timestamp": WHEN, "check": "Ping", "from_status": "ok", "to_status": "critical"}


def _note(detail: str, source: str = "made-up agent", at: str = LATER) -> dict[str, object]:
    return {"timestamp": at, "is_note_event": True, "check": source, "detail": detail}


def _report(*alerts: dict[str, object]) -> dict[str, object]:
    return {ATTRIBUTE: {"spa": {"status": "critical", "checks": [], "alert_history": list(alerts)}}}


def _history(model: dict[str, Any]) -> list[dict[str, Any]]:
    (history,) = [row["healthReport"]["history"] for row in model.values() if row and "healthReport" in row]
    assert isinstance(history, list)
    return history


@async_test
async def test_only_a_display_that_may_act_reads_a_note() -> None:
    data = binding()
    data["views"]["home"].append(_item("health", PUBLISHER, "health", label="Health"))
    async with LanHarness(compile_lan_controls(data, identities(), approval())) as h:
        h.ha.states = {**h.ha.states, PUBLISHER: "critical"}
        h.ha.attributes = {**h.ha.attributes, PUBLISHER: _report(_note("Swapped the made-up plug"), CHANGE)}
        first, second, reader = [await h.display(address, "home") for address in (FIRST, SECOND, READER)]
        shown = {"time": LATER, "name": "Made-up agent", "note": "Swapped the made-up plug"}
        hidden = {"time": LATER, "name": "Note", "note": "Note hidden"}
        change = {"time": WHEN, "name": "Ping", "before": "ok", "after": "critical", "seconds": None}
        for wall in (first, second):
            assert _history(of_type(wall.drain(), "snapshot")[-1]["model"]) == [shown, change]
        # It learns that there is a note and when, and every change as before.
        messages = reader.drain()
        assert _history(of_type(messages, "snapshot")[-1]["model"]) == [hidden, change]
        assert "plug" not in json.dumps(messages) and "agent" not in json.dumps(messages)

        # A later note comes as a change of the same row, by the same rule.
        h.ha.push_raw_event({"c": {PUBLISHER: {"+": {"a": _report(_note("Swapped the made-up pump"), CHANGE)}}}})
        await h.clock.advance(0)
        for wall in (first, second):
            assert _history(of_type(wall.drain(), "diff")[-1]["changes"])[0]["note"] == "Swapped the made-up pump"
        messages = reader.drain()
        assert "pump" not in json.dumps(messages) and "agent" not in json.dumps(messages)


@pytest.mark.parametrize("note", [_note("Password is hunter2"), _note("is hunter2", "password"), _note("https://made.example")])
def test_a_note_that_seems_to_tell_a_secret_is_hidden_everywhere(note: dict[str, object]) -> None:
    model = checker_rows("critical", compact_checkers(_report(note)[ATTRIBUTE]), "hc")
    (event,) = _history(model)
    assert event["note"] == "Note hidden" and "hunter2" not in json.dumps(model)


def test_hiding_changes_only_a_copy() -> None:
    model = checker_rows("critical", compact_checkers(_report(_note("Looks fine"))[ATTRIBUTE]), "hc")
    before, other = json.dumps(model), dict(model)
    hide_notes(other)
    assert json.dumps(model) == before and "Looks fine" not in json.dumps(other)
