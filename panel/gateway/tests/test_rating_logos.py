"""The logos beside a film's ratings: fixed pictures, chosen by the original card's rule."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from panel_gateway.rating_logos import rating_logo


def test_every_rating_of_the_card_has_a_logo_of_one_height() -> None:
    found = [rating_logo(source, "91") for source in ("tmdb", "imdb", "critics", "audience")]
    assert len(set(found)) == 4 and None not in found
    for data in found:
        im = Image.open(io.BytesIO(data or b""))
        assert im.format == "PNG" and im.height == 40 and im.info.get("transparency")


@pytest.mark.parametrize("source", ["critics", "audience"])
def test_sixty_percent_and_more_is_fresh(source: str) -> None:
    fresh = rating_logo(source, "100")
    assert rating_logo(source, "60") == fresh != rating_logo(source, "59") == rating_logo(source, "1")


@pytest.mark.parametrize(("source", "score"), [
    ("plex", "9"), ("", "9"), ("critics-rotten", "9"), ("../tmdb", "9"),
])
def test_anything_else_has_none(source: str, score: str) -> None:
    assert rating_logo(source, score) is None


def test_an_odd_score_never_fails() -> None:
    assert rating_logo("critics", "²") == rating_logo("critics", "x" * 5000) == rating_logo("critics", "9" * 5000) == rating_logo("critics", "91")
