"""Read-only Home entry lock projection with synthetic bindings and readings."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.connected import load_policy, project_view
from panel_gateway.policy import LAST_CHANGED_MARKER
from tests.harness import Harness, async_test
from tests.test_connected import _item, binding

_LOCKS = tuple(f"lock.synthetic_gate_{slot}" for slot in "abcd")
_EXPECTED_UNLOCKED = _LOCKS[-1]
_OTHER_LOCK = "lock.synthetic_other_gate"
_STATUS = "input_text.synthetic_lock_status"
_HELPERS = tuple(f"input_select.synthetic_gate_{slot}_pending" for slot in "abcd")
_EARLY, _LATE = 1_700_000_000, 1_700_000_060
_CONTACT = "binary_sensor.synthetic_gate_contact"


@pytest.fixture
def entry_binding(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", dict(zip(
        _LOCKS, ("locked", "locked", "locked", "unlocked"), strict=True,
    )))
    monkeypatch.setattr(connected, "_ENTRY_LOCK_PENDING", dict(zip(_LOCKS, _HELPERS, strict=True)))
    return binding()


def _locks(entities: tuple[str, ...], group: str = "locks") -> list[dict[str, Any]]:
    return [_item(f"{group}_gate_{i}", entity, group, label=f"Gate {i}") for i, entity in enumerate(entities)]


@pytest.mark.parametrize("reported", ["locked", "unlocked", "jammed", "unknown", "unavailable", None])
def test_expectation_does_not_change_the_lock_reading(entry_binding: dict[str, Any], reported: str | None) -> None:
    entry_binding["views"]["home"] += list(reversed(_locks(_LOCKS)))
    policy = load_policy(entry_binding)
    states = dict.fromkeys(_LOCKS[:-1], "locked")
    if reported is not None:
        states[_EXPECTED_UNLOCKED] = reported

    model = project_view(policy, "home", states, {})

    expected = None if reported in ("unknown", "unavailable") else reported
    assert {key: reading["expectUnlocked"] for key, reading in model.items() if "expectUnlocked" in reading} == {
        "locks_gate_3": True,
    }
    row = model["locks_gate_3"]
    assert row["state"] == expected and row["attributes"] == {}
    assert row.get("unknown", False) is (reported == "unknown")
    assert all(entity not in repr(model) for entity in _LOCKS)
    assert not policy.actions and not policy.allowed_calls


def test_status_helper_and_contact_do_not_count_as_locks(entry_binding: dict[str, Any]) -> None:
    entry_binding["views"]["home"] += [
        *_locks(_LOCKS),
        _item("lock_status", _STATUS, "locks"),
        _item("gate_contact", _CONTACT, "locks", ["device_class"]),
    ]
    model = project_view(load_policy(entry_binding), "home", {_STATUS: "All OK", _CONTACT: "off"}, {
        _CONTACT: {"device_class": "door"},
    })

    assert model["locks_gate_3"]["expectUnlocked"] is True
    assert model["lock_status"]["state"] == "All OK"
    assert model["gate_contact"]["attributes"] == {"device_class": "door"}
    assert all("expectUnlocked" not in model[key] for key in ("lock_status", "gate_contact"))


@pytest.mark.parametrize("entities", [
    pytest.param(_LOCKS[1:], id="missing"),
    pytest.param((*_LOCKS[1:], _EXPECTED_UNLOCKED), id="duplicate-with-missing"),
    pytest.param((*_LOCKS, _EXPECTED_UNLOCKED), id="duplicate"),
    pytest.param((*_LOCKS, _OTHER_LOCK), id="additional-lock"),
    pytest.param((*_LOCKS[:2], _OTHER_LOCK, _EXPECTED_UNLOCKED), id="replacement-with-same-label"),
])
def test_inexact_lock_set_uses_generic_projection(entry_binding: dict[str, Any], entities: tuple[str, ...]) -> None:
    entry_binding["views"]["home"] += _locks(entities)
    model = project_view(load_policy(entry_binding), "home", {_EXPECTED_UNLOCKED: "unlocked"}, {})

    assert any(row["state"] == "unlocked" for row in model.values())
    assert all("expectUnlocked" not in row for row in model.values())


def test_matching_lock_in_another_view_does_not_receive_expectation(entry_binding: dict[str, Any]) -> None:
    entry_binding["views"]["home"] += _locks(_LOCKS)
    entry_binding["views"]["rooms/entrance"] += _locks(_LOCKS, "doors")
    policy = load_policy(entry_binding)
    states = {_EXPECTED_UNLOCKED: "unlocked"}

    assert project_view(policy, "home", states, {})["locks_gate_3"]["expectUnlocked"] is True
    room = project_view(policy, "rooms/entrance", states, {})
    assert room["doors_gate_3"]["state"] == "unlocked"
    assert all("expectUnlocked" not in row for row in room.values())


def test_lock_in_another_home_group_cannot_complete_the_set(entry_binding: dict[str, Any]) -> None:
    entry_binding["views"]["home"] += _locks(_LOCKS[1:]) + _locks(_LOCKS[:1], "garage")
    model = project_view(load_policy(entry_binding), "home", {_EXPECTED_UNLOCKED: "unlocked"}, {})

    assert model["locks_gate_2"]["state"] == "unlocked"
    assert all("expectUnlocked" not in row for row in model.values())


def _helpers() -> list[dict[str, Any]]:
    return [_item(f"asked_{i}", entity, "locks", label=f"Gate {i} request") for i, entity in enumerate(_HELPERS)]


def _asked(
    entry_binding: dict[str, Any], state: str | None, request: str | None,
    moved: object = _EARLY, asked: object = _EARLY,
) -> dict[str, Any]:
    """The first gate's reading, with the other three as expected and at rest."""
    entry_binding["views"]["home"] += [*_locks(_LOCKS), *_helpers()]
    states = {**dict.fromkeys(_LOCKS[:-1], "locked"), _EXPECTED_UNLOCKED: "unlocked", **dict.fromkeys(_HELPERS, "idle")}
    for entity, value in ((_LOCKS[0], state), (_HELPERS[0], request)):
        states.pop(entity)
        if value is not None:
            states[entity] = value
    attributes = {_LOCKS[0]: {LAST_CHANGED_MARKER: moved}, _HELPERS[0]: {LAST_CHANGED_MARKER: asked}}
    model = load_policy(entry_binding).project("home", states, attributes)
    assert all("pending" not in model[key] for key in model if key != "locks_gate_0")
    assert all(entity not in repr(model) for entity in (*_LOCKS, *_HELPERS))
    return dict(model["locks_gate_0"])


