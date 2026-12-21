"""Project the media dashboard's published category lists into bounded title rows.

Reads only ``categories`` from the media dashboard status attributes, never
``hidden_eligible``, and emits plain strings: the category slug, a display
title, and an optional year and runtime in minutes. IDs, links, scores and
every other publisher field stay behind. A row's poster path is kept beside the
rows, server-only and only in its exact published shape (see art_reference); a
browser sees it only as the opaque ``art`` value :func:`art_rows` adds.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from panel_gateway.art_reference import ART_KEY, POSTER_KEY, art_revision, poster_art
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


def _category_rows(slug: str, raw: object) -> tuple[list[dict[str, str]], list[str | None]]:
    """The category's rows and, in step, each kept row's own approved poster path."""
    if not isinstance(raw, list) or len(raw) > _MAX_SOURCE_ITEMS:
        return [], []
    rows: list[dict[str, str]] = []
    art: list[str | None] = []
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
        art.append(poster_art(item.get(POSTER_KEY)))
        if len(rows) == _MAX_TITLES:
            break
    return rows, art


def _rows_and_art(attrs: object) -> tuple[list[dict[str, str]], tuple[str | None, ...]]:
    categories = attrs.get("categories") if isinstance(attrs, Mapping) else None
    if not isinstance(categories, Mapping):
        return [], ()
    rows: list[dict[str, str]] = []
    art: list[str | None] = []
    for slug in CATEGORIES:
        category_rows, category_art = _category_rows(slug, categories.get(slug))
        rows.extend(category_rows)
        art.extend(category_art)
    return rows, tuple(art)


def movie_rows(attrs: Mapping[str, object]) -> list[dict[str, str]]:
    """Return up to twenty visible titles per known category, in published order."""
    return _rows_and_art(attrs)[0]


@dataclass(frozen=True)
class MovieListing:
    """Only a sanitized upstream listing can reach the projection."""

    rows: list[dict[str, str]]
    reported: tuple[str, ...]
    # Server-only: each row's approved poster path or None, in row order. Never sent.
    art: tuple[str | None, ...] = ()


def art_rows(movies: MovieListing) -> list[dict[str, str]]:
    """The rows as sent: a row with an approved poster gains ``art``; any other is unchanged."""
    if len(movies.art) != len(movies.rows):
        return movies.rows
    rows: list[dict[str, str]] = []
    for row, path in zip(movies.rows, movies.art, strict=True):
        revision = art_revision(path)
        rows.append(row if revision is None else {**row, ART_KEY: revision})
    return rows


def listing(raw: object) -> MovieListing | None:
    if not isinstance(raw, Mapping):
        return None
    reported = tuple(
        slug for slug in CATEGORIES
        if isinstance(items := raw.get(slug), list) and len(items) <= _MAX_SOURCE_ITEMS
    )
    if not reported:
        return None
    rows, art = _rows_and_art({"categories": raw})
    return MovieListing(rows, reported, art)
