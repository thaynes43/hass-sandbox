"""Project the media dashboard's published category lists into bounded title rows.

Reads only ``categories`` from the media dashboard status attributes, never
``hidden_eligible``, and emits plain strings: the category slug, a display
title, and an optional year and runtime in minutes. A row's poster path is kept
beside the rows, server-only and only in its exact published shape (see
art_reference); a browser sees it only as the opaque ``art`` value
:func:`art_rows` adds.

The facts the Home Assistant card shows for one chosen title travel in the same
way as ``details`` (OP1401): only the fields named in :func:`_details`, each one
bounded text, and only those already in this list. A field that is missing, zero
or malformed is left out and never costs its row. IDs, links, popularity and
every other publisher field stay behind. Nothing here asks the publisher or a
movie service for more.

``liked`` is the one preference sent, so Home can draw the heart the Home
Assistant card draws (OP1448). It is ``"yes"`` only when the publisher says
exactly true for a title already in this list. When a title was liked, and which
titles are hidden, stay behind.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from panel_gateway.art_reference import ART_KEY, POSTER_KEY, art_revision, poster_art
from panel_gateway.summaries import _NOTICE_ID, _InvalidField, _object, _plain, _visible

CATEGORIES: tuple[str, ...] = ("in_theaters", "plex_movies", "plex_shows", "coming_soon")

_MAX_TITLES = 20
_MAX_SOURCE_ITEMS = 128
_TITLE_UNITS = 80
_MAX_RUNTIME = 1440
_YEAR = re.compile(r"[0-9]{4}", re.ASCII)
_DATE = re.compile(r"[12][0-9]{3}-[0-9]{2}-[0-9]{2}", re.ASCII)
_MAX_REVENUE = 99_999_999_999
DETAILS_KEY = "details"
# Text fields and the most UTF-16 units each one sends.
_DETAIL_TEXT: tuple[tuple[str, int], ...] = (
    ("subtitle", 60), ("genres", 80), ("director", 80), ("tagline", 160),
)


def _clip(text: str, units: int = _TITLE_UNITS) -> str:
    encoded = text.encode("utf-16-le")
    if len(encoded) <= units * 2:
        return text
    head = encoded[: (units - 1) * 2].decode("utf-16-le", errors="ignore").rstrip()
    return head + "…"


def _label(item: Mapping[str, object], key: str) -> str:
    title = _plain(item.get(key))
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


def _score(value: object) -> str:
    """A rating out of ten, to one place. The publisher writes zero for no rating."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    # The range check also excludes NaN and infinities without coercing a huge integer to float.
    if not 0 < value <= 10:
        return ""
    text = f"{value:.1f}"
    return "" if text == "0.0" else text


def _count(value: object, limit: int) -> str:
    return str(value) if type(value) is int and 0 < value <= limit else ""


def _day(value: object) -> str:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def _details(item: Mapping[str, object]) -> dict[str, str]:
    """The chosen-title facts this list already carries, without the empty ones."""
    found: dict[str, str] = {}
    for key, units in (("certification", 16), ("rating", 16), *_DETAIL_TEXT):
        try:
            found[key] = _clip(_label(item, key), units)
        except _InvalidField:
            continue
    # The card shows the certification, or the source's own content rating without one.
    rating = found.pop("rating", "")
    found["certification"] = found.get("certification") or rating
    found["released"] = _day(item.get("release_date"))
    found["tmdb"] = _score(item.get("tmdb_score"))
    found["imdb"] = _score(item.get("imdb_rating"))
    found["critics"] = _count(item.get("rt_critics"), 100)
    found["audience"] = _count(item.get("rt_audience"), 100)
    found["revenue"] = _count(item.get("revenue"), _MAX_REVENUE)
    # Whether a configured theater lists the film. This list never holds the times.
    found["showing"] = "yes" if item.get("has_showtimes") is True else ""
    found["liked"] = "yes" if item.get("liked") is True else ""
    return {key: text for key, text in found.items() if text}


