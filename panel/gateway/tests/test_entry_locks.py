"""Read-only Home entry lock projection with synthetic bindings and readings."""

from __future__ import annotations

import logging
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.connected import load_policy, project_view
from panel_gateway.entry_locks import FAILURE_LIMIT, REQUEST_LIMIT
from panel_gateway.gateway import Gateway
from panel_gateway.policy import PolicyError
from panel_gateway.server import create_app
from tests.harness import Harness, async_test
from tests.test_connected import _item, binding

_LOCKS = tuple(f"lock.synthetic_gate_{slot}" for slot in "abcd")
_EXPECTED_UNLOCKED = _LOCKS[-1]
_OTHER_LOCK = "lock.synthetic_other_gate"
_STATUS = "input_text.synthetic_lock_status"
_HELPERS = tuple(f"input_select.synthetic_gate_{slot}_pending" for slot in "abcd")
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


_NOW = 1_700_000_000  # Both HA's change times and the gateway's wall clock start here.


@pytest.fixture
def house(entry_binding: dict[str, Any]) -> dict[str, Any]:
    entry_binding["views"]["home"] += [*_locks(_LOCKS), *_helpers()]
    entry_binding["views"]["rooms/entrance"].append(_item("entrance_gate", _LOCKS[3], "doors", label="Gate 3"))
    entry_binding["views"]["rooms/driveway-garage"].append(_item("driveway_gate", _LOCKS[1], "doors", label="Gate 1"))
    return entry_binding


class House:
    """A gateway beside a mock HA whose change times follow the same clock."""

    def __init__(self, data: dict[str, Any], **states: str) -> None:
        rest = {**dict.fromkeys(_LOCKS[:-1], "locked"), _EXPECTED_UNLOCKED: "unlocked", **dict.fromkeys(_HELPERS, "idle")}
        self.h = Harness(states=rest | {self.named(key): value for key, value in states.items()}, policy=load_policy(data))
        self.h.ha.last_changed = dict.fromkeys(self.h.ha.states, _NOW)
        self.restart()

    @staticmethod
    def named(key: str) -> str:
        """``lock_a`` or ``ask_a``."""
        kind, slot = key.split("_")
        return {"lock": _LOCKS, "ask": _HELPERS}[kind]["abcd".index(slot)]

    def restart(self) -> None:
        """A new gateway beside the same HA, with nothing remembered."""
        h = self.h
        h.gateway = Gateway(
            h.config, transport=h.ha, clock=h.clock, rng=random.Random(7),
            wall=lambda: datetime.fromtimestamp(self.at, UTC),
        )
        h.app = create_app(h.gateway)

    @property
    def at(self) -> int:
        return _NOW + int(self.h.clock.now())

    async def wait(self, seconds: float) -> None:
        """Pass time as the open displays do: each answers every heartbeat."""
        for _ in range(int(seconds)):
            await self.h.clock.advance(1)
            for client in self.h.clients:
                for message in client.drain():
                    if message["type"] == "heartbeat":
                        await client.send(message)

    async def say(self, *, at: int | None = None, **states: str) -> None:
        for key, state in states.items():
            entity, moment = self.named(key), self.at if at is None else at
            self.h.ha.states[entity], self.h.ha.last_changed[entity] = state, moment
            self.h.ha.push_raw_event({"c": {entity: {"+": {"s": state, "lc": moment}}}})
        await self.h.clock.advance(0)

    def row(self, slot: str = "a", view: str = "home") -> tuple[object, object]:
        entity = self.named(f"lock_{slot}")
        key = next(key for key, lock in self.h.gateway.locks.views[view] if lock == entity)
        row = self.h.gateway.project(view)[key]
        assert "last_changed" not in row["attributes"], "an outage makes that time wrong"
        return row["state"], row.get("pending")


@asynccontextmanager
async def at_home(data: dict[str, Any], **states: str) -> AsyncIterator[House]:
    house = House(data, **states)
    async with house.h as h:
        client = await h.client(view="home")
        client.drain()
        yield house


