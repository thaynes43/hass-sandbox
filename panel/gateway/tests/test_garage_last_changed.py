"""Home garage covers carry HA's last-changed time from the compact top-level ``lc`` (OP1291).

Contract OP1043 H4p. Every binding here is synthetic: invented entity IDs and labels.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

import pytest

from panel_gateway.connected import VIEW_IDS, last_changed_text, load_policy
from panel_gateway.policy import LAST_CHANGED_MARKER, last_changed_seconds
from tests.harness import Harness, async_test, of_type

DOOR = "cover.synthetic_garage_door"
OTHER_DOOR = "cover.synthetic_side_door"
TILT = "binary_sensor.synthetic_garage_tilt"
LOCK = "lock.synthetic_front"
SHADE = "cover.synthetic_shade"
LIGHT = "light.synthetic_lamp"

LC = 1_765_000_000.9  # 2025-12-06T05:46:40Z; the fraction is truncated
LC_TEXT = "2025-12-06T05:46:40Z"
LC2 = 1_765_003_600
LC2_TEXT = "2025-12-06T06:46:40Z"


def _item(fid: str, entity: str, group: str, attributes: list[str] | None = None) -> dict[str, Any]:
    return {"id": fid, "entity": entity, "label": f"Item {fid}", "group": group, "attributes": attributes or []}


def binding() -> dict[str, Any]:
    views: dict[str, list[dict[str, Any]]] = {
        "home": [
            _item("door", DOOR, "garage", ["current_position"]),
            _item("side", OTHER_DOOR, "garage"),
            _item("tilt", TILT, "garage"),
            _item("lock", LOCK, "locks"),
        ],
        "rooms/driveway-garage": [_item("room_door", DOOR, "covers", ["current_position"]), _item("shade", SHADE, "covers")],
    }
    for n, view_id in enumerate(VIEW_IDS[1:], start=10):
        views.setdefault(view_id, [_item(f"lamp_{n}", LIGHT, "lights")])
    return {"version": 1, "views": views}


def _harness() -> Harness:
    states = {DOOR: "closed", OTHER_DOOR: "open", TILT: "off", LOCK: "locked", SHADE: "open", LIGHT: "on"}
    h = Harness(states=states, policy=load_policy(binding()))
    h.ha.attributes = {DOOR: {"current_position": 0}}
    h.ha.last_changed = {DOOR: LC, OTHER_DOOR: LC2, TILT: LC, LOCK: LC, SHADE: LC, LIGHT: LC}
    return h


async def _door(h: Harness, c: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Push one compact event; return the door's attributes as the gateway now projects them."""
    h.ha.push_raw_event(event)
    await h.clock.advance(0)
    c.drain()
    attrs: dict[str, Any] = h.gateway.project("home")["door"]["attributes"]
    return attrs


