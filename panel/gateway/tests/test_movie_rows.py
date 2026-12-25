from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.movie_rows import (
    CATEGORIES,
    MovieListing,
    art_rows,
    listing,
    movie_rows,
)

ROW_KEYS = ["category", "title", "year", "runtime"]


def item(title: object, **fields: object) -> dict[str, object]:
    return {"id": f"tmdb-{abs(hash(str(title))) % 100000}", "title": title, **fields}


def published(**categories: object) -> dict[str, object]:
    return {"categories": categories}


def titles(rows: list[dict[str, str]], category: str) -> list[str]:
    return [row["title"] for row in rows if row["category"] == category]


def test_publisher_shaped_rows_keep_only_four_string_fields() -> None:
    attrs = published(
        plex_movies=[
            {
                "id": "plex-4412",
                "title": "Sample Harbor",
                "year": 2024,
                "runtime_min": 118,
                "poster": "/local/media_posters/plex-4412.jpg?t=1",
                "poster_path": "/abc.jpg",
                "local_poster": "plex-4412.jpg",
                "rating": "PG-13",
                "tmdb_score": 7.4,
                "liked": True,
                "summary": "secret plot",
                "added_at": "2025-01-01T00:00:00",
                "tmdb_id": 4412,
            }
        ]
    )
    attrs["hidden_eligible"] = {"plex_movies": [item("Hidden Gem", hidden=True)]}
    attrs["fetch_status"] = {"tautulli": "ok"}

    rows = movie_rows(attrs)

    assert rows == [
        {"category": "plex_movies", "title": "Sample Harbor", "year": "2024", "runtime": "118"}
    ]
    assert list(rows[0]) == ROW_KEYS
    blob = json.dumps(rows)
    for leaked in ("plex-4412", "/local", "poster", "PG-13", "secret", "Hidden Gem", "4412"):
        assert leaked not in blob


def test_categories_follow_fixed_order_regardless_of_publisher_key_order() -> None:
    attrs = {
        "categories": {
            "coming_soon": [item("Dawn")],
            "plex_shows": [item("Crest")],
            "unknown_slug": [item("Elsewhere")],
            "plex_movies": [item("Brook")],
            "in_theaters": [item("Arc")],
        }
    }

    rows = movie_rows(attrs)

    assert [row["category"] for row in rows] == list(CATEGORIES)
    assert [row["title"] for row in rows] == ["Arc", "Brook", "Crest", "Dawn"]


