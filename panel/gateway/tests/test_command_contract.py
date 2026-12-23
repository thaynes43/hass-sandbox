"""The gateway's commands and the client's ``KNOWN_ACTION`` are the same list."""

from __future__ import annotations

import re

from panel_gateway.lan_controls import compile_lan_controls
from tests.conftest import KNOWN, unknown_to_the_client
from tests.test_device_controls import SCENE, device_approval, device_grant
from tests.test_entry_commands import entries
from tests.test_garage_stop import private as entry_approval
from tests.test_lan_controls import identities
from tests.test_room_details import compiled


def spelled_out(pattern: str) -> set[str]:
    """Every word of a pattern made of letters, ``|``, groups and ``(...)?``."""
    def alternatives(at: int) -> tuple[set[str], int]:
        found: set[str] = set()
        current = {""}
        while at < len(pattern) and pattern[at] != ")":
            if pattern[at] == "|":
                found, current, at = found | current, {""}, at + 1
                continue
            part, at = alternatives(at + 1) if pattern[at] == "(" else ({pattern[at]}, at)
            at += 1
            if pattern[at : at + 1] == "?":
                part, at = part | {""}, at + 1
            current = {head + tail for head in current for tail in part}
        return found | current, at

    return alternatives(0)[0]


def test_the_client_knows_every_command_and_no_other() -> None:
    granted = device_approval()["device_grants"] + [device_grant(SCENE, ["scene_activate"])]
    policies = compiled(device_grants=granted).policy, compile_lan_controls(entries(), identities(), entry_approval(), garage_stop=True).policy
    sent = {action_id.split(".")[1] for policy in policies for action_id in policy.actions}
    # The gateway describes each ``key_`` itself, so the client knows only what such a name looks like.
    described = {name for name in sent if name.startswith("key_")}
    plain, end = KNOWN.rsplit("|", 1)
    assert end == "key_[a-z_]+" and described and all(re.fullmatch(end, name) for name in described)
    assert sent - described == spelled_out(plain), "a command in only one of the two lists"


def test_a_command_that_the_client_lacks_is_named() -> None:
    item = "item_" + "a" * 24
    assert unknown_to_the_client({item + ".level", item + ".levels", item + ".vent", "lamp.set"}) == {"levels", "vent"}
    assert spelled_out("(un)?lock|(open|stop)_door|tilt(_(open|close))?") == {
        "lock", "unlock", "open_door", "stop_door", "tilt", "tilt_open", "tilt_close",
    }