# --- validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (LC, 1_765_000_000),
        (1_765_000_000, 1_765_000_000),
        (946_684_800, 946_684_800),
        (4_102_444_799.9, 4_102_444_799),
        (True, None),
        (False, None),
        (0, None),
        (-LC, None),
        (946_684_799.9, None),
        (4_102_444_800, None),
        (LC * 1000, None),  # milliseconds
        (10**400, None),
        (math.nan, None),
        (math.inf, None),
        ("1765000000", None),
        ("2025-12-06T05:46:40Z", None),
        (None, None),
        ([LC], None),
        ({"lc": LC}, None),
    ],
)
def test_only_plausible_epoch_seconds_are_accepted(raw: object, expected: int | None) -> None:
    assert last_changed_seconds(raw) == expected
    text = None if expected is None else datetime.fromtimestamp(expected, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert last_changed_text(raw) == text


def test_text_is_utc_iso_seconds() -> None:
    assert last_changed_text(LC) == LC_TEXT
    assert last_changed_text(LC2) == LC2_TEXT


# --- policy scope ---------------------------------------------------------------------


def test_only_home_garage_covers_are_in_scope() -> None:
    policy = load_policy(binding())
    assert policy.last_changed_entities == {DOOR, OTHER_DOOR}
    assert [k for k, f in policy.features.items() if f.last_changed] == ["door", "side"]
    assert all(LAST_CHANGED_MARKER not in keys for keys in policy.entity_attributes.values())


def test_a_binding_cannot_declare_the_wire_key_or_the_marker() -> None:
    for key in ("last_changed", LAST_CHANGED_MARKER, "lc"):
        data = binding()
        data["views"]["home"][0]["attributes"] = [key]
        with pytest.raises(Exception, match="item_attributes"):
            load_policy(data)


# --- gateway --------------------------------------------------------------------------


@async_test
async def test_snapshot_carries_last_changed_only_for_home_garage_covers() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        (snap,) = c.drain()
        model = snap["model"]
        assert model["door"]["attributes"] == {"current_position": 0, "last_changed": LC_TEXT}
        assert model["side"]["attributes"] == {"last_changed": LC2_TEXT}
        assert model["tilt"]["attributes"] == {} and model["lock"]["attributes"] == {}
        assert str(int(LC)) not in repr(snap) and LAST_CHANGED_MARKER not in repr(snap)
        # The upstream keeps the time only for scoped entities.
        kept = {e for e, a in h.gateway.upstream.attributes.items() if LAST_CHANGED_MARKER in a}
        assert kept == {DOOR, OTHER_DOOR}

        await c.send({"type": "view", "viewId": "rooms/driveway-garage", "requestId": "r-room"})
        await h.tick(c, 1)
        room = h.gateway.project("rooms/driveway-garage")
        assert room["room_door"]["attributes"] == {"current_position": 0}  # same entity, other group
        assert room["shade"]["attributes"] == {}
        assert "last_changed" not in repr(room)


@async_test
async def test_nested_attributes_and_removals_never_spoof_or_delete_the_time() -> None:
    async with _harness() as h:
        h.ha.last_changed.pop(DOOR)
        h.ha.attributes[DOOR] = {
            "current_position": 0, "last_changed": LC2, "lc": LC2, LAST_CHANGED_MARKER: LC2, "last_updated": LC2,
        }
        c = await h.client(view="home")
        (snap,) = c.drain()
        assert snap["model"]["door"]["attributes"] == {"current_position": 0}
        assert await _door(h, c, {"c": {DOOR: {"+": {"lc": LC}}}}) == {"current_position": 0, "last_changed": LC_TEXT}
        spoof = {"current_position": 5, "lc": LC2, "last_changed": LC2, LAST_CHANGED_MARKER: LC2}
        assert await _door(h, c, {"c": {DOOR: {"+": {"a": spoof, "lu": LC2}}}}) == {
            "current_position": 5, "last_changed": LC_TEXT,
        }
        removal = {"-": {"a": [LAST_CHANGED_MARKER, "last_changed", "lc", "current_position"]}}
        assert await _door(h, c, {"c": {DOOR: removal}}) == {"last_changed": LC_TEXT}


@async_test
async def test_changes_keep_replace_or_clear_the_time() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        base = {"current_position": 0, "last_changed": LC_TEXT}
        # Last-updated-only, attribute-only and same-state changes keep the previous time.
        assert await _door(h, c, {"c": {DOOR: {"+": {"lu": LC2, "c": "ctx-1"}}}}) == base
        assert await _door(h, c, {"c": {DOOR: {"+": {"a": {"current_position": 0}}}}}) == base
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "closed", "lu": LC2}}}}) == base
        # A state replacement with lc replaces it; one without lc clears it.
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "open", "lc": LC2}}}}) == {
            "current_position": 0, "last_changed": LC2_TEXT,
        }
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "closed", "lu": LC2}}}}) == {"current_position": 0}
        # Nothing to keep afterwards: an lu-only change does not bring it back.
        assert await _door(h, c, {"c": {DOOR: {"+": {"lu": LC}}}}) == {"current_position": 0}
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "open", "lc": LC}}}}) == {
            "current_position": 0, "last_changed": LC_TEXT,
        }
        # Unavailable clears it even with a valid lc, and the next state needs its own.
        model = await _door(h, c, {"c": {DOOR: {"+": {"s": "unavailable", "lc": LC2}}}})
        assert model == {}
        assert LAST_CHANGED_MARKER not in h.gateway.upstream.attributes.get(DOOR, {})
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "open"}}}}) == {"current_position": 0}
        # Removal clears it; a re-add without lc stays without one.
        await _door(h, c, {"a": {DOOR: {"s": "open", "a": {"current_position": 9}, "lc": LC}}})
        await _door(h, c, {"r": [DOOR]})
        assert DOOR not in h.gateway.upstream.attributes
        assert await _door(h, c, {"a": {DOOR: {"s": "open", "a": {"current_position": 9}}}}) == {"current_position": 9}