@async_test
async def test_a_request_shows_until_the_lock_arrives(house: dict[str, Any]) -> None:
    async with at_home(house) as home:
        assert home.row() == ("locked", None)
        await home.say(ask_a="unlocking")
        assert home.row() == ("locked", "unlocking")
        assert [home.row(slot) for slot in "bcd"] == [("locked", None), ("locked", None), ("unlocked", None)]
        for state in ("jammed", "unlocking", "unavailable", "unknown"):  # Each says more by itself.
            await home.say(lock_a=state)
            assert home.row()[1] is None, state
        await home.say(lock_a="unlocked")
        assert home.row() == ("unlocked", None)
        # The helper was never reset. Its request is done, so a later change is only a reading.
        await home.say(lock_a="locked")
        assert home.row() == ("locked", None)


@pytest.mark.parametrize(("word", "stands"), [("unlocking", "locked"), ("locking", "unlocked")])
@async_test
async def test_a_request_older_than_its_limit_has_failed(house: dict[str, Any], word: str, stands: str) -> None:
    async with at_home(house, lock_a=stands) as home:
        await home.say(ask_a=word)
        await home.wait(REQUEST_LIMIT - 1)
        assert home.row() == (stands, word)
        await home.wait(1)
        assert home.row() == (stands, "error")


@pytest.mark.parametrize(("age", "expected"), [
    (0, "unlocking"), (REQUEST_LIMIT - 1, "unlocking"), (REQUEST_LIMIT, "error"), (3 * 3600, None), (-30, "unlocking"),
])
@async_test
async def test_a_request_is_dated_by_the_helper_when_the_gateway_starts(
    house: dict[str, Any], age: float, expected: str | None,
) -> None:
    home = House(house, ask_a="unlocking")
    home.h.ha.last_changed[_HELPERS[0]] = _NOW - int(age)
    async with home.h as h:
        await h.client(view="home")
        assert home.row() == ("locked", expected)


@async_test
async def test_a_request_without_a_time_has_failed(house: dict[str, Any]) -> None:
    async with at_home(house) as home:
        home.h.ha.push_raw_event({"c": {_HELPERS[0]: {"+": {"s": "unlocking"}}}})
        await home.h.clock.advance(0)
        assert home.row() == ("locked", "error")


@async_test
async def test_displays_learn_of_the_failure_without_a_new_event(house: dict[str, Any]) -> None:
    async with at_home(house) as home:
        views = {"home": "locks_gate_0", "rooms/driveway-garage": "driveway_gate"}
        clients = {"home": home.h.clients[0], "rooms/driveway-garage": await home.h.client(view="rooms/driveway-garage")}
        await home.say(ask_a="unlocking", ask_b="unlocking")
        for client in clients.values():
            client.drain()
        sent: dict[str, list[object]] = {view: [] for view in views}
        for _ in range(int(REQUEST_LIMIT) + 1):
            for view, client in clients.items():
                for message in await home.h.tick(client, 0.5, step=0.5):
                    if message["type"] == "diff" and views[view] in message["changes"]:
                        sent[view].append(message["changes"][views[view]].get("pending"))
        assert sent == {"home": ["error"], "rooms/driveway-garage": ["error"]}


@async_test
async def test_only_a_change_a_new_request_or_the_limit_clears_a_failure(house: dict[str, Any]) -> None:
    async def failed(home: House) -> None:
        await home.say(ask_a="unlocking")
        await home.wait(60)
        await home.say(ask_a="error")
        assert home.row() == ("locked", "error")

    async with at_home(house) as home:
        await failed(home)
        # The cloud drops all four and brings them back. HA dates the return, but nothing moved.
        await home.wait(60)
        await home.say(lock_a="unavailable", lock_b="unavailable", lock_c="unavailable", lock_d="unavailable")
        assert home.row() == (None, None)
        await home.wait(60)
        await home.say(lock_a="locked", lock_b="locked", lock_c="locked", lock_d="unlocked")
        assert home.row() == ("locked", "error")
        await home.say(lock_b="unlocked")
        assert home.row() == ("locked", "error"), "another lock's change is not this one's"
        await home.say(lock_a="unlocking")
        await home.say(lock_a="locked")
        assert home.row() == ("locked", "error"), "it tried and fell back"
        await home.say(lock_a="unlocked")
        assert home.row() == ("unlocked", None)
        await home.say(lock_a="locked")
        assert home.row() == ("locked", None), "the helper still says error"
    async with at_home(house) as home:
        await failed(home)
        await home.say(ask_a="unlocking")
        assert home.row() == ("locked", "unlocking")
    async with at_home(house) as home:
        await failed(home)
        await home.wait(FAILURE_LIMIT - 1)
        assert home.row() == ("locked", "error")
        await home.wait(1)
        assert home.row() == ("locked", None)
    async with at_home(house) as home:
        await failed(home)
        await home.say(ask_a="idle")
        assert home.row() == ("locked", None)


