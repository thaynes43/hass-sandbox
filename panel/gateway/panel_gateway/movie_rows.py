"""Project the media dashboard's published category lists into bounded title rows.

Reads only ``categories`` from the media dashboard status attributes, never
``hidden_eligible``, and emits plain strings: the category slug, a display
title, and an optional year and runtime in minutes. Posters, IDs, links,
scores and every other publisher field stay behind.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from panel_gateway.summaries import _NOTICE_ID, _InvalidField, _object, _plain, _visible

CATEGORIES: tuple[str, ...] = ("in_theaters", "plex_movies", "plex_shows", "coming_soon")

_MAX_TITLES = 20
_MAX_SOURCE_ITEMS = 128
_TITLE_UNITS = 80
_MAX_RUNTIME = 1440
_YEAR = re.compile(r"[0-9]{4}", re.ASCII)


def _clip(text: str) -> str:
    encoded = text.encode("utf-16-le")
    if len(encoded) <= _TITLE_UNITS * 2:
        return text
    head = encoded[: (_TITLE_UNITS - 1) * 2].decode("utf-16-le", errors="ignore").rstrip()
    return head + "…"


def _title(item: Mapping[str, object]) -> str:
    title = _plain(item.get("title"))
    if _NOTICE_ID.search(title):
        raise _InvalidField
    identifier = item.get("id")
    if (
        isinstance(identifier, str)
        and identifier
        and not identifier.isdigit()
        and identifier.casefold() in title.casefold()
    ):
        raise _InvalidField
    return title


def _year(value: object) -> str:
    if type(value) is int and 1000 <= value <= 9999:
        return str(value)
    if isinstance(value, str) and _YEAR.fullmatch(value) and value[0] != "0":
        return value
    return ""


def _runtime(value: object) -> str:
    if type(value) is int and 0 < value <= _MAX_RUNTIME:
        return str(value)
    return ""


def _category_rows(slug: str, raw: object) -> list[dict[str, str]]:
    if not isinstance(raw, list) or len(raw) > _MAX_SOURCE_ITEMS:
        return []
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for value in raw:
        try:
            item = _object(value)
            if not _visible(item) or item.get("private", False) is not False:
                continue
            title = _clip(_title(item))
        except _InvalidField:
            continue
        year = _year(item.get("year"))
        key = (" ".join(title.casefold().split()), year)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "category": slug,
                "title": title,
                "year": year,
                "runtime": _runtime(item.get("runtime_min")),
            }
        )
        if len(rows) == _MAX_TITLES:
            break
    return rows


def movie_rows(attrs: Mapping[str, object]) -> list[dict[str, str]]:
    """Return up to twenty visible titles per known category, in published order."""
    categories = attrs.get("categories") if isinstance(attrs, Mapping) else None
    if not isinstance(categories, Mapping):
        return []
    rows: list[dict[str, str]] = []
    for slug in CATEGORIES:
        rows.extend(_category_rows(slug, categories.get(slug)))
    return rows


@dataclass(frozen=True)
class MovieListing:
    """Only a sanitized upstream listing can reach the projection."""

    rows: list[dict[str, str]]
    reported: tuple[str, ...]


def listing(raw: object) -> MovieListing | None:
    if not isinstance(raw, Mapping):
        return None
    reported = tuple(
        slug for slug in CATEGORIES
        if isinstance(items := raw.get(slug), list) and len(items) <= _MAX_SOURCE_ITEMS
    )
    return MovieListing(movie_rows({"categories": raw}), reported) if reported else None
