"""Bounded, complete Immich Fetcher settings, without media or upstream IDs.

AppDaemon remains the validator and writer of record. These checks protect the
panel boundary: a partial/oversize read never becomes a smaller editable config.
Filters retain AppDaemon's sparse ``to_dict`` shape; top-level defaults are never
invented. Errors contain fixed reasons, never names, queries or published data.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

MAX_FILTERS = 64
MAX_ALIASES = 64
MAX_METADATA = 2048
MAX_PEOPLE_PER_FILTER = 64
MAX_RANGES = 32
MAX_CONFIG_BYTES = 131_072
MAX_ATTRIBUTE_BYTES = 524_288
_NAME_LIMIT = 128
_QUERY_LIMIT = 512
_CONFIG_FIELDS = frozenset({
    "filters", "num_photos", "update_interval_minutes", "download_quality",
    "location_aliases", "favorite_people", "people_cutoff", "show_favorite_people_only",
})
_FILTER_FIELDS = frozenset({
    "name", "selection", "randomize", "paused", "search_query", "search_pool_size",
    "album_name", "people", "location", "taken_after", "taken_before",
    "recurring_date_ranges", "favorites_only", "rating",
})
FETCH_FIELDS = _CONFIG_FIELDS | frozenset({
    "people_available", "albums_available", "active_filter_index", "empty_filters",
    "paused_filters", "status", "last_fetch", "last_fetch_count", "last_fetch_filter",
    "next_fetch", "config_save_status", "config_save_error", "config_save_request_id",
})
_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?"
    r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)?", re.ASCII,
)
_MONTH_DAY = re.compile(r"\d{2}-\d{2}", re.ASCII)
_UNSAFE_TEXT = re.compile(r"[<>\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]|://|&#|&[A-Za-z]+;")


def _size(value: object, limit: int) -> None:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("photo_config_encoding") from exc
    if len(encoded) > limit:
        raise ValueError("photo_config_size")


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("photo_config_duplicate_key")
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise ValueError("photo_config_number")


def _decoded(raw: object) -> object:
    if isinstance(raw, str):
        try:
            if len(raw.encode("utf-8")) > MAX_ATTRIBUTE_BYTES:
                raise ValueError("photo_config_size")
            return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise ValueError("photo_config_json") from exc
    _size(raw, MAX_ATTRIBUTE_BYTES)
    return raw


def _object(raw: object, allowed: frozenset[str], required: frozenset[str]) -> dict[str, Any]:
    if type(raw) is not dict or not required <= raw.keys() or raw.keys() - allowed:
        raise ValueError("photo_config_fields")
    return raw


def _text(raw: object, limit: int = _NAME_LIMIT) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > limit or _UNSAFE_TEXT.search(raw):
        raise ValueError("photo_config_text")
    try:
        raw.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("photo_config_text") from exc
    return raw


def _integer(raw: object, low: int, high: int) -> int:
    if type(raw) is not int or not low <= raw <= high:
        raise ValueError("photo_config_integer")
    return raw


def _boolean(raw: object) -> bool:
    if type(raw) is not bool:
        raise ValueError("photo_config_boolean")
    return raw


def _list(raw: object, limit: int, *, nonempty: bool = False) -> list[Any]:
    if type(raw) is not list or len(raw) > limit or (nonempty and not raw):
        raise ValueError("photo_config_list")
    return raw


def _names(raw: object, limit: int) -> list[str]:
    return [_text(value) for value in _list(raw, limit)]


def _date_limit(raw: object) -> str:
    if not isinstance(raw, str) or not _DATE.fullmatch(raw):
        raise ValueError("photo_config_date")
    try:
        datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("photo_config_date") from exc
    return raw


def _ranges(raw: object) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for value in _list(raw, MAX_RANGES):
        item = _object(value, frozenset({"start", "end"}), frozenset({"start"}))
        endpoints: dict[str, str] = {}
        for key, endpoint in (("start", item["start"]), ("end", item.get("end"))):
            if key == "end" and endpoint is None:
                endpoint = item["start"]
            if not isinstance(endpoint, str) or not _MONTH_DAY.fullmatch(endpoint):
                raise ValueError("photo_config_recurring_date")
            try:
                date.fromisoformat(f"2000-{endpoint}")
            except ValueError as exc:
                raise ValueError("photo_config_recurring_date") from exc
            endpoints[key] = endpoint
        result.append(endpoints)
    return result


def _filter(raw: object) -> dict[str, Any]:
    item = _object(raw, _FILTER_FIELDS, frozenset({"name", "selection"}))
    name = _text(item["name"])
    selection = item["selection"]
    if not isinstance(selection, str) or selection not in {"all_photos", "search", "album"}:
        raise ValueError("photo_config_selection")
    result: dict[str, Any] = {"name": name, "selection": selection}
    randomize = _boolean(item.get("randomize", True))
    if selection == "all_photos" and not randomize:
        raise ValueError("photo_config_randomize")
    if not randomize:
        result["randomize"] = False
    for key in ("paused", "favorites_only"):
        if _boolean(item.get(key, False)):
            result[key] = True
    for key in ("search_query", "album_name", "location"):
        if item.get(key) is not None:
            result[key] = _text(item[key], _QUERY_LIMIT if key == "search_query" else _NAME_LIMIT)
    if ("search_query" in result) != (selection == "search"):
        raise ValueError("photo_config_query")
    if ("album_name" in result) != (selection == "album"):
        raise ValueError("photo_config_album")
    pool = _integer(item.get("search_pool_size", 250), 1, 1000)
    if selection == "search" and pool != 250:
        result["search_pool_size"] = pool
    if item.get("people") is not None:
        people = _names(item["people"], MAX_PEOPLE_PER_FILTER)
        if people:
            result["people"] = people
    for key in ("taken_after", "taken_before"):
        if item.get(key) is not None:
            result[key] = _date_limit(item[key])
    if "taken_after" in result and "taken_before" in result:
        after = datetime.fromisoformat(result["taken_after"])
        before = datetime.fromisoformat(result["taken_before"])
        if len(result["taken_after"]) == 10 or len(result["taken_before"]) == 10:
            inverted = after.date() > before.date()
        else:
            inverted = after.replace(tzinfo=after.tzinfo or UTC) > before.replace(
                tzinfo=before.tzinfo or UTC
            )
        if inverted:
            raise ValueError("photo_config_date_order")
    ranges = _ranges(item.get("recurring_date_ranges", []))
    if ranges:
        result["recurring_date_ranges"] = ranges
    if item.get("rating") is not None:
        result["rating"] = _integer(item["rating"], 1, 5)
    return result


def _config(raw: object) -> dict[str, Any]:
    _size(raw, MAX_CONFIG_BYTES)
    item = _object(raw, _CONFIG_FIELDS, _CONFIG_FIELDS)
    filters = [_filter(value) for value in _list(item["filters"], MAX_FILTERS, nonempty=True)]
    if len({f["name"] for f in filters}) != len(filters):
        raise ValueError("photo_config_duplicate_filter")
    aliases_raw = item["location_aliases"]
    if type(aliases_raw) is not dict or len(aliases_raw) > MAX_ALIASES:
        raise ValueError("photo_config_aliases")
    aliases: dict[str, dict[str, str]] = {}
    fields = frozenset({"city", "state", "country"})
    for name, value in aliases_raw.items():
        name = _text(name)
        if name in {"__proto__", "prototype", "constructor"}:
            raise ValueError("photo_config_alias")
        alias = _object(value, fields, frozenset())
        parsed = {key: _text(value) for key, value in alias.items() if value is not None}
        if not parsed:
            raise ValueError("photo_config_alias")
        aliases[name] = parsed
    quality = item["download_quality"]
    if not isinstance(quality, str) or quality not in {"preview", "fullsize", "original"}:
        raise ValueError("photo_config_quality")
    return {
        "filters": filters,
        "num_photos": _integer(item["num_photos"], 1, 1000),
        "update_interval_minutes": _integer(item["update_interval_minutes"], 1, 525_600),
        "download_quality": quality,
        "location_aliases": aliases,
        "favorite_people": _names(item["favorite_people"], MAX_METADATA),
        "people_cutoff": _integer(item["people_cutoff"], 1, 99),
        "show_favorite_people_only": _boolean(item["show_favorite_people_only"]),
    }


def photo_config(attrs: Mapping[str, object]) -> dict[str, Any]:
    """Return complete validated settings and name-only metadata, or raise.

    Saved unresolved references are retained on reads so they can be repaired.
    Only proposed writes require every reference to exist in current metadata.
    """
    required = _CONFIG_FIELDS | {"people_available", "albums_available", "active_filter_index", "empty_filters"}
    if not required <= attrs.keys():
        raise ValueError("photo_config_incomplete")
    structured = {"filters", "location_aliases", "favorite_people"}
    config = _config({key: _decoded(attrs[key]) if key in structured else attrs[key] for key in _CONFIG_FIELDS})
    people = _names(_decoded(attrs["people_available"]), MAX_METADATA)
    albums: list[str] = []
    for value in _list(_decoded(attrs["albums_available"]), MAX_METADATA):
        if type(value) is not dict or "name" not in value or value.keys() - {"name", "id", "asset_count"}:
            raise ValueError("photo_config_album_metadata")
        name = _text(value["name"])
        if "asset_count" in value:
            _integer(value["asset_count"], 0, 1_000_000_000)
        albums.append(name)
    return {
        "config": config,
        "people": list(dict.fromkeys(people)),
        "albums": list(dict.fromkeys(albums)),
        "active": _integer(attrs["active_filter_index"], 0, len(config["filters"]) - 1),
        "empty": _names(_decoded(attrs["empty_filters"]), MAX_FILTERS),
    }


def validate_config(raw: object, current: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a full proposal against fresh metadata, retaining hidden fields.

    Quality has no panel editor and must remain unchanged. Ratings travel with
    each complete draft filter, including across rename/reorder; they are never
    replaced with defaults. Caller owns freshness, conflict and request-ID checks.
    """
    result = _config(raw)
    baseline = _config(current.get("config"))
    if result["download_quality"] != baseline["download_quality"]:
        raise ValueError("photo_config_quality_changed")
    people = set(_names(current.get("people"), MAX_METADATA))
    albums = set(_names(current.get("albums"), MAX_METADATA))
    if any(name not in people for name in result["favorite_people"]):
        raise ValueError("photo_config_unknown_person")
    for item in result["filters"]:
        if any(name not in people for name in item.get("people", [])):
            raise ValueError("photo_config_unknown_person")
        if item["selection"] == "album" and item["album_name"] not in albums:
            raise ValueError("photo_config_unknown_album")
    return result
