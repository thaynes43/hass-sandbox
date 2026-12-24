"""The form for Photo settings: its fields, their limits and their words.

A display draws what stands here and sends back plain settings. ``photo_config`` is what accepts or refuses them.
"""

from __future__ import annotations

from typing import Any

from panel_gateway.photo_config import MAX_ALIASES, MAX_METADATA

_TIMED = "Saved time and time zone are preserved. Clear to choose a date."
_SOURCES = [["all_photos", "All photos"], ["search", "Search"], ["album", "Album"]]


def _number(key: str, label: str, most: int) -> dict[str, Any]:
    return {"key": key, "label": label, "kind": "number", "min": 1, "max": most}


def _filter(*own: dict[str, Any], always: bool = False) -> list[dict[str, Any]]:
    """The fields of a filter with this source. ``none`` is what a filter has that does not name the field."""
    return [
        {"key": "name", "label": "Filter name", "required": True},
        {"key": "selection", "label": "Choose photos from", "choices": _SOURCES},
        *own,
        {"key": "people", "label": "People"},
        {"key": "location", "label": "Location", "wide": True, "from": "aliases", "example": "Location alias or Immich city name"},
        {"key": "taken_after", "label": "Taken after", "kind": "date", "timed": _TIMED},
        {"key": "taken_before", "label": "Taken before", "kind": "date", "timed": _TIMED},
        {"key": "recurring_date_ranges", "label": "On these days, every year"},
        {"key": "favorites_only", "label": "Favorited photos only", "kind": "checkbox", "none": False},
        {"key": "randomize", "label": "Randomize" + " (always on)" * always, "kind": "checkbox", "none": True, "off": always},
    ]


PHOTO_FORM: dict[str, Any] = {
    "all_photos": _filter(always=True),
    "search": _filter(
        {"key": "search_query", "label": "Search for", "wide": True, "required": True, "example": "Beach sunsets, birthday parties…"},
        # Only a random choice has a pool.
        {**_number("search_pool_size", "Search pool size", 1000), "none": 250, "with": "randomize",
         "hint": "Randomly choose from this many search results."},
    ),
    "album": _filter(
        {"key": "album_name", "label": "Album", "wide": True, "required": True, "from": "albums", "example": "Choose or type an album name"},
    ),
    "preferences": [
        {**_number("num_photos", "Photos per batch", 1000), "required": True},
        {**_number("update_interval_minutes", "Refresh every (minutes)", 525600), "required": True},
        {**_number("people_cutoff", "People suggestions", 99), "required": True},
        {"key": "show_favorite_people_only", "label": "Suggest favorite people only", "kind": "checkbox"},
    ],
    "places": [
        {"key": key, "label": label, "length": 128}
        for key, label in (("city", "City"), ("state", "State or region"), ("country", "Country"))
    ],
    "most": {"aliases": MAX_ALIASES, "people": MAX_METADATA},
    "words": {
        "person": "Choose or type a person’s name",
        "days": "Use MM-DD. Leave the end empty for a single day. Dates include both ends and can cross New Year.",
        "anyday": "Any day of the year can match.",
        "favorites": "Favorite people",
        "nobody": "No favorite people selected.",
        "favorite": "Add a favorite person",
        "choose": "Choose a person",
        "aliases": "Location aliases",
        "noalias": "No location aliases yet.",
        "used": "In use by a filter.",
        "needed": "At least one location field is required.",
        "alias": "Add a location alias",
        "example": "For example, Home",
        "taken": "Name already used.",
        "reserved": "Choose another alias name.",
        "full": f"Up to {MAX_ALIASES} aliases can be configured.",
        "both": "Name and one location required.",
    },
}