@pytest.mark.parametrize("word", ["unlocking", "error"])
@async_test
async def test_a_home_assistant_restart_neither_clears_nor_renews_a_request(house: dict[str, Any], word: str) -> None:
    async with at_home(house) as home:
        await home.say(ask_a=word)
        home.h.ha.go_down()
        await home.wait(20)
        home.h.ha.up = True
        # HA restores the helper with the time of its start. The locks come back later.
        home.h.ha.states[_LOCKS[0]] = "unavailable"
        home.h.ha.last_changed.update(dict.fromkeys(home.h.ha.states, home.at))
        await home.wait(40)
        await home.say(lock_a="locked")
        assert home.row() == ("locked", word)
        await home.wait(REQUEST_LIMIT - 60)
        assert home.row() == ("locked", "error")
        await home.wait(FAILURE_LIMIT)
        assert home.row() == ("locked", None)


@async_test
async def test_a_change_and_a_failure_missed_together_are_read_in_order(house: dict[str, Any]) -> None:
    for moved, reported in ((10, None), (-10, "error")):
        async with at_home(house) as home:
            home.h.ha.go_down()
            await home.wait(20)
            home.h.ha.states |= {_LOCKS[0]: "unlocked", _HELPERS[0]: "error"}
            home.h.ha.last_changed |= {_HELPERS[0]: home.at, _LOCKS[0]: home.at + moved}
            home.h.ha.up = True
            await home.wait(60)
            assert home.row() == ("unlocked", reported)


