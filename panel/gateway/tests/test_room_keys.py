"""The list of keys is the rule for the commands in it. Every name is made up."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.room_keys import key, offered, row

ROWS = [
    *row([key("key_mute", "Mute", given={"on": True}, on=False), key("key_off", "Turn off", ready=False), key("key_next", "Next")]),
    *row([key("Radio", "Radio", given={"at": 0}), key("Disc", "Disc", given={"at": 1}), key("Tape", "Tape", given={"at": 2}, ready=False)], op="key_source", now="Radio"),
]


@pytest.mark.parametrize(("command", "args", "admitted"), [
    ("key_mute", {"on": True}, True), ("key_mute", {"on": False}, False), ("key_mute", {}, False),
    ("key_next", {}, True), ("key_next", {"on": True}, False), ("key_off", {}, False), ("key_louder", {}, False),
    ("key_source", {"at": 1}, True), ("key_source", {"at": 2}, False), ("key_source", {"at": 3}, False), ("key_source", {}, False),
    # Where the device is already, nothing would confirm it.
    ("key_source", {"at": 0}, False),
    # A choice is no command of its own.
    ("Disc", {"at": 1}, False),
])
def test_only_a_key_that_is_offered_and_can_be_pressed_is_admitted(command: str, args: dict[str, Any], admitted: bool) -> None:
    assert offered({"details": {"keys": ROWS}}, command, args) is admitted


@pytest.mark.parametrize("value", [None, "on", {}, {"details": None}, {"details": {}}, {"details": {"keys": None}}, {"details": {"keys": []}}])
def test_a_device_without_a_list_offers_nothing(value: Any) -> None:
    assert not offered(value, "key_next", {})


def test_a_row_carries_only_what_it_needs() -> None:
    assert row([]) == [] and row([], op="key_source") == []
    assert row([key("key_next", "Next")]) == [{"all": [["key_next", "Next"]]}]
    assert row([key("a", "A")], op="key_x", name="Input", tile=True) == [{"op": "key_x", "now": None, "name": "Input", "tile": True, "all": [["a", "A"]]}]
