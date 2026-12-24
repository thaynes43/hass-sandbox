"""What the form offers is what the validator takes: every setting, every choice and every limit."""

from __future__ import annotations

import json
from typing import Any

import pytest

from panel_gateway.photo_config import _CONFIG_FIELDS, _FILTER_FIELDS, _config, _filter
from panel_gateway.photo_form import PHOTO_FORM

SOURCES = ("all_photos", "search", "album")
OWN = {"all_photos": {}, "search": {"search_query": "sunsets"}, "album": {"album_name": "Trip"}}
CONFIG: dict[str, Any] = {
    "filters": [{"name": "Trips", "selection": "all_photos"}], "num_photos": 10, "update_interval_minutes": 60,
    "download_quality": "original", "location_aliases": {}, "favorite_people": [], "people_cutoff": 5,
    "show_favorite_people_only": False,
}


def _fields(page: str) -> dict[str, dict[str, Any]]:
    fields = {field["key"]: field for field in PHOTO_FORM[page]}
    assert len(fields) == len(PHOTO_FORM[page])
    return fields


def test_every_setting_has_its_field() -> None:
    # A filter is paused by a key of its own. No display has ever changed the rating or the quality.
    assert set().union(*map(_fields, SOURCES)) == _FILTER_FIELDS - {"paused", "rating"}
    # The filters have their own page, and the lists of people and places are drawn below the fields.
    assert set(_fields("preferences")) == _CONFIG_FIELDS - {
        "filters", "download_quality", "location_aliases", "favorite_people",
    }
    assert set(_fields("places")) == {"city", "state", "country"}


@pytest.mark.parametrize("source", SOURCES)
def test_a_source_has_exactly_the_fields_that_it_takes(source: str) -> None:
    fields = _fields(source)
    assert [name for name, _ in fields["selection"]["choices"]] == list(SOURCES)
    assert _filter({"name": "Trips", "selection": source, **OWN[source]})["selection"] == source
    for own in {key for page in SOURCES for key in OWN[page]}:
        assert (own in fields) == (own in OWN[source])
        assert own not in fields or fields[own]["required"]
    assert ("search_pool_size" in fields) == (source == "search")


@pytest.mark.parametrize("field", _fields("search").values(), ids=lambda field: field["key"])
def test_a_filter_does_not_name_what_it_has_anyway(field: dict[str, Any]) -> None:
    item = {"name": "Trips", "selection": "search", **OWN["search"]}
    if "none" in field:
        assert _filter({**item, field["key"]: field["none"]}) == item


@pytest.mark.parametrize(("page", "key"), [
    (page, field["key"]) for page in ("search", "preferences") for field in PHOTO_FORM[page] if field.get("kind") == "number"
])
def test_the_limits_of_a_number_are_those_of_the_validator(page: str, key: str) -> None:
    def take(value: int) -> object:
        if page == "preferences":
            return _config({**CONFIG, key: value})
        return _filter({"name": "Trips", "selection": page, **OWN[page], key: value})

    least, most = (_fields(page)[key][end] for end in ("min", "max"))
    take(least)
    take(most)
    for beyond in (least - 1, most + 1):
        with pytest.raises(ValueError, match="integer"):
            take(beyond)


def test_places_and_the_number_of_aliases_end_where_the_validator_ends() -> None:
    for key, field in _fields("places").items():
        _config({**CONFIG, "location_aliases": {"Home": {key: "x" * field["length"]}}})
        with pytest.raises(ValueError, match="text"):
            _config({**CONFIG, "location_aliases": {"Home": {key: "x" * (field["length"] + 1)}}})
    most = PHOTO_FORM["most"]
    for key, some in (
        ("location_aliases", lambda count: {f"Place {at}": {"city": "Town"} for at in range(count)}),
        ("favorite_people", lambda count: [f"Person {at}" for at in range(count)]),
    ):
        limit = most["aliases" if key == "location_aliases" else "people"]
        _config({**CONFIG, key: some(limit)})
        with pytest.raises(ValueError):
            _config({**CONFIG, key: some(limit + 1)})


def test_a_random_choice_from_all_photos_stays_on() -> None:
    assert _fields("all_photos")["randomize"]["off"]
    with pytest.raises(ValueError, match="randomize"):
        _filter({"name": "Trips", "selection": "all_photos", "randomize": False})
    assert not any(_fields(source)["randomize"]["off"] for source in ("search", "album"))


def test_the_form_holds_words_and_nothing_of_the_house() -> None:
    assert all(type(words) is str and words for words in PHOTO_FORM["words"].values())
    assert len(json.dumps(PHOTO_FORM)) < 8_000