def test_each_category_caps_at_twenty_distinct_titles_in_published_order() -> None:
    names = [f"Film {letter}" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
    attrs = published(
        in_theaters=[item(name) for name in names],
        coming_soon=[item(name) for name in reversed(names)],
    )

    rows = movie_rows(attrs)

    assert titles(rows, "in_theaters") == names[:20]
    assert titles(rows, "coming_soon") == list(reversed(names))[:20]
    assert len(rows) == 40


def test_duplicates_collapse_to_first_and_do_not_consume_the_cap() -> None:
    entries = [item("Echo", year=2020), item("echo  ", year=1999), item("ECHO", year=2020, runtime_min=90)]
    entries += [item(f"Title {n}") for n in range(23)]

    rows = movie_rows(published(plex_shows=entries))

    shows = [row for row in rows if row["category"] == "plex_shows"]
    assert shows[0] == {"category": "plex_shows", "title": "Echo", "year": "2020", "runtime": ""}
    assert [row["title"] for row in shows] == ["Echo", "echo"] + [f"Title {n}" for n in range(18)]
    assert shows[1]["year"] == "1999"


def test_same_title_may_appear_in_different_categories() -> None:
    rows = movie_rows(published(in_theaters=[item("Twin")], coming_soon=[item("Twin")]))

    assert [(row["category"], row["title"]) for row in rows] == [
        ("in_theaters", "Twin"),
        ("coming_soon", "Twin"),
    ]


@pytest.mark.parametrize("hidden", [True, "true", "yes", 1, None])
def test_hidden_or_unclear_hidden_entries_are_skipped(hidden: object) -> None:
    rows = movie_rows(published(in_theaters=[item("Shown"), item("Masked", hidden=hidden)]))

    assert titles(rows, "in_theaters") == ["Shown"]


@pytest.mark.parametrize("hidden", [False, "false"])
def test_explicitly_visible_entries_are_kept(hidden: object) -> None:
    rows = movie_rows(published(in_theaters=[item("Shown", hidden=hidden)]))

    assert titles(rows, "in_theaters") == ["Shown"]


@pytest.mark.parametrize(
    "title",
    [
        None,
        "",
        "   ",
        17,
        ["List"],
        "<b>Bold</b>",
        "Tom &amp; Jerry",
        "See https://example.test",
        "visit example.com now",
        "/local/media_posters/x.jpg",
        "Line\nBreak",
        "Tab\tbed",
        "Zero\u200bWidth",
        "abcdef0123456789abcdef01",
        "x" * 1025,
        "javascript:alert(1)",
    ],
)
def test_unsafe_or_malformed_titles_are_dropped(title: object) -> None:
    rows = movie_rows(published(plex_movies=[item(title), item("Kept")]))

    assert titles(rows, "plex_movies") == ["Kept"]


def test_title_echoing_its_identifier_is_dropped() -> None:
    entries = [
        {"id": "plex-991", "title": "Leak plex-991"},
        {"id": "12", "title": "Apollo 12"},
    ]

    rows = movie_rows(published(plex_movies=entries))

    assert titles(rows, "plex_movies") == ["Apollo 12"]


def test_safe_punctuation_and_unicode_titles_survive_trimmed() -> None:
    entries = [
        item("  Amélie  "),
        item("Mission: Impossible – Dead Reckoning"),
        item("Spider-Man: Across the Spider-Verse"),
        item("Tom & Jerry"),
        item("千と千尋の神隠し"),
    ]

    rows = movie_rows(published(in_theaters=entries))

    assert titles(rows, "in_theaters") == [
        "Amélie",
        "Mission: Impossible – Dead Reckoning",
        "Spider-Man: Across the Spider-Verse",
        "Tom & Jerry",
        "千と千尋の神隠し",
    ]


def test_long_titles_clip_to_eighty_utf16_units_without_splitting_pairs() -> None:
    exact = "a" * 80
    long_ascii = "b" * 200
    astral = "\U0001f3ac" * 60  # 120 UTF-16 units

    rows = movie_rows(published(coming_soon=[item(exact), item(long_ascii), item(astral)]))

    got = titles(rows, "coming_soon")
    assert got[0] == exact
    assert got[1] == "b" * 79 + "…"
    assert got[2] == "\U0001f3ac" * 39 + "…"
    for text in got:
        assert len(text.encode("utf-16-le")) // 2 <= 80
        text.encode("utf-8")  # no lone surrogates


def test_titles_identical_after_clipping_are_deduplicated() -> None:
    stem = "c" * 79
    rows = movie_rows(published(plex_movies=[item(stem + "X" * 5), item(stem + "Y" * 5)]))

    assert titles(rows, "plex_movies") == [stem + "…"]


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, "2024"),
        ("1999", "1999"),
        (None, ""),
        (0, ""),
        (999, ""),
        (10000, ""),
        (-2024, ""),
        (True, ""),
        (2024.0, ""),
        ("24", ""),
        ("0999", ""),
        ("２０２４", ""),
        ("2024 ", ""),
        ("year", ""),
    ],
)
def test_year_is_optional_four_digit_string(year: object, expected: str) -> None:
    rows = movie_rows(published(in_theaters=[item("Dated", year=year)]))

    assert rows == [{"category": "in_theaters", "title": "Dated", "year": expected, "runtime": ""}]


@pytest.mark.parametrize(
    ("runtime", "expected"),
    [
        (118, "118"),
        (1, "1"),
        (1440, "1440"),
        (None, ""),
        (0, ""),
        (-5, ""),
        (1441, ""),
        (True, ""),
        (90.5, ""),
        ("118", ""),
    ],
)
def test_runtime_is_optional_minute_digits(runtime: object, expected: str) -> None:
    rows = movie_rows(published(plex_shows=[item("Timed", runtime_min=runtime)]))

    assert rows[0]["runtime"] == expected
    assert rows[0]["runtime"] == "" or rows[0]["runtime"].isdigit()


def test_missing_year_and_runtime_keys_yield_empty_strings() -> None:
    rows = movie_rows(published(in_theaters=[{"title": "Bare"}]))

    assert rows == [{"category": "in_theaters", "title": "Bare", "year": "", "runtime": ""}]


@pytest.mark.parametrize(
    "attrs",
    [
        {},
        {"categories": None},
        {"categories": []},
        {"categories": "in_theaters"},
        {"categories": {}},
        {"hidden_eligible": {"in_theaters": [{"title": "Only Hidden"}]}},
    ],
)
def test_missing_or_malformed_categories_yield_no_rows(attrs: dict[str, object]) -> None:
    assert movie_rows(attrs) == []