def _length(minutes: int) -> str:
    return " ".join(f"{part}{unit}" for part, unit in ((minutes // 60, "h"), (minutes % 60, "m")) if part)


def _money(amount: int) -> str:
    if amount >= 999_500_000:
        tenths = (amount + 50_000_000) // 100_000_000
        return f"${tenths // 10}.{tenths % 10}B"
    return f"${(amount + 500_000) // 1_000_000}M" if amount >= 1_000_000 else f"${amount:,}"


def title_lines(row: Mapping[str, str], facts: Mapping[str, str]) -> list[str]:
    """The lines below a chosen title, in the order the Home Assistant card shows them. Empty ones are left out."""
    released = facts.get("released")
    made = f"{day:%b} {day.day}, {day.year}" if released and (day := date.fromisoformat(released)) else row["year"]
    director, revenue = facts.get("director"), facts.get("revenue")
    lines = (
        (facts.get("certification"), _length(int(facts.get("runtime") or row["runtime"] or 0)), facts.get("genres")),
        (director and f"Dir. {director}", made, revenue and f"{_money(int(revenue))} box office"),
        (facts.get("subtitle"),),
    )
    return [" · ".join(filter(None, line)) for line in lines if any(line)]


def _ratings(facts: Mapping[str, str]) -> list[list[str]]:
    """Each score with its name and its logo. art_reference picks the logo, so it knows which score is fresh."""
    names = (("TMDb", "tmdb", ""), ("IMDb", "imdb", ""), ("RT critics", "critics", "%"), ("RT audience", "audience", "%"))
    return [[name, score + unit, f"{source}/{score}"] for name, source, unit in names if (score := facts.get(source))]


def _category_rows(
    slug: str, raw: object
) -> tuple[list[dict[str, str]], list[str | None], list[dict[str, str]]]:
    """The category's rows and, in step, each kept row's own approved poster path and details."""
    if not isinstance(raw, list) or len(raw) > _MAX_SOURCE_ITEMS:
        return [], [], []
    rows: list[dict[str, str]] = []
    art: list[str | None] = []
    details: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for value in raw:
        try:
            item = _object(value)
            if not _visible(item) or item.get("private", False) is not False:
                continue
            title = _clip(_label(item, "title"))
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
        details.append(_details(item))
        if len(rows) == _MAX_TITLES:
            break
    return rows, art, details


def _parts(
    attrs: object,
) -> tuple[list[dict[str, str]], tuple[str | None, ...], tuple[dict[str, str], ...]]:
    categories = attrs.get("categories") if isinstance(attrs, Mapping) else None
    if not isinstance(categories, Mapping):
        return [], (), ()
    rows: list[dict[str, str]] = []
    art: list[str | None] = []
    details: list[dict[str, str]] = []
    for slug in CATEGORIES:
        category_rows, category_art, category_details = _category_rows(slug, categories.get(slug))
        rows.extend(category_rows)
        art.extend(category_art)
        details.extend(category_details)
    return rows, tuple(art), tuple(details)


def movie_rows(attrs: Mapping[str, object]) -> list[dict[str, str]]:
    """Return up to twenty visible titles per known category, in published order."""
    return _parts(attrs)[0]


@dataclass(frozen=True)
class MovieListing:
    """Only a sanitized upstream listing can reach the projection."""

    rows: list[dict[str, str]]
    reported: tuple[str, ...]
    # Server-only: each row's approved poster path or None, in row order. Never sent.
    art: tuple[str | None, ...] = ()
    # Each row's bounded facts, in row order; an empty mapping when it has none.
    details: tuple[dict[str, str], ...] = ()


def art_rows(movies: MovieListing) -> list[dict[str, object]]:
    """The rows as sent: a row gains ``art`` with an approved poster and ``details`` with any fact or line."""
    art = movies.art if len(movies.art) == len(movies.rows) else (None,) * len(movies.rows)
    details = movies.details if len(movies.details) == len(movies.rows) else ({},) * len(movies.rows)
    rows: list[dict[str, object]] = []
    for row, path, facts in zip(movies.rows, art, details, strict=True):
        sent: dict[str, object] = {**row}
        if (revision := art_revision(path)) is not None:
            sent[ART_KEY] = revision
        said = {**facts, "lines": title_lines(row, facts), "ratings": _ratings(facts)}
        if said := {key: words for key, words in said.items() if words}:
            sent[DETAILS_KEY] = said
        rows.append(sent)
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
    rows, art, details = _parts({"categories": raw})
    return MovieListing(rows, reported, art, details)