@async_test
async def test_a_helper_that_disappears_is_logged_once_with_counts_only(
    house: dict[str, Any], caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        async with at_home(house) as home:
            home.h.ha.push_raw_event({"r": [_HELPERS[0]]})
            await home.wait(59)
            assert home.row() == ("locked", None)
            assert not caplog.records
            for _ in range(3):
                await home.wait(60)
                assert home.row() == ("locked", None), "the card does not alarm anybody for it"
    noted = [record.getMessage() for record in caplog.records if "lock" in record.getMessage()]
    assert noted == ["Home locks: 4 with a pending helper, 1 of them no longer reported"]


def test_a_request_helper_must_be_bound_once_in_the_same_group(entry_binding: dict[str, Any]) -> None:
    base = entry_binding["views"]["home"]
    for extra in (
        _locks(_LOCKS),
        [*_locks(_LOCKS), _item("elsewhere", _HELPERS[0], "garage")],
        [*_locks(_LOCKS), *_helpers()[:1], _item("again", _HELPERS[0], "locks")],
        [*_locks(_LOCKS, "garage"), *_helpers()],
    ):
        entry_binding["views"]["home"] = [*base, *extra]
        policy = load_policy(entry_binding)
        assert not any(getattr(feature, "pending_helper", None) for feature in policy.features.values())
        bound = {item["entity"] for items in entry_binding["views"].values() for item in items}
        assert policy.entity_ids <= bound, "nothing outside the binding is ever read"
        assert not policy.actions and not policy.allowed_calls


@pytest.mark.parametrize("missing", range(4))
@async_test
async def test_a_missing_or_renamed_lock_leaves_the_other_three_their_requests(
    entry_binding: dict[str, Any], missing: int,
) -> None:
    gone = _LOCKS[missing]
    present = tuple(_OTHER_LOCK if lock == gone else lock for lock in _LOCKS)
    base = entry_binding["views"]["home"]
    for locks in ([i for i in _locks(present) if i["entity"] != _OTHER_LOCK], _locks(present)):
        entry_binding["views"]["home"] = [*base, *locks, *_helpers()]
        for word in ("unlocking", "error"):
            home = House(entry_binding, lock_d="locked", **{f"ask_{slot}": word for slot in "abcd"})
            home.h.ha.states[_OTHER_LOCK] = "locked"
            async with home.h as h:
                await h.client(view="home")
                model = h.gateway.project("home")
            assert {key: row["pending"] for key, row in model.items() if "pending" in row} == {
                f"locks_gate_{i}": word for i in range(4) if i != missing
            }
            # The card may not call three doors the whole house.
            assert all("expectUnlocked" not in row for row in model.values())


def test_the_upstream_dates_only_the_entry_locks_and_no_view_depends_on_a_helper(house: dict[str, Any]) -> None:
    house["views"]["home"] += [_item("other_gate", _OTHER_LOCK, "locks")]
    policy = load_policy(house)
    assert policy.last_changed_entities == {*_LOCKS}
    assert not policy.entity_ids & {*_HELPERS}
    assert connected.lock_helpers(policy) == dict(zip(_LOCKS, _HELPERS, strict=True))
    assert connected.home_lock_counts(policy) == (4, 4, 4)
    # A helper without its lock stays the plain item it was bound as.
    house["views"]["home"] = [item for item in house["views"]["home"] if item["entity"] != _LOCKS[0]]
    assert load_policy(house).entity_ids & {*_HELPERS} == {_HELPERS[0]}
    house["views"]["home"][-1]["id"] = "asked_1"  # an id that a paired helper already has
    with pytest.raises(PolicyError, match="duplicate_id"):
        load_policy(house)


@pytest.mark.parametrize("how", ["refused", "missing", "silent"])
@async_test
async def test_no_view_waits_for_the_request_helpers(
    house: dict[str, Any], how: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = House(house, ask_a="unlocking")
    ha, answer = home.h.ha, home.h.ha.handle
    asked: list[list[str]] = []

    def handle(conn: Any, message: dict[str, Any]) -> None:
        ids = message.get("entity_ids") or []
        if message.get("type") != "subscribe_entities" or not {*ids} & {*_HELPERS}:
            return answer(conn, message)
        asked.append(ids)
        if how == "refused":
            conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "unauthorized"}})
        elif how == "missing":
            answer(conn, message)

    monkeypatch.setattr(ha, "handle", handle)
    if how == "missing":
        for helper in _HELPERS:
            del ha.states[helper]
    rows = {"home": "locks_gate_0", "rooms/driveway-garage": "driveway_gate", "rooms/entrance": "entrance_gate"}
    with caplog.at_level(logging.WARNING):
        async with home.h as h:
            client = await h.client(view="home")
            for number, (view, key) in enumerate(rows.items()):
                if number:
                    await client.send({"type": "view", "viewId": view, "requestId": f"view-{number}"})
                await h.clock.advance(0)
                snapshot = [m for m in client.drain() if m["type"] == "snapshot"][-1]
                assert snapshot["available"] is True, view
                assert snapshot["model"][key]["state"] == ("unlocked" if view == "rooms/entrance" else "locked")
                assert "pending" not in snapshot["model"][key]
            await home.wait(180)
            assert h.gateway.upstream.available and h.gateway.upstream.reconnects == 0
            assert len(ha.connections) == 1 and asked == [sorted(_HELPERS)], "asked once, and never again"
            assert not any(set(ids or ()) & {*_HELPERS} for ids in ha.subscriptions if ids not in asked)
            assert home.row("d", "rooms/entrance") == ("unlocked", None)
    noted = [record.getMessage() for record in caplog.records if "lock" in record.getMessage()]
    assert noted == ["Home locks: 4 with a pending helper, 4 of them no longer reported"]


@async_test
async def test_the_helpers_are_read_only_while_a_lock_is_on_a_screen(house: dict[str, Any]) -> None:
    async with at_home(house) as home:
        upstream, client = home.h.gateway.upstream, home.h.clients[0]
        assert sorted(_HELPERS) in home.h.ha.active_scopes()
        await home.say(ask_b="unlocking")
        # A display that opened Home can go back to it at once, so its locks stay complete behind any room.
        await client.send({"type": "view", "viewId": "rooms/primary", "requestId": "behind"})
        await home.wait(1)
        assert sorted(_HELPERS) in home.h.ha.active_scopes()
        await client.disconnect()
        # One that never opened it reads them only beside a lock.
        client = await home.h.client(view="rooms/primary", request_id="room-only")
        for number, (view, read) in enumerate((("rooms/primary", False), ("rooms/entrance", True), ("rooms/primary", False), ("rooms/driveway-garage", True))):
            if number:
                await client.send({"type": "view", "viewId": view, "requestId": f"view-{number}"})
            await home.wait(1)
            assert client.close_code is None
            assert (sorted(_HELPERS) in home.h.ha.active_scopes()) is read, view
            assert bool(upstream.optional) is read
        assert home.row("b", "rooms/driveway-garage") == ("locked", "unlocking"), "it is still the same request"