def test_malformed_category_lists_and_items_are_isolated() -> None:
    attrs = published(
        in_theaters={"title": "Not a list"},
        plex_movies=[None, "Loose string", 7, ["nested"], item("Good")],
        plex_shows="Show",
        coming_soon=[item("Soon")],
    )

    rows = movie_rows(attrs)

    assert [(row["category"], row["title"]) for row in rows] == [
        ("plex_movies", "Good"),
        ("coming_soon", "Soon"),
    ]


def test_oversized_source_list_is_rejected_as_malformed() -> None:
    attrs = published(
        in_theaters=[item(f"Many {n}") for n in range(129)],
        plex_movies=[item(f"Bounded {n}") for n in range(128)],
    )

    rows = movie_rows(attrs)

    assert titles(rows, "in_theaters") == []
    assert titles(rows, "plex_movies") == [f"Bounded {n}" for n in range(20)]


def test_total_output_is_bounded_and_all_strings() -> None:
    attrs = published(**{slug: [item(f"{slug} {n}", year=2000 + n) for n in range(20)] for slug in CATEGORIES})

    rows = movie_rows(attrs)

    assert len(rows) == 80
    for row in rows:
        assert list(row) == ROW_KEYS
        assert all(type(value) is str for value in row.values())
        assert row["category"] in CATEGORIES


def test_input_is_not_mutated() -> None:
    entry = item("Stable", year=2001, runtime_min=100, poster="/local/x.jpg")
    attrs = published(in_theaters=[entry])
    snapshot = json.dumps(attrs, sort_keys=True)

    movie_rows(attrs)

    assert json.dumps(attrs, sort_keys=True) == snapshot


FACTS: dict[str, object] = {
    "subtitle": "Opens Jan 9",
    "rating": "NR",
    "certification": "PG-13",
    "genres": "Drama, Sci-Fi & Fantasy",
    "director": "A. B. Sample",
    "tagline": "Every tide turns.",
    "release_date": "2031-01-09",
    "tmdb_score": 7.449,
    "imdb_rating": 8,
    "rt_critics": 91,
    "rt_audience": 100,
    "revenue": 120_400_000,
    "has_showtimes": True,
}


def _facts(row: Mapping[str, object]) -> dict[str, object]:
    """What a row says of its title, without the finished lines and scores."""
    details = row.get("details", {})
    assert isinstance(details, dict)
    return {name: fact for name, fact in details.items() if name not in ("lines", "ratings")}


def sent(**categories: object) -> list[dict[str, object]]:
    kept = listing(categories)
    assert kept is not None
    return art_rows(kept)


def test_a_title_sends_only_the_named_facts_its_list_already_carries() -> None:
    private = {
        "summary": "secret plot", "tmdb_id": 4412, "poster_path": "/abc.jpg", "liked": True,
        "added_at": "2030-12-01T00:00:00", "vote_count": 5150, "tmdb_popularity": 61.5, "source": "tmdb",
    }
    [row] = sent(coming_soon=[item("Sample Harbor", **FACTS, **private)])

    assert _facts(row) == {
        "subtitle": "Opens Jan 9",
        "certification": "PG-13",
        "genres": "Drama, Sci-Fi & Fantasy",
        "director": "A. B. Sample",
        "tagline": "Every tide turns.",
        "released": "2031-01-09",
        "tmdb": "7.4",
        "imdb": "8.0",
        "critics": "91",
        "audience": "100",
        "revenue": "120400000",
        "showing": "yes",
        "liked": "yes",
    }
    blob = json.dumps(row)
    # The one preference a row carries is this yes, once, under this name (OP1448).
    assert blob.count("like") == 1 and '"liked": "yes"' in blob
    for leaked in ("tmdb-", "secret", "4412", "abc.jpg", "2030-12", "5150", "61.5", "source"):
        assert leaked not in blob


@pytest.mark.parametrize("value", [False, None, 1, "true", "yes", "2030-12-01T00:00:00", [True], {"by": "Sample"}])
def test_only_an_exact_true_sends_a_like(value: object) -> None:
    [row] = sent(coming_soon=[item("Sample Harbor", liked=value)])
    assert "like" not in json.dumps(row)


def test_a_like_on_a_hidden_title_is_not_sent() -> None:
    rows = sent(coming_soon=[item("Sample Harbor"), item("Sample Tide", liked=True, hidden=True)])
    assert [row["title"] for row in rows] == ["Sample Harbor"]
    assert "like" not in json.dumps(rows)


def test_a_content_rating_stands_in_only_without_a_certification() -> None:
    rows = sent(plex_shows=[item("One", rating="TV-14"), item("Two", rating="NR", certification="PG")])

    assert [_facts(row) for row in rows] == [{"certification": "TV-14"}, {"certification": "PG"}]