@pytest.mark.parametrize(("state", "request_", "expected"), [
    ("locked", "unlocking", "unlocking"),
    ("unlocked", "locking", "locking"),
    ("locked", "error", "error"),
    ("unlocked", "error", "error"),
    # Arrived: the request is over before the helper is reset.
    ("unlocked", "unlocking", None),
    ("locked", "locking", None),
    ("locked", "idle", None),
    # The lock's own fault, movement or silence says more than the request.
    ("jammed", "error", None),
    ("unlocking", "unlocking", None),
    ("unavailable", "error", None),
    ("unknown", "unlocking", None),
    (None, "unlocking", None),
    # Only the three known words are passed on.
    ("locked", "unavailable", None),
    ("locked", "Something else", None),
    ("locked", None, None),
])
def test_a_request_shows_until_the_lock_arrives(
    entry_binding: dict[str, Any], state: str | None, request_: str | None, expected: str | None,
) -> None:
    row = _asked(entry_binding, state, request_)
    assert row.get("pending") == expected
    assert row["state"] == (None if state in ("unavailable", "unknown") else state), "the reading itself never changes"


@pytest.mark.parametrize(("moved", "asked", "expected"), [
    (_EARLY, _LATE, "error"),
    (_LATE, _LATE, "error"),
    (_LATE, _EARLY, None),
    (None, _LATE, "error"),
    (_LATE, None, "error"),
    ("later", True, "error"),
])
def test_an_error_ends_when_the_lock_changes_after_it(
    entry_binding: dict[str, Any], moved: object, asked: object, expected: str | None,
) -> None:
    assert _asked(entry_binding, "locked", "error", moved, asked).get("pending") == expected


def test_a_request_helper_must_be_bound_once_in_the_same_group(entry_binding: dict[str, Any]) -> None:
    states = {**dict.fromkeys(_LOCKS, "locked"), **dict.fromkeys(_HELPERS, "error")}
    base = entry_binding["views"]["home"]
    for extra in (
        _locks(_LOCKS),
        [*_locks(_LOCKS), _item("elsewhere", _HELPERS[0], "garage")],
        [*_locks(_LOCKS), *_helpers()[:1], _item("again", _HELPERS[0], "locks")],
        [*_locks(_LOCKS, "garage"), *_helpers()],
    ):
        entry_binding["views"]["home"] = [*base, *extra]
        policy = load_policy(entry_binding)
        assert all("pending" not in row for row in project_view(policy, "home", states, {}).values())
        bound = {item["entity"] for items in entry_binding["views"].values() for item in items}
        assert policy.entity_ids <= bound, "nothing outside the binding is ever read"
        assert not policy.actions and not policy.allowed_calls


