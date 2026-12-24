"""Photos fetch times (OP1311): Last fetch, Next fetch and count from the Immich fetcher.

ImmichFetcherApp publishes sensor.immich_fetcher_status with state "idle", "fetching" or
"error" and timezone-aware ISO ``last_fetch`` / ``next_fetch`` plus int ``last_fetch_count``
beside people, album, filter and path details. Only the three normalized values reach the
Home photos entry. Every value here is invented; no household data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import fetch_time, load_policy, project_view
from panel_gateway.upstream import upstream_value
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, _item, binding

FETCHER = "sensor.immich_fetcher_status"
OTHER = "sensor.synthetic_fetcher_status"
NEW_KEYS = ("lastFetch", "nextFetch", "lastFetchCount")
LAST = "2026-12-19T18:04:05.123456+00:00"
NEXT = "2026-12-20T02:00:00-05:00"
_PRIVATE = {
    "last_fetch_filter": "Synthetic Album",
    "people": ["Person A", "Person B"],
    "album_ids": ["00000000-0000-0000-0000-000000000000"],
    "output_path": "/media/synthetic/out",
    "error": "synthetic failure text",
    "filters": [{"name": "Synthetic"}],
    "friendly_name": "Synthetic Fetcher",
}


def _published(**extra: object) -> dict[str, object]:
    return {**_PRIVATE, "last_fetch": LAST, "next_fetch": NEXT, "last_fetch_count": 42, **extra}


def _clean(raw: dict[str, object]) -> dict[str, object]:
    return {k: c for k, r in raw.items() if (c := upstream_value(k, r)) is not None}


def _policy() -> Any:
    data = binding()
    data["views"]["home"] += [
        _item("fetcher", FETCHER, "photos", label="Photo fetcher"),
        _item("fetcher_weather", FETCHER, "weather", label="Fetcher elsewhere"),
        _item("other_fetcher", OTHER, "photos", label="Other fetcher"),
    ]
    data["views"]["rooms/shed"].append(_item("room_fetcher", FETCHER, "sensors", label="Fetcher"))
    return load_policy(data)


def _model(state: str | None = "idle", raw: dict[str, object] | None = None, view: str = "home") -> dict[str, Any]:
    attrs = _clean(raw if raw is not None else _published())
    states = {OTHER: "idle"} if state is None else {FETCHER: state, OTHER: "idle"}
    return project_view(_policy(), view, states, {FETCHER: attrs, OTHER: attrs})


# --- time policy ------------------------------------------------------------------------


@pytest.mark.parametrize(("raw", "expected"), [
    (LAST, "2026-12-19T18:04:05Z"),
    (NEXT, "2026-12-20T07:00:00Z"),
    ("2026-12-19T18:04:05Z", "2026-12-19T18:04:05Z"),
    ("2026-12-19T23:30:00+05:30", "2026-12-19T18:00:00Z"),
    ("2026-12-31T23:59:59.5-01:00", "2027-01-01T00:59:59Z"),
])
def test_aware_times_normalize_to_utc_seconds(raw: str, expected: str) -> None:
    assert fetch_time(raw) == expected


@pytest.mark.parametrize("value", [
    None, "", 0, 1734631445, 1.5, True, [], {}, b"2026-12-19T18:04:05Z",
    "2026-12-19T18:04:05",  # naive
    "2026-12-19 18:04:05+00:00", "2026-12-19", "18:04:05Z", " 2026-12-19T18:04:05Z",
    "2026-12-19T18:04:05Z ", "2026-12-19T18:04:05Z\n", "2026-13-19T18:04:05Z",
    "2026-12-32T18:04:05Z", "2026-12-19T25:04:05Z", "2026-12-19T18:04:05+24:00",
    "2026-12-19T18:04:05.1234567Z", "unknown", "unavailable", "never", "error: synthetic",
    "１２３４-12-19T18:04:05Z", "1999-12-31T23:59:59Z", "0001-01-01T00:00:00+01:00",
    "9999-12-31T23:59:59-01:00", "2026-12-19T18:04:05+0000", "2026-12-19T18:04:05+01:60",
])
def test_invalid_times_are_absent(value: object) -> None:
    assert fetch_time(value) is None


# --- projection -------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["idle", "fetching", "error"])
def test_entry_carries_exactly_the_normalized_values(state: str) -> None:
    entry = _model(state)["fetcher"]
    assert entry["state"] == state
    assert entry["lastFetch"] == "2026-12-19T18:04:05Z"
    assert entry["nextFetch"] == "2026-12-20T07:00:00Z"
    assert entry["lastFetchCount"] == 42
    assert set(entry) == {"label", "group", "kind", "state", "attributes", "said", "facts", *NEW_KEYS}
    assert entry["facts"] == [["Last fetch", entry["lastFetch"], "time"], ["Photos fetched", "42"], ["Next fetch", entry["nextFetch"], "time"]]
    assert entry["attributes"] == {}
    text = repr(_model(state))
    for private in ("Synthetic Album", "Person A", "00000000-", "/media/", "failure text", LAST, NEXT):
        assert private not in text


@pytest.mark.parametrize("state", [None, "unavailable", "unknown", "stale", "paused", "ok", "Idle", ""])
def test_other_states_carry_nothing(state: str | None) -> None:
    entry = _model(state)["fetcher"]
    assert not set(NEW_KEYS) & set(entry)


def test_zero_count_is_kept() -> None:
    assert _model(raw=_published(last_fetch_count=0))["fetcher"]["lastFetchCount"] == 0
    assert _model(raw=_published(last_fetch_count=100_000))["fetcher"]["lastFetchCount"] == 100_000


@pytest.mark.parametrize("count", [-1, 100_001, True, False, 1.0, "42", None, [42]])
def test_invalid_counts_are_absent(count: object) -> None:
    entry = _model(raw=_published(last_fetch_count=count))["fetcher"]
    assert "lastFetchCount" not in entry and entry["lastFetch"] == "2026-12-19T18:04:05Z"


@pytest.mark.parametrize("last", ["", None, "2026-12-19T18:04:05", "never"])
def test_count_never_appears_without_a_valid_last_fetch(last: object) -> None:
    raw = _published(last_fetch=last)
    if last is None:
        del raw["last_fetch"]
    entry = _model(raw=raw)["fetcher"]
    assert "lastFetch" not in entry and "lastFetchCount" not in entry
    assert entry["nextFetch"] == "2026-12-20T07:00:00Z"


def test_invalid_next_fetch_alone_is_dropped() -> None:
    entry = _model(raw=_published(next_fetch="soon"))["fetcher"]
    assert "nextFetch" not in entry and entry["lastFetch"] and entry["lastFetchCount"] == 42


def test_scope_is_the_exact_publisher_under_home_photos_only() -> None:
    model = _model()
    for key in ("fetcher_weather", "other_fetcher"):
        assert not set(NEW_KEYS) & set(model[key]), key
    room = _model(view="rooms/shed")
    assert not set(NEW_KEYS) & set(room["room_fetcher"]) and "2026-12-19" not in repr(room)
    policy = _policy()
    assert policy.entity_attributes[FETCHER] == frozenset({"last_fetch", "next_fetch", "last_fetch_count"})
    assert OTHER not in policy.entity_attributes or policy.entity_attributes[OTHER] == frozenset()
    assert policy.actions == {} and policy.allowed_calls == frozenset()


def test_manifest_cannot_widen_scope() -> None:
    from panel_gateway.policy import PolicyError

    for key in ("last_fetch", "next_fetch", "last_fetch_count", "last_fetch_filter", "people"):
        data = binding()
        data["views"]["home"].append(_item("fetcher", FETCHER, "photos", attributes=[key]))
        with pytest.raises(PolicyError, match="item_attributes"):
            load_policy(data)


def test_photo_filter_behavior_is_unchanged() -> None:
    from tests.test_photo_filter import _model as filter_model

    assert filter_model()["frame"]["photoFilter"] == "Beach Days"
    assert not set(NEW_KEYS) & set(filter_model()["frame"])


# --- live updates -----------------------------------------------------------------------


@async_test
async def test_batch_diffs_update_and_clear_the_values() -> None:
    async with Harness(states={FETCHER: "idle", OTHER: "idle", TEMP: "20"}, policy=_policy()) as h:
        h.ha.attributes = {FETCHER: _published(), OTHER: _published()}
        client = await h.client(view="home")
        (snap,) = client.drain()
        entry = snap["model"]["fetcher"]
        assert (entry["lastFetch"], entry["nextFetch"], entry["lastFetchCount"]) == (
            "2026-12-19T18:04:05Z", "2026-12-20T07:00:00Z", 42)
        assert not set(NEW_KEYS) & set(snap["model"]["other_fetcher"])
        for private in ("Synthetic Album", "Person A", "/media/", "failure text"):
            assert private not in repr(snap)

        later = "2026-12-20T07:00:03+00:00"
        steps: list[tuple[dict[str, Any], str, dict[str, object]]] = [
            ({"c": {FETCHER: {"+": {"s": "fetching"}}}}, "fetching",
             {"lastFetch": "2026-12-19T18:04:05Z", "nextFetch": "2026-12-20T07:00:00Z", "lastFetchCount": 42}),
            ({"c": {FETCHER: {"+": {"s": "idle", "a": {"last_fetch": later, "last_fetch_count": 0}}}}}, "idle",
             {"lastFetch": "2026-12-20T07:00:03Z", "nextFetch": "2026-12-20T07:00:00Z", "lastFetchCount": 0}),
            # An invalid last fetch drops the stale count with it.
            ({"c": {FETCHER: {"+": {"a": {"last_fetch": "never"}}}}}, "idle",
             {"nextFetch": "2026-12-20T07:00:00Z"}),
            ({"c": {FETCHER: {"+": {"s": "error", "a": {"last_fetch": later}}}}}, "error",
             {"lastFetch": "2026-12-20T07:00:03Z", "nextFetch": "2026-12-20T07:00:00Z", "lastFetchCount": 0}),
            ({"c": {FETCHER: {"-": {"a": ["next_fetch", "last_fetch_count"]}}}}, "error",
             {"lastFetch": "2026-12-20T07:00:03Z"}),
        ]
        for event, state, expected in steps:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            entry = diff["changes"]["fetcher"]
            assert entry["state"] == state
            assert {k: entry[k] for k in NEW_KEYS if k in entry} == expected
            assert "other_fetcher" not in diff["changes"]

        h.ha.push_raw_event({"c": {FETCHER: {"+": {"s": "stale"}}}})
        await h.clock.advance(0)
        (stale,) = of_type(client.drain(), "diff")
        assert not set(NEW_KEYS) & set(stale["changes"]["fetcher"])
        h.ha.push_raw_event({"a": {FETCHER: {"s": "unavailable", "a": _published()}}})
        await h.clock.advance(0)
        for message in of_type(client.drain(), "diff"):
            assert not set(NEW_KEYS) & set(message["changes"].get("fetcher", {}))
        h.ha.push_raw_event({"r": [FETCHER]})
        await h.clock.advance(0)
        for message in of_type(client.drain(), "diff"):
            assert not set(NEW_KEYS) & set(message["changes"].get("fetcher", {}))
