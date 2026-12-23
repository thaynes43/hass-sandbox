"""Entry operations are opt-in, state-specific and confirmed only on arrival."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.access_commands import compile_entry_commands
from panel_gateway.policy import PolicyError, ServiceCall
from tests.test_room_device_policy import binding, grant

LOCK = "lock.fixture_front"
DOOR = "cover.fixture_garage"


def entries() -> dict[str, Any]:
    data = binding()
    for entity, group, attrs in ((LOCK, "locks", []), (DOOR, "garage", ["device_class"])):
        data["views"]["home"].append({
            "id": grant(entity, "home")["key"], "entity": entity, "group": group,
            "label": "Fixture entry", "attributes": attrs,
        })
    return data


@pytest.mark.parametrize(("entity", "op", "service", "initial", "moving", "result"), [
    (LOCK, "lock", "lock", "unlocked", "locking", "locked"),
    (LOCK, "unlock", "unlock", "locked", "unlocking", "unlocked"),
    (DOOR, "open_door", "open_cover", "closed", "opening", "open"),
    (DOOR, "close_door", "close_cover", "open", "closing", "closed"),
])
def test_arrival_only(entity: str, op: str, service: str, initial: str, moving: str, result: str) -> None:
    raw = grant(entity, "home")
    policy = compile_entry_commands(entries(), [raw])
    action = policy.actions[raw["key"] + "." + op]
    assert len(policy.actions) == 2
    assert action.service_call({}) == ServiceCall(entity.partition(".")[0], service, entity)
    assert action.require_context and action.reserve_target and action.confirm_state
    assert action.permits({}, initial)
    for invalid in (None, "", "unavailable", moving, *(("unknown", "jammed", result) if entity == DOOR else ())):
        assert not action.permits({}, invalid)
    assert action.admits({}, {"state": initial, "attributes": {"device_class": "garage"}})
    if entity == DOOR:
        assert not action.admits({}, {"state": initial, "attributes": {"device_class": "shade"}})
        assert not action.admits({}, {"state": initial, "attributes": {}})
    assert not action.confirm({}, {"state": moving})
    assert action.confirm({}, {"state": result})
    with pytest.raises(PolicyError):
        action.validate_args({"entity_id": "other"})


@pytest.mark.parametrize(("op", "initial", "result"), [("lock", "unlocked", "locked"), ("unlock", "locked", "unlocked")])
def test_a_lock_that_may_stand_either_way_can_be_sent_either_way(op: str, initial: str, result: str) -> None:
    raw = grant(LOCK, "home")
    policy = compile_entry_commands(entries(), [raw])
    action, item = policy.actions[raw["key"] + "." + op], policy.features[raw["key"]]
    assert action.same_state and action.allow_unknown

    def takes(state: str, pending: str | None = None) -> bool:
        value = item.value({LOCK: state}) | ({"pending": pending} if pending else {})
        return action.permits({}, state) and action.admits({}, value)

    for state in (initial, "jammed", "open", "unknown"):
        assert takes(state)
        assert takes(state, "error")
    # The state it already reports, only where its last request failed.
    assert not takes(result)
    assert not takes(result, "locking") and not takes(result, "unlocking")
    assert takes(result, "error")
    for state in ("unavailable", "", "locking", "unlocking", "opening", "Locked"):
        assert not takes(state) and not takes(state, "error")
    assert action.settled is None, "acceptance alone never proves where a bolt is"


def test_no_implicit_or_malformed_entry_grants() -> None:
    raw = grant(LOCK, "home")
    assert not compile_entry_commands(entries(), []).actions
    malformed: object
    for malformed in (None, {}, [None], [raw, raw], [grant()], [raw | {"view": "rooms/entrance"}],
                      [raw | {"entity": DOOR}], [raw | {"actions": ["unlock"]}]):
        with pytest.raises(PolicyError):
            compile_entry_commands(entries(), malformed)