@pytest.mark.parametrize("missing", range(4))
def test_a_missing_or_renamed_lock_leaves_the_other_three_their_requests(
    entry_binding: dict[str, Any], missing: int,
) -> None:
    gone = _LOCKS[missing]
    present = tuple(_OTHER_LOCK if lock == gone else lock for lock in _LOCKS)
    states = {**dict.fromkeys(_LOCKS, "locked"), _OTHER_LOCK: "locked", **dict.fromkeys(_HELPERS, "idle")}
    base = entry_binding["views"]["home"]
    for locks in ([i for i in _locks(present) if i["entity"] != _OTHER_LOCK], _locks(present)):
        entry_binding["views"]["home"] = [*base, *locks, *_helpers()]
        policy = load_policy(entry_binding)
        for request in ("unlocking", "error"):
            model = project_view(policy, "home", {**states, **dict.fromkeys(_HELPERS, request)}, {})
            assert {key: row["pending"] for key, row in model.items() if "pending" in row} == {
                f"locks_gate_{i}": request for i in range(4) if i != missing
            }
            # The card may not call three doors the whole house.
            assert all("expectUnlocked" not in row for row in model.values())


def test_only_the_entry_locks_carry_change_times(entry_binding: dict[str, Any]) -> None:
    row = _asked(entry_binding, "locked", "idle", _LATE)
    assert row["attributes"] == {"last_changed": "2023-11-14T22:14:20Z"}
    policy = load_policy(entry_binding)
    assert policy.last_changed_entities == {*_LOCKS, *_HELPERS}
    entry_binding["views"]["home"] = [i for i in entry_binding["views"]["home"] if i["entity"] != _LOCKS[1]]
    entry_binding["views"]["home"] += [_item("other_gate", _OTHER_LOCK, "locks")]
    assert load_policy(entry_binding).last_changed_entities == {*_LOCKS, *_HELPERS} - {_LOCKS[1]}


@async_test
async def test_the_gateway_follows_a_request_from_asked_to_failed_to_recovered() -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", dict(zip(
            _LOCKS, ("locked", "locked", "locked", "unlocked"), strict=True,
        )))
        patch.setattr(connected, "_ENTRY_LOCK_PENDING", dict(zip(_LOCKS, _HELPERS, strict=True)))
        data = binding()
        data["views"]["home"] += [*_locks(_LOCKS), *_helpers()]
        states = {**dict.fromkeys(_LOCKS[:-1], "locked"), _EXPECTED_UNLOCKED: "unlocked", **dict.fromkeys(_HELPERS, "idle")}
        h = Harness(states=states, policy=load_policy(data))
    h.ha.last_changed = dict.fromkeys((*_LOCKS, *_HELPERS), _EARLY)
    async with h:
        c = await h.client(view="home")
        c.drain()

        async def after(entity: str, state: str, at: int) -> tuple[object, object, object]:
            h.ha.push_raw_event({"c": {entity: {"+": {"s": state, "lc": at}}}})
            await h.clock.advance(0)
            c.drain()
            row = h.gateway.project("home")["locks_gate_0"]
            return row["state"], row.get("pending"), row["attributes"].get("last_changed")

        first, late = "2023-11-14T22:13:20Z", "2023-11-14T22:15:20Z"
        assert await after(_HELPERS[0], "unlocking", _EARLY) == ("locked", "unlocking", first)
        assert await after(_HELPERS[0], "error", _LATE) == ("locked", "error", first)
        # Another lock's change does not clear it.
        assert await after(_LOCKS[1], "unlocked", _LATE + 60) == ("locked", "error", first)
        # The lock then moves by hand or from a panel, which never resets the wall's helper.
        assert await after(_LOCKS[0], "unlocked", _LATE + 60) == ("unlocked", None, late)
        assert await after(_HELPERS[0], "locking", _LATE + 60) == ("unlocked", "locking", late)
        assert await after(_LOCKS[0], "unavailable", _LATE + 60) == (None, None, None)
        assert await after(_LOCKS[0], "jammed", _LATE + 60) == ("jammed", None, late)
