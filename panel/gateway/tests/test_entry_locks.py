"""Read-only Home entry lock projection with synthetic bindings and readings."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.connected import load_policy, project_view
from tests.test_connected import _item, binding

_LOCKS = tuple(f"lock.synthetic_gate_{slot}" for slot in "abcd")
_EXPECTED_UNLOCKED = _LOCKS[-1]
_OTHER_LOCK = "lock.synthetic_other_gate"
_STATUS = "input_text.synthetic_lock_status"
_CONTACT = "binary_sensor.synthetic_gate_contact"


@pytest.fixture
def entry_binding(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", dict(zip(
        _LOCKS, ("locked", "locked", "locked", "unlocked"), strict=True,
    )))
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
