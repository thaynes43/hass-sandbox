"""Synthetic settings prove complete reads and bounded, typed write admission."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from panel_gateway.photo_config import (
    FETCH_FIELDS,
    MAX_ATTRIBUTE_BYTES,
    MAX_CONFIG_BYTES,
    MAX_FILTERS,
    MAX_METADATA,
    photo_config,
    validate_config,
)


def _config() -> dict[str, Any]:
    return {
        "filters": [{"name": "Memories", "selection": "all_photos"}],
        "num_photos": 10,
        "update_interval_minutes": 60,
        "download_quality": "original",
        "location_aliases": {"Coast": {"city": "Beach"}},
        "favorite_people": ["Person A"],
        "people_cutoff": 5,
        "show_favorite_people_only": False,
    }


def _attrs() -> dict[str, Any]:
    attrs = _config() | {
        "people_available": ["Person A", "Person B"],
        "albums_available": [{"name": "Summer", "id": "private-upstream-id", "asset_count": 12}],
        "active_filter_index": 0,
        "empty_filters": [],
    }
    for key in ("filters", "location_aliases", "favorite_people", "people_available", "albums_available", "empty_filters"):
        attrs[key] = json.dumps(attrs[key])
    return attrs


def test_exact_read_shape_strips_upstream_ids_and_unread_fields() -> None:
    attrs = _attrs() | {"ignored": "not projected", "status": "idle"}
    result = photo_config(attrs)
    assert result == {
        "config": _config(), "people": ["Person A", "Person B"],
        "albums": ["Summer"], "active": 0, "empty": [],
    }
    assert "private-upstream-id" not in json.dumps(result)
    assert set(_attrs()) <= FETCH_FIELDS
    assert {"config_save_status", "config_save_error", "config_save_request_id"} <= FETCH_FIELDS


def test_native_structures_and_name_only_album_metadata() -> None:
    attrs = _attrs()
    for key in ("filters", "location_aliases", "favorite_people", "people_available", "albums_available", "empty_filters"):
        attrs[key] = json.loads(attrs[key])
    attrs["albums_available"] = [{"name": "Summer"}, {"name": "Summer"}]
    assert photo_config(attrs)["albums"] == ["Summer"]
    assert validate_config(_config(), photo_config(attrs)) == _config()


@pytest.mark.parametrize("key", list(_attrs()))
def test_missing_required_sensor_field_never_invents_defaults(key: str) -> None:
    attrs = _attrs()
    del attrs[key]
    with pytest.raises(ValueError):
        photo_config(attrs)


@pytest.mark.parametrize("key", list(_config()))
def test_partial_proposal_is_rejected(key: str) -> None:
    proposed = _config()
    del proposed[key]
    with pytest.raises(ValueError):
        validate_config(proposed, photo_config(_attrs()))


@pytest.mark.parametrize("value", [True, 0, -1, 1.5, "10", None, 1001])
def test_num_photos_is_bounded_integer(value: object) -> None:
    with pytest.raises(ValueError):
        validate_config(_config() | {"num_photos": value}, photo_config(_attrs()))


@pytest.mark.parametrize("changes", [
    {"filters": []},
    {"filters": [{"name": "Memories", "selection": "future"}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "randomize": False}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "paused": "false"}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "rating": True}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "rating": 6}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "extra": "forbidden"}]},
    {"filters": [{"name": "Same", "selection": "all_photos"}] * 2},
    {"filters": [{"name": "Memories", "selection": "search"}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "search_query": "beach"}]},
    {"filters": [{"name": "Memories", "selection": "album"}]},
    {"filters": [{"name": "Memories", "selection": "all_photos", "album_name": "Summer"}]},
    {"location_aliases": {"Empty": {}}},
    {"location_aliases": {"Empty": {"city": ""}}},
    {"location_aliases": {"Extra": {"city": "Beach", "url": "forbidden"}}},
    {"location_aliases": {"__proto__": {"city": "Beach"}}},
    {"people_cutoff": True},
    {"people_cutoff": 100},
    {"show_favorite_people_only": 1},
    {"update_interval_minutes": 0},
    {"download_quality": "future"},
    {"download_quality": "preview"},
    {"unknown": "forbidden"},
])
def test_schema_rejection(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate_config(_config() | changes, photo_config(_attrs()))


def test_defaults_are_sparse_and_explicit_false_is_valid() -> None:
    proposed = _config()
    proposed["filters"] = [{
        "name": "Search", "selection": "search", "search_query": "beach",
        "randomize": False, "paused": False, "favorites_only": False,
        "people": [], "rating": None, "search_pool_size": 250,
        "recurring_date_ranges": [], "location": None,
    }]
    assert validate_config(proposed, photo_config(_attrs()))["filters"] == [{
        "name": "Search", "selection": "search", "search_query": "beach", "randomize": False,
    }]


def test_hidden_quality_rating_rename_and_reorder_preserved_without_mutation() -> None:
    attrs = _attrs()
    attrs["filters"] = [
        {"name": "Rated", "selection": "all_photos", "rating": 4},
        {"name": "Other", "selection": "album", "album_name": "Summer", "paused": True},
    ]
    current = photo_config(attrs)
    proposed = copy.deepcopy(current["config"])
    proposed["filters"].reverse()
    proposed["filters"][1]["name"] = "Renamed"
    before = copy.deepcopy((current, proposed))
    result = validate_config(proposed, current)
    assert result["download_quality"] == "original"
    assert result["filters"][1]["rating"] == 4
    assert result["filters"][1]["name"] == "Renamed"
    assert (current, proposed) == before
    result["filters"][1]["name"] = "Independent copy"
    assert proposed["filters"][1]["name"] == "Renamed"


@pytest.mark.parametrize("field,value", [
    ("people", ["Absent"]), ("album_name", "Absent"),
])
def test_unknown_filter_references_rejected_on_write(field: str, value: object) -> None:
    attrs = _attrs()
    filt: dict[str, Any] = {"name": "Saved", "selection": "all_photos", field: value}
    if field == "album_name":
        filt["selection"] = "album"
    attrs["filters"] = [filt]
    current = photo_config(attrs)
    assert current["config"]["filters"][0][field] == value
    with pytest.raises(ValueError):
        validate_config(current["config"], current)


def test_unknown_favorite_is_readable_for_repair_but_not_savable() -> None:
    attrs = _attrs() | {"favorite_people": ["Absent"]}
    current = photo_config(attrs)
    with pytest.raises(ValueError):
        validate_config(current["config"], current)
    assert validate_config(current["config"] | {"favorite_people": []}, current)["favorite_people"] == []


@pytest.mark.parametrize("after,before", [
    ("2026-02-30", None), ("0000-01-01", None), ("2026-01-01T24:00", None),
    ("2026-01-01T10:00:00.123Z", None), ("2026-02-01", "2026-01-01"),
    ("2026-01-01T10:00+00:99", None),
    ("2026-01-01T10:00Z", "2026-01-01T10:00+01:00"),
])
def test_invalid_or_inverted_dates(after: str, before: str | None) -> None:
    proposed = _config()
    proposed["filters"][0].update(taken_after=after, taken_before=before)
    with pytest.raises(ValueError):
        validate_config(proposed, photo_config(_attrs()))


def test_dates_keep_exact_timestamp_and_year_wrapping_leap_ranges() -> None:
    proposed = _config()
    proposed["filters"][0].update(
        taken_after="2020-01-01T12:34:56-05:00", taken_before="2026-01-01",
        recurring_date_ranges=[{"start": "12-24", "end": "01-02"}, {"start": "02-29"}],
    )
    result = validate_config(proposed, photo_config(_attrs()))["filters"][0]
    assert result["taken_after"] == "2020-01-01T12:34:56-05:00"
    assert result["recurring_date_ranges"][1] == {"start": "02-29", "end": "02-29"}


@pytest.mark.parametrize("value", [
    [{"start": "02-30"}], [{"start": "2-01"}], [{"start": "01-01", "end": ""}],
    [{"start": "01-01", "extra": "forbidden"}], "01-01", [None],
])
def test_invalid_recurring_dates(value: object) -> None:
    proposed = _config()
    proposed["filters"][0]["recurring_date_ranges"] = value
    with pytest.raises(ValueError):
        validate_config(proposed, photo_config(_attrs()))


@pytest.mark.parametrize("text", ["<img src=x>", "https://example.invalid", "A\x00B", "&#60;script", "A\u202eB", "\ud800"])
def test_unsafe_text_is_rejected_without_echoing_input(text: str) -> None:
    proposed = _config()
    proposed["filters"][0]["name"] = text
    with pytest.raises(ValueError) as error:
        validate_config(proposed, photo_config(_attrs()))
    assert text not in str(error.value)


@pytest.mark.parametrize("raw", ["null", "{}", "[", '[{"name":"A","name":"B","selection":"all_photos"}]', "[NaN]", "[Infinity]"])
def test_malformed_json_duplicate_keys_and_nonfinite_values_fail_closed(raw: str) -> None:
    with pytest.raises(ValueError):
        photo_config(_attrs() | {"filters": raw})


def test_oversize_reads_and_writes_are_rejected_without_truncating() -> None:
    attrs = _attrs()
    attrs["people_available"] = [f"Person {i}" for i in range(MAX_METADATA + 1)]
    with pytest.raises(ValueError):
        photo_config(attrs)
    with pytest.raises(ValueError):
        photo_config(_attrs() | {"filters": " " * (MAX_ATTRIBUTE_BYTES + 1)})
    proposed = _config()
    proposed["filters"] *= MAX_FILTERS + 1
    with pytest.raises(ValueError):
        validate_config(proposed, photo_config(_attrs()))
    with pytest.raises(ValueError):
        validate_config(_config() | {"unknown": "x" * MAX_CONFIG_BYTES}, photo_config(_attrs()))


@pytest.mark.parametrize("value", [True, -1, 1, "0"])
def test_active_index_must_point_to_actual_filter(value: object) -> None:
    with pytest.raises(ValueError):
        photo_config(_attrs() | {"active_filter_index": value})