@pytest.mark.parametrize(
    "bad", [True, False, 0, -1, LC * 1000, "1765000000", None, [LC], {"v": LC}, 5e15], ids=repr
)
@async_test
async def test_a_malformed_lc_clears_and_never_overrides(bad: object) -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        # Malformed on a same-state change: cleared, not kept.
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "closed", "lc": bad}}}}) == {"current_position": 0}
        await _door(h, c, {"c": {DOOR: {"+": {"lc": LC2}}}})
        # Malformed on a state replacement and on an lc-only change: cleared.
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": "open", "lc": bad}}}}) == {"current_position": 0}
        await _door(h, c, {"c": {DOOR: {"+": {"lc": LC2}}}})
        assert await _door(h, c, {"c": {DOOR: {"+": {"lc": bad}}}}) == {"current_position": 0}
        # Malformed on an add: absent; the other garage cover keeps its own time.
        assert await _door(h, c, {"a": {DOOR: {"s": "open", "a": {}, "lc": bad}}}) == {}
        assert h.gateway.project("home")["side"]["attributes"] == {"last_changed": LC2_TEXT}


@async_test
async def test_unknown_state_and_invalid_state_report_no_time() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        await _door(h, c, {"c": {DOOR: {"+": {"s": "unknown", "lc": LC2}}}})
        door = h.gateway.project("home")["door"]
        assert door["state"] is None and door["attributes"] == {} and door.get("unknown") is True
        await _door(h, c, {"c": {DOOR: {"+": {"s": "open", "lc": LC}}}})
        assert await _door(h, c, {"c": {DOOR: {"+": {"s": 5, "lc": LC2}}}}) == {}
        assert DOOR not in h.gateway.upstream.attributes


@async_test
async def test_reconnect_and_rescope_take_the_fresh_snapshot_only() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        h.ha.go_down()
        await h.tick(c, 1)
        h.ha.last_changed[DOOR] = LC2
        h.ha.last_changed.pop(OTHER_DOOR)
        h.ha.up = True
        out = await h.tick(c, 4)
        snap = [s for s in of_type(out, "snapshot") if s["available"]][-1]
        assert snap["model"]["door"]["attributes"] == {"current_position": 0, "last_changed": LC2_TEXT}
        assert snap["model"]["side"]["attributes"] == {}  # no stale time survives a reconnect

        # Leaving scope drops the time; returning takes only what the new snapshot carries.
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-away"})
        await h.tick(c, 1)
        assert all(LAST_CHANGED_MARKER not in a for a in h.gateway.upstream.attributes.values())
        h.ha.last_changed.pop(DOOR)
        h.ha.last_changed[OTHER_DOOR] = LC
        await c.send({"type": "view", "viewId": "home", "requestId": "r-back"})
        await h.tick(c, 1)
        model = h.gateway.project("home")
        assert model["door"]["attributes"] == {"current_position": 0}
        assert model["side"]["attributes"] == {"last_changed": LC_TEXT}


@async_test
async def test_unrecognized_state_cannot_carry_or_retain_a_change_time() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        for state in ("", "Closed", "jammed"):
            attrs = await _door(h, c, {"c": {DOOR: {"+": {"s": state, "lc": LC2}}}})
            assert attrs == {"current_position": 0}
            assert LAST_CHANGED_MARKER not in h.gateway.upstream.attributes.get(DOOR, {})
            assert await _door(h, c, {"c": {DOOR: {"+": {"s": "opening", "lc": LC}}}}) == {
                "current_position": 0, "last_changed": LC_TEXT,
            }


@async_test
async def test_update_only_does_not_advance_the_wire_sequence() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        (snap,) = c.drain()
        h.ha.push_raw_event({"c": {DOOR: {"+": {"lu": LC2}}}})
        await h.clock.advance(0)
        assert c.drain() == []
        h.ha.push_raw_event({"c": {DOOR: {"+": {"a": {"current_position": 14}, "lu": LC2}}}})
        await h.clock.advance(0)
        (diff,) = c.drain()
        assert diff["type"] == "diff" and diff["seq"] == snap["seq"] + 1
        assert diff["changes"]["door"]["attributes"] == {"current_position": 14, "last_changed": LC_TEXT}
