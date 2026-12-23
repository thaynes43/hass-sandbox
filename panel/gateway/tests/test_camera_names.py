"""The camera wall's short names. All labels here are made up."""

from __future__ import annotations

import pytest

from panel_gateway.camera_names import NAME_KEY, camera_names
from panel_gateway.connected import load_policy, project_view
from tests.test_connected import _item, binding


@pytest.mark.parametrize(("label", "name"), [
    ("G4 Doorbell Pro PoE High resolution channel", "Doorbell"),
    ("West G6 Pro Bullet Medium resolution channel", "West"),
    ("East Gate G5 Dome Medium resolution channel", "East Gate"),
    ("North Hall - G6 Instant - low resolution channel", "North Hall"),
    ("Upper Deck AI Pro MEDIUM RESOLUTION CHANNEL", "Upper Deck"),
    ("Dock G6 Pro Medium resolution channel", "Dock"),
])
def test_a_name_drops_channel_metadata_and_known_hardware_suffixes(label: str, name: str) -> None:
    assert camera_names([label]) == (name,)


def test_only_an_ambiguous_place_needs_a_type_a_model_or_a_number() -> None:
    assert camera_names([
        "Court AI Turret Medium resolution channel",
        "Court G6 PTZ Medium resolution channel",
        "Ramp G5 Pro High resolution channel",
        "Ramp G6 Pro High resolution channel",
        "Lobby G5 Dome Low resolution channel",
        "Lobby G5 Dome High resolution channel",
    ]) == ("Court Turret", "Court PTZ", "Ramp G5 Pro", "Ramp G6 Pro", "Lobby #5", "Lobby #6")
    assert camera_names(["Bay", "Bay", "Bay #1"]) == ("Bay #2", "Bay #3", "Bay #1")
    assert camera_names(["bay", "BAY"]) == ("bay #1", "BAY #2")


def test_custom_names_unknown_models_internal_words_and_meaningful_numbers_stay() -> None:
    assert camera_names(["Camera 1", "High Street", "G5 Dome", "Gate Q9 Pro", "  Café    2  ", "High resolution channel"]) == (
        "Camera 1", "High Street", "G5 Dome", "Gate Q9 Pro", "Café 2", "Camera",
    )


def test_home_names_its_wall_in_the_order_a_display_shows_it() -> None:
    data = binding()
    data["views"]["home"] = [
        # Declared out of key order. A display sorts the keys, and the number is the place on the wall.
        _item("cam_c", "camera.c", "cameras", []) | {"label": "Lobby G5 Dome High resolution channel"},
        _item("cam_a", "camera.a", "cameras", []) | {"label": "Lobby G5 Dome Low resolution channel"},
        _item("cam_b", "camera.b", "cameras", []) | {"label": "Front Step"},
        _item("cam_0", "sensor.zero", "cameras", []) | {"label": "Lobby"},  # Not a camera, so it has no tile.
    ]
    rows = project_view(load_policy(data), "home", {"camera.a": "idle"}, {})
    assert {key: (row["label"], row.get(NAME_KEY)) for key, row in rows.items()} == {
        # The label itself stays: Home and the plain list still show it.
        "cam_c": ("Lobby G5 Dome High resolution channel", "Lobby #3"),
        "cam_a": ("Lobby G5 Dome Low resolution channel", "Lobby #1"),
        "cam_b": ("Front Step", None),
        "cam_0": ("Lobby", None),
    }