def test_a_row_without_facts_says_only_its_year() -> None:
    [row, bare] = sent(plex_movies=[item("Plain", year=2031), item("Bare")])

    assert row == {"category": "plex_movies", "title": "Plain", "year": "2031", "runtime": "", "details": {"lines": ["2031"]}}
    assert bare == {"category": "plex_movies", "title": "Bare", "year": "", "runtime": ""}


@pytest.mark.parametrize("case", json.loads((Path(__file__).resolve().parents[2] / "client/tests/movie-words.json").read_text()))
def test_an_opened_title_reads_as_the_home_assistant_card_words_it(case: dict[str, Any]) -> None:
    """The display's own tests draw the first of these cases."""
    row = {"category": "plex_movies", "title": "Kept", "year": case["year"], "runtime": case["runtime"]}
    [found] = art_rows(MovieListing([row], ("plex_movies",), (), (case["facts"],)))
    details = found.get("details", {})
    assert isinstance(details, dict)
    assert (details.get("lines", []), details.get("ratings", [])) == (case["lines"], case["ratings"])
    # Nothing is said of what is not known, and an older display still finds the facts themselves.
    assert _facts(found) == case["facts"] and all(details.values())


@pytest.mark.parametrize(
    "fields",
    [
        dict.fromkeys(FACTS),
        dict.fromkeys(FACTS, ""),
        dict.fromkeys(FACTS, 0),
        dict.fromkeys(FACTS, -1),
        {key: ["Sample"] for key in FACTS},
        {key: {"a": 1} for key in FACTS},
        dict.fromkeys(FACTS, "<b>Bold</b>"),
        dict.fromkeys(FACTS, "https://example.test/x"),
        dict.fromkeys(FACTS, "x" * 1025),
        {"tmdb_score": float("nan"), "imdb_rating": float("inf")},
        {"tmdb_score": 10**400, "imdb_rating": -(10**400)},
        {"tmdb_score": 10.1, "imdb_rating": "8.1", "rt_critics": 101, "rt_audience": 55.5},
        {"tmdb_score": True, "imdb_rating": 0.01, "rt_critics": True, "revenue": 10**11},
        {"release_date": "2031-02-30"},
        {"release_date": "2031-02-03T00:00"},
        {"release_date": "20310203"},
        {"has_showtimes": "true"},
        {"has_showtimes": 1},
    ],
)
def test_a_malformed_fact_is_left_out_and_never_costs_its_row(fields: dict[str, object]) -> None:
    [row] = sent(in_theaters=[item("Kept", **fields)])

    assert row == {"category": "in_theaters", "title": "Kept", "year": "", "runtime": ""}


def test_a_fact_that_echoes_an_identifier_is_left_out() -> None:
    entry = {
        "id": "plex-991", "title": "Kept", "tagline": "See plex-991", "director": "abcdef0123456789abcdef01",
        "genres": "Drama",
    }
    [row] = sent(plex_movies=[entry])

    assert _facts(row) == {"genres": "Drama"}


def test_long_facts_are_clipped_within_their_own_limit() -> None:
    long = "é😀" * 200
    [row] = sent(plex_movies=[item("Kept", **dict.fromkeys(("tagline", "genres", "certification"), long))])

    details = row["details"]
    assert isinstance(details, dict)
    for key, units in (("tagline", 160), ("genres", 80), ("certification", 16)):
        assert details[key].endswith("…")
        assert len(details[key].encode("utf-16-le")) <= units * 2


def test_facts_stay_with_their_own_row_past_hidden_duplicate_and_bad_entries() -> None:
    rows = sent(
        in_theaters=[
            item("Masked", hidden=True, director="No One"),
            item("First", director="Ada"),
            item("first", director="Copy"),
            item("<i>Bad</i>", director="Bad"),
            item("Second"),
            item("Third", director="Cam"),
        ],
        plex_shows=[item("First", director="Dee")],
    )

    assert [(row["title"], _facts(row)) for row in rows] == [
        ("First", {"director": "Ada"}), ("Second", {}), ("Third", {"director": "Cam"}), ("First", {"director": "Dee"}),
    ]


def test_details_that_do_not_line_up_with_the_rows_are_not_sent() -> None:
    row = {"category": "plex_movies", "title": "Kept", "year": "", "runtime": ""}

    assert art_rows(MovieListing([row], ("plex_movies",), (None,), ())) == [row]
    assert art_rows(MovieListing([row], ("plex_movies",), (), ({"genres": "Drama"},))) == [
        {**row, "details": {"genres": "Drama", "lines": ["Drama"]}}
    ]
