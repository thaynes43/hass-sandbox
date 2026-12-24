"""OP1327: server-only artwork paths and the opaque per-row ``art`` value. Synthetic data only."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

import pytest

from panel_gateway.art_frame import _approved
from panel_gateway.art_reference import (
    COVER_KEYS,
    Cover,
    art_reference,
    art_revision,
    countdown_art,
    countdown_path,
    current_art,
    idle_art,
    notice_art,
    player_art,
    player_cover,
    poster_art,
    shown_cover,
)
from panel_gateway.connected import load_policy, project_view
from panel_gateway.countdown_rows import compact_countdowns, countdown_rows
from panel_gateway.media_track import TRACK_KEYS
from panel_gateway.movie_rows import listing, movie_rows
from panel_gateway.photo_reference import photo_revision
from panel_gateway.policy import Policy
from panel_gateway.summaries import notification_idle_art, notification_rows
from panel_gateway.upstream import upstream_value
from tests.test_connected import LIGHT, _item, binding

MOVIES = "sensor.media_dashboard_status"
COUNTDOWN = "sensor.synthetic_countdown"
NOTICES = "sensor.synthetic_notices"
ART = re.compile(r"[0-9a-f]{24}")

POSTER_A = "/local/media-dashboard/posters/tmdb-1001.jpg?t=1765700000"
POSTER_B = "/local/media-dashboard/posters/plex-2002.jpg?t=0"
POSTER_HIDDEN = "/local/media-dashboard/posters/tmdb-3003.jpg?t=1765700001"
POSTER_PRIVATE = "/local/media-dashboard/posters/tmdb-4004.jpg?t=1765700002"
POSTER_DUPLICATE = "/local/media-dashboard/posters/tmdb-5005.jpg?t=1765700003"
POSTER_ELIGIBLE = "/local/media-dashboard/posters/tmdb-6006.jpg?t=1765700004"
UUID_A = "11111111-2222-4333-8444-555555555555"
UUID_B = "66666666-7777-4888-9999-aaaaaaaaaaaa"
UUID_C = "bbbbbbbb-cccc-4ddd-aeee-ffffffffffff"
COUNTDOWN_FILE_A = f"/local/countdown/images/{UUID_A}.png"
COUNTDOWN_A = f"{COUNTDOWN_FILE_A}?v=1765700010"
COUNTDOWN_FILE_B = f"/local/countdown/images/{UUID_B}.png"
COUNTDOWN_FILE_C = f"/local/countdown/images/{UUID_C}.png"
NOTICE_A = "/local/dashboard-notify/school_bus_pickup_1765700020.png?v=1765700021"
NOTICE_B = f"/local/dashboard-notify/detection_garage_{UUID_A}.png"
NOTICE_UNSAFE = "/local/dashboard-notify/go_to_work_1765700022.png?v=1765700023"

APPROVED = [POSTER_A, POSTER_B, COUNTDOWN_FILE_A, COUNTDOWN_A, NOTICE_A, NOTICE_B]
REJECTED: list[object] = [
    None, 7, b"/local/x.png", ["/local/x.png"], "", " " + POSTER_A, POSTER_A + " ", POSTER_A + "\n",
    "/local/media-dashboard/posters/tmdb-1001.jpg",  # the publisher always appends ?t=
    "/local/media-dashboard/posters/tmdb-1001.jpg?t=",
    "/local/media-dashboard/posters/tmdb-1001.jpg?t=1&x=1",
    "/local/media-dashboard/posters/tmdb-1001.jpg?v=1",
    "/local/media-dashboard/posters/tmdb-1001.jpg?t=1#x",
    "/local/media-dashboard/posters/tmdb-01.jpg?t=1",
    "/local/media-dashboard/posters/imdb-1001.jpg?t=1",
    "/local/media-dashboard/posters/tmdb-1001.png?t=1",
    "/local/media-dashboard/posters/.tmdb-1001.jpg?t=1",
    "/local/media-dashboard/posters/sub/tmdb-1001.jpg?t=1",
    "/local/media-dashboard/posters/../posters/tmdb-1001.jpg?t=1",
    "/local/media-dashboard/tmdb-1001.jpg?t=1",
    "/local/media_posters/plex-4412.jpg?t=1",
    "/local//media-dashboard/posters/tmdb-1001.jpg?t=1",
    "local/media-dashboard/posters/tmdb-1001.jpg?t=1",
    "/media/media-dashboard/posters/tmdb-1001.jpg?t=1",
    "https://example.test/local/media-dashboard/posters/tmdb-1001.jpg?t=1",
    "/local/media-dashboard/posters/tmdb-%31001.jpg?t=1",
    "/local/media-dashboard/posters/tmdb-１００１.jpg?t=1",
    "/local/countdown/images/countdown_1.png",
    "/local/countdown-app/" + UUID_A + ".png",
    COUNTDOWN_FILE_A + "?v=0",  # the card requests the bare path for version 0
    COUNTDOWN_FILE_A + "?t=1",
    f"/local/countdown/images/{UUID_C.upper()}.png",
    f"/local/countdown/images/{UUID_A}.jpg",
    f"/local/countdown/images/.{UUID_A}.png",
    "/local/dashboard-notify/no_notifications_1765700000.png",
    "/local/dashboard-notify/no_notifications_1765700000.png?v=1",
    "/local/dashboard-notify/.hidden.png",
    "/local/dashboard-notify/a/b.png",
    "/local/dashboard-notify/a..png",
    "/local/dashboard-notify/a.b.png",
    "/local/dashboard-notify/Upper.png",
    "/local/dashboard-notify/a.png?v=1&v=2",
    "/local/dashboard-notify/_a.png",
    "/local/dashboard-notify/a_.png",
    "/local/dashboard-notify/" + "a" * 250 + ".png",
    "/local/photo-frame/live/1/photo_0001.jpg",
    "/local/private", "/local/", "/config/www/dashboard-notify/a.png", "/api/camera_proxy/camera.x",
]


@pytest.mark.parametrize("path", APPROVED)
def test_exact_publisher_paths_are_kept_whole(path: str) -> None:
    assert art_reference(path) == path
    assert art_revision(path) == photo_revision(path)
    assert ART.fullmatch(photo_revision(path))


@pytest.mark.parametrize("value", REJECTED)
def test_anything_else_is_rejected_never_trimmed(value: object) -> None:
    assert art_reference(value) is None
    assert poster_art(value) is None and notice_art(value) is None
    assert art_revision(value if isinstance(value, str) else None) is None


def test_each_kind_accepts_only_its_own_publisher_shape() -> None:
    assert poster_art(POSTER_A) == POSTER_A and notice_art(NOTICE_A) == NOTICE_A
    assert poster_art(NOTICE_A) is None and poster_art(COUNTDOWN_A) is None
    assert notice_art(POSTER_A) is None and notice_art(COUNTDOWN_A) is None
    assert countdown_art({"image_url": POSTER_A, "image_version": 1}) is None
    assert countdown_art({"image_url": NOTICE_B, "image_version": 0}) is None
    assert [countdown_path(path) for path in (COUNTDOWN_A, COUNTDOWN_FILE_A, POSTER_A, NOTICE_A, None)] == [True, True, False, False, False]
    cover = "/api/media_player_proxy/media_player.synthetic?cache=0123456789abcdef"
    assert player_art(cover) == art_reference(cover) == cover
    assert poster_art(cover) is None and notice_art(cover) is None and not countdown_path(cover)
    for refused in (
        cover + "&token=x", cover.replace("cache", "token"), cover.replace("0123", "012G"), cover.split("?")[0],
        cover.replace("media_player.", "camera."), "https://example.test" + cover, POSTER_A, None,
    ):
        assert player_art(refused) is None


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"image_url": COUNTDOWN_FILE_A, "image_version": 1765700010}, COUNTDOWN_A),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": 0}, COUNTDOWN_FILE_A),
        ({"image_url": COUNTDOWN_FILE_A}, None),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": True}, None),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": "1"}, None),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": -1}, None),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": 1.5}, None),
        ({"image_url": COUNTDOWN_FILE_A, "image_version": 10**12}, None),
        ({"image_url": COUNTDOWN_A, "image_version": 1}, None),  # the publisher never puts a query here
        ({"image_url": "", "image_version": 0}, None),
        ({"image_url": "/local/countdown-app/countdown_1.png", "image_version": 1}, None),
        ([COUNTDOWN_FILE_A], None),
        (None, None),
    ],
)
def test_countdown_path_is_joined_as_the_card_joins_it(entry: object, expected: str | None) -> None:
    assert countdown_art(entry) == expected


def _categories() -> dict[str, object]:
    return {
        "in_theaters": [
            {"id": "tmdb-1001", "title": "Sample Harbor", "year": 2024, "runtime_min": 118, "poster": POSTER_A},
            {"id": "tmdb-3003", "title": "Hidden Gem", "hidden": True, "poster": POSTER_HIDDEN},
            {"id": "tmdb-4004", "title": "Private Reel", "private": True, "poster": POSTER_PRIVATE},
            {"id": "tmdb-5005", "title": "sample  harbor", "year": 2024, "poster": POSTER_DUPLICATE},
            {"id": "tmdb-7007", "title": "No Poster"},
            {"id": "tmdb-8008", "title": "Odd Poster", "poster": "/local/media_posters/tmdb-8008.jpg?t=1"},
        ],
        "plex_movies": [{"id": "plex-2002", "title": "Quiet Field", "poster": POSTER_B}],
    }


def _countdowns() -> dict[str, object]:
    def entry(uuid: str, title: str, version: int, **extra: object) -> dict[str, object]:
        return {
            "id": uuid, "title": title, "countdown_text": "3D 4H 5M", "target_datetime": "2027-01-01T09:00:00",
            "image_prompt": "a synthetic prompt", "image_filename": f"{uuid}.png",
            "image_url": f"/local/countdown/images/{uuid}.png", "image_version": version, **extra,
        }

    shown = entry(UUID_A, "Trip", 1765700010)
    return {
        "countdowns": [
            shown,
            entry(UUID_B, "Surprise", 1765700011, hidden=True),
            {**entry(UUID_C, "Past", 1765700012), "countdown_text": ""},
            {"id": "plain", "title": "Plain", "countdown_text": "NOW", "image_url": "", "image_version": 0},
        ],
        "active_countdown": shown,
    }


def _notifications() -> dict[str, object]:
    return {
        "notifications": [
            {"id": "school_bus_pickup", "text": "Bus soon", "image_url": NOTICE_A},
            {"id": "detection_garage", "text": "Garage activity", "image_url": NOTICE_B},
            {"id": "go_to_work", "text": "Visit /local/image.png", "image_url": NOTICE_UNSAFE},
            {"id": "plain", "text": "No picture"},
            {"id": "other_source", "text": "Odd picture", "image_url": "/local/private"},
        ],
        "active_index": 0,
        "placeholder_url": "/local/dashboard-notify/no_notifications_1765700000.png?v=1765700001",
    }


def _raw() -> dict[str, dict[str, object]]:
    movies: dict[str, object] = {
        "categories": _categories(),
        "hidden_eligible": {"in_theaters": [{"id": "tmdb-6006", "title": "Eligible", "poster": POSTER_ELIGIBLE}]},
    }
    return {MOVIES: movies, COUNTDOWN: _countdowns(), NOTICES: _notifications()}


STATES = {MOVIES: "ok", COUNTDOWN: "active", NOTICES: "5 notifications"}


def _policy(*, home: bool = True) -> Policy:
    data = binding()
    view = "home" if home else "rooms/shed"
    items = [
        _item("movies", MOVIES, "movies" if home else "sensors", label="Movies"),
        _item("countdown", COUNTDOWN, "countdown" if home else "sensors", label="Countdown"),
        _item("notices", NOTICES, "notifications" if home else "sensors", label="Notifications"),
    ]
    data["views"][view] += items
    return load_policy(data)


def _cache(policy: Policy, raw: Mapping[str, Mapping[str, object]]) -> dict[str, dict[str, object]]:
    """What the upstream holds: each allowed key, as ``upstream_value`` keeps it."""
    clean: dict[str, dict[str, object]] = {}
    for entity, allowed in policy.entity_attributes.items():
        data = raw.get(entity, {})
        clean[entity] = {k: v for k in allowed if k in data and (v := upstream_value(k, data[k])) is not None}
    return clean


def _rows(model: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return model["movies"]["movieRows"], model["countdown"]["countdowns"], model["notices"]["notices"]


def test_eligible_rows_gain_only_an_opaque_art_and_their_lines_and_others_keep_their_exact_shape() -> None:
    policy = _policy()
    model = project_view(policy, "home", STATES, _raw())
    movies, countdowns, notices = _rows(model)

    assert movies == [
        {"category": "in_theaters", "title": "Sample Harbor", "year": "2024", "runtime": "118",
         "art": photo_revision(POSTER_A), "details": {"lines": ["1h 58m", "2024"]}},
        {"category": "in_theaters", "title": "No Poster", "year": "", "runtime": ""},
        {"category": "in_theaters", "title": "Odd Poster", "year": "", "runtime": ""},
        {"category": "plex_movies", "title": "Quiet Field", "year": "", "runtime": "", "art": photo_revision(POSTER_B)},
    ]
    # Whether its day names the year depends on today: see test_countdown_rows.py.
    assert countdowns[0].pop("day").startswith("Fri, Jan 1")
    assert countdowns == [
        {"title": "Trip", "text": "3D 4H 5M", "target": "2027-01-01T09:00", "time": " · 9:00 AM", "active": True,
         "art": photo_revision(COUNTDOWN_A)},
        {"title": "Plain", "text": "NOW", "target": "", "active": False},
    ]
    assert notices == [
        {"text": "Bus soon", "active": True, "art": photo_revision(NOTICE_A)},
        {"text": "Garage activity", "active": False, "art": photo_revision(NOTICE_B)},
        {"text": "No picture", "active": False},
        {"text": "Odd picture", "active": False},
    ]
    for row in (*movies, *countdowns, *notices):
        assert "art" not in row or ART.fullmatch(row["art"])
    # The names of pictures are 24 random hex characters, and one in a thousand runs has "1001" in one of them.
    blob = re.sub(r'"art": "[0-9a-f]{24}"', "", json.dumps(model))
    for leaked in ("/local", "posters", "dashboard-notify", "countdown/images", ".png", ".jpg", "tmdb", "plex-",
                   "1001", "2002", UUID_A, "17657", "image", "poster", "school_bus", "detection", "no_notifications"):
        assert leaked not in blob


def test_current_art_maps_exactly_the_projected_revisions_to_their_paths() -> None:
    policy = _policy()
    cache = _cache(policy, _raw())

    assert current_art(policy, STATES, cache) == {
        photo_revision(POSTER_A): POSTER_A,
        photo_revision(POSTER_B): POSTER_B,
        photo_revision(COUNTDOWN_A): COUNTDOWN_A,
        photo_revision(NOTICE_A): NOTICE_A,
        photo_revision(NOTICE_B): NOTICE_B,
    }
    # The gateway projects from the same cache: the two agree row for row.
    movies, countdowns, notices = _rows(policy.project("home", STATES, cache))
    sent = {row["art"] for row in (*movies, *countdowns, *notices) if "art" in row}
    assert sent == set(current_art(policy, STATES, cache))
    for path in current_art(policy, STATES, cache).values():
        assert art_reference(path) == path


def test_hidden_private_duplicate_expired_and_unsafe_rows_have_no_reachable_art() -> None:
    policy = _policy()
    paths = set(current_art(policy, STATES, _cache(policy, _raw())).values())
    held_back = (POSTER_HIDDEN, POSTER_PRIVATE, POSTER_DUPLICATE, POSTER_ELIGIBLE, COUNTDOWN_FILE_B,
                 COUNTDOWN_FILE_C, NOTICE_UNSAFE)
    for path in held_back:
        assert not any(kept.startswith(path) for kept in paths)
    assert not any("no_notifications" in kept for kept in paths)


@pytest.mark.parametrize(
    ("entity", "state", "gone"),
    [
        (MOVIES, "error", {POSTER_A, POSTER_B}),
        (MOVIES, "unavailable", {POSTER_A, POSTER_B}),
        (COUNTDOWN, "idle", {COUNTDOWN_A}),
        (COUNTDOWN, "unknown", {COUNTDOWN_A}),
        (NOTICES, "error", {NOTICE_A, NOTICE_B}),
        (NOTICES, "unavailable", {NOTICE_A, NOTICE_B}),
    ],
)
def test_a_source_the_policy_does_not_show_has_no_current_art(entity: str, state: str, gone: set[str]) -> None:
    policy = _policy()
    cache = _cache(policy, _raw())
    everything = set(current_art(policy, STATES, cache).values())
    assert set(current_art(policy, {**STATES, entity: state}, cache).values()) == everything - gone
    missing = {k: v for k, v in STATES.items() if k != entity}
    assert set(current_art(policy, missing, cache).values()) == everything - gone


def test_only_home_bindings_of_the_approved_publishers_yield_art() -> None:
    rooms = _policy(home=False)
    raw = _raw()
    assert rooms.entity_attributes[MOVIES] == frozenset()
    assert current_art(rooms, STATES, _cache(rooms, raw)) == {}
    # Even a cache that somehow held the paths yields nothing for a room binding.
    assert current_art(rooms, STATES, _cache(_policy(), raw)) == {}
    room = project_view(rooms, "rooms/shed", STATES, raw)
    assert all("movieRows" not in value and "notices" not in value for value in room.values())

    data = binding()
    data["views"]["home"].append(_item("movies", "sensor.other_media_status", "movies", label="Movies"))
    other = load_policy(data)
    attrs = {"sensor.other_media_status": _raw()[MOVIES]}
    assert current_art(other, {"sensor.other_media_status": "ok"}, _cache(other, attrs)) == {}
    assert current_art(other, {"sensor.other_media_status": "ok"}, attrs) == {}
    assert current_art(load_policy(binding()), {LIGHT: "on"}, {}) == {}


def test_current_art_never_trusts_a_cache_entry_that_is_not_an_approved_path() -> None:
    policy = _policy()
    cache = _cache(policy, _raw())
    notices = cache[NOTICES]["notifications"]
    assert isinstance(notices, list)
    notices[0] = {**notices[0], "image_url": "/local/private"}
    current = current_art(policy, STATES, cache)
    assert "/local/private" not in current.values() and NOTICE_A not in current.values()
    assert photo_revision(NOTICE_B) in current


def test_the_upstream_keeps_only_approved_paths() -> None:
    movies = listing(_categories())
    assert movies is not None
    assert movies.art == (POSTER_A, None, None, POSTER_B)
    assert all(set(row) == {"category", "title", "year", "runtime"} for row in movies.rows)
    assert movie_rows({"categories": _categories()}) == movies.rows

    kept = upstream_value("notifications", _notifications()["notifications"])
    assert isinstance(kept, list)
    assert [item.get("image_url") for item in kept] == [NOTICE_A, NOTICE_B, NOTICE_UNSAFE, None, None]
    assert [item["text"] for item in kept] == [
        "Bus soon", "Garage activity", "Visit /local/image.png", "No picture", "Odd picture",
    ]

    compact = upstream_value("countdowns", _countdowns()["countdowns"])
    assert isinstance(compact, list)
    assert compact[0]["image_url"] == COUNTDOWN_FILE_A and compact[0]["image_version"] == 1765700010
    assert all("image_url" not in entry and "image_version" not in entry for entry in compact[1:])
    blob = json.dumps(compact)
    assert "image_prompt" not in blob and "image_filename" not in blob and UUID_B + ".png" not in blob


def test_rows_read_the_same_art_from_raw_and_compacted_countdowns() -> None:
    raw = _countdowns()
    compact = {"countdowns": compact_countdowns(raw["countdowns"]), "active_countdown": raw["active_countdown"]}
    assert countdown_rows(raw) == countdown_rows(compact)
    assert countdown_rows(raw)[0]["art"] == photo_revision(COUNTDOWN_A)
    plain = {"countdowns": compact_countdowns(raw["countdowns"], art=False)}
    assert all("art" not in row for row in countdown_rows(plain))


def test_artwork_never_costs_an_oversized_countdown_list_its_rows() -> None:
    def entry(n: int) -> dict[str, object]:
        uuid = f"{n:08x}-2222-4333-8444-555555555555"
        return {
            "id": uuid, "title": f"Event {n} " + "x" * 20, "countdown_text": "1D 0H 0M",
            "image_url": f"/local/countdown/images/{uuid}.png", "image_version": 1765700000 + n,
        }

    entries = [entry(n) for n in range(440)]
    with_art = compact_countdowns(entries)
    without = compact_countdowns(entries, art=False)
    assert len(json.dumps(with_art, separators=(",", ":"))) > 65536 >= len(json.dumps(without, separators=(",", ":")))
    assert upstream_value("countdowns", entries) == without
    assert upstream_value("countdowns", entries[:8]) == with_art[:8]  # type: ignore[index]


def test_notice_rows_keep_art_with_the_row_that_owns_it() -> None:
    rows = notification_rows(_notifications())
    assert [row.get("art") for row in rows] == [photo_revision(NOTICE_A), photo_revision(NOTICE_B), None, None]
    assert all("art" not in row for row in rows[2:])


SPEAKER = "media_player.synthetic_speaker"
OTHER = "media_player.synthetic_bedroom"
TOKEN = "synthetic0token0" * 4


def _picture(player: str = SPEAKER, digest: str = "0123456789abcdef") -> str:
    return f"/api/media_player_proxy/{player}?token={TOKEN}&cache={digest}"


def _speaker_policy(view: str = "home") -> Policy:
    data = binding()
    data["views"][view] = [_item("speaker", SPEAKER, "music" if view == "home" else "media", ["media_title"])]
    return load_policy(data)


def _speaker_cache(policy: Policy, **attributes: object) -> dict[str, dict[str, object]]:
    kept = {k: upstream_value(k, v) for k, v in attributes.items() if k in policy.entity_attributes[SPEAKER]}
    return {SPEAKER: {k: v for k, v in kept.items() if v is not None}}


def test_the_cache_keeps_no_token_and_no_path_of_a_cover() -> None:
    assert player_cover(_picture()) == Cover(SPEAKER, "0123456789abcdef")
    for refused in (
        None, 7, "", _picture() + "&x=1", _picture() + "\n", " " + _picture(), _picture(digest="ZZZZZZZZ"), _picture(digest="0123"),
        "https://example.test" + _picture(), "https://example.test/cover.jpg", "//example.test/cover.jpg",
        _picture().replace("media_player.", "camera."), _picture().replace("media_player_proxy", "camera_proxy"),
        _picture("media_player.a/../../states"), _picture("media_player.a%2e"), _picture("media_player.A"),
        f"/api/media_player_proxy/{SPEAKER}?cache=0123456789abcdef", f"/api/media_player_proxy/{SPEAKER}?token={TOKEN}",
        _picture() + "0" * 400, POSTER_A,
    ):
        assert player_cover(refused) is None
    policy = _speaker_policy()
    cache = _speaker_cache(policy, entity_picture=_picture(), entity_picture_local=_picture())
    assert cache[SPEAKER] and "token" not in repr(cache) and TOKEN not in repr(cache) and "/api/" not in repr(cache)
    with pytest.raises(TypeError):
        json.dumps(cache)


def test_a_cover_is_read_only_from_the_player_the_card_is_bound_to() -> None:
    policy = _speaker_policy()
    own = f"/api/media_player_proxy/{SPEAKER}?cache=0123456789abcdef"
    states = {SPEAKER: "playing", OTHER: "playing"}
    cache = _speaker_cache(policy, entity_picture=_picture())
    assert current_art(policy, states, cache) == {photo_revision(own): own}
    # Another player's picture in this player's attribute is refused, not renamed and not followed,
    # also when only one of the two attributes names it.
    for wrong in (
        {"entity_picture": _picture(OTHER)}, {"entity_picture_local": _picture(OTHER)},
        {"entity_picture_local": _picture(OTHER), "entity_picture": _picture()},
        {"entity_picture_local": _picture(), "entity_picture": _picture(OTHER)},
        {"entity_picture": _picture(SPEAKER + "_2")}, {"entity_picture": _picture(SPEAKER[:-1])},
    ):
        cache = _speaker_cache(policy, **wrong)
        assert cache[SPEAKER], "the attribute was read"
        assert current_art(policy, states, cache) == {}
        assert "art" not in policy.project("home", states, cache)["speaker"]
    # A player no card on Home is bound to has no cover, whatever the cache holds.
    stray = {OTHER: {"entity_picture": Cover(OTHER, "0123456789abcdef")}}
    assert current_art(policy, states, stray) == {}
    # A path or a bare string that somehow reached the cache is not a cover.
    for raw in (_picture(), own, (SPEAKER, "0123456789abcdef"), {"player": SPEAKER, "digest": "0123456789abcdef"}):
        assert shown_cover(SPEAKER, {"entity_picture": raw}) is None
    assert shown_cover("camera.synthetic", {"entity_picture": Cover("camera.synthetic", "0123456789abcdef")}) is None


def test_the_picture_home_assistant_serves_itself_is_used_when_the_other_is_elsewhere() -> None:
    policy = _speaker_policy()
    states = {SPEAKER: "paused"}
    cache = _speaker_cache(
        policy, entity_picture="https://example.test/cover.jpg", entity_picture_local=_picture(digest="fedcba9876543210")
    )
    assert list(current_art(policy, states, cache).values()) == [f"/api/media_player_proxy/{SPEAKER}?cache=fedcba9876543210"]
    assert current_art(policy, states, _speaker_cache(policy, entity_picture="https://example.test/cover.jpg")) == {}


@pytest.mark.parametrize("view", ["home", "rooms/shed"])
def test_a_player_shows_its_cover_only_in_its_own_view_and_only_while_it_has_a_track(view: str) -> None:
    policy = _speaker_policy(view)
    raw = {SPEAKER: {"media_title": "Made Up Song", "entity_picture": _picture()}}
    for state in ("playing", "paused", "buffering", "idle", "off", "standby", "unknown", "unavailable"):
        item = project_view(policy, view, {SPEAKER: state}, raw)["speaker"]
        shown = state in ("playing", "paused", "buffering")
        assert (ART.fullmatch(item.get("art", "")) is not None) is shown, state
        cache = _speaker_cache(policy, **raw[SPEAKER])
        assert len(current_art(policy, {SPEAKER: state}, cache, view)) == shown
        assert current_art(policy, {SPEAKER: state}, cache, "rooms/study-foyer" if view == "home" else "home") == {}
        text = json.dumps(item)
        assert not re.search(r"token|entity_picture|proxy|media_player\.|0123456789abcdef", text)
        assert item["attributes"].keys() <= {"media_title"}
    # A new token alone is not a new cover, and a new hash is.
    again = {SPEAKER: {**raw[SPEAKER], "entity_picture": _picture().replace(TOKEN, "another0token")}}
    later = {SPEAKER: {**raw[SPEAKER], "entity_picture": _picture(digest="fedcba9876543210")}}
    first, same, new = (project_view(policy, view, {SPEAKER: "playing"}, each)["speaker"]["art"] for each in (raw, again, later))
    assert first == same != new
    # Whether its sound is off is said on Home only: a room has a key for that.
    assert ("is_volume_muted" in policy.entity_attributes[SPEAKER]) is (view == "home")
    # How far its track is is read in either, also for a speaker that is only there.
    assert policy.entity_attributes[SPEAKER] >= TRACK_KEYS


def test_nothing_else_in_a_room_gets_a_cover() -> None:
    data = binding()
    data["views"]["rooms/shed"] = [_item("lamp", "light.synthetic_lamp", "lights")]
    assert not {*COVER_KEYS} & load_policy(data).entity_attributes["light.synthetic_lamp"]


IDLE = "/local/dashboard-notify/no_notifications_1765700000.png?v=1765700001"


IDLE_FILE = IDLE.partition("?")[0]
NOT_IDLE: list[object] = [
    None, 7, b"/local/x.png", [IDLE], {"url": IDLE}, "", " " + IDLE, IDLE + " ", IDLE + "\n", IDLE + "\x00",
    # Another folder, a nested one, or no folder.
    IDLE.replace("dashboard-notify", "media-dashboard"), IDLE.replace("dashboard-notify", "dashboard-notify-old"),
    IDLE.replace("/no_", "/generated/no_"), IDLE.replace("/dashboard-notify", ""), IDLE.replace("/local", "/media"),
    IDLE.replace("/local", "/config/www"), IDLE.removeprefix("/"), IDLE.replace("/no_", "//no_"),
    # A remote address in any spelling.
    "https://example.test" + IDLE, "http://example.test" + IDLE, "//example.test" + IDLE, "/\\example.test" + IDLE,
    "file://" + IDLE, "data:image/png;base64,AAAA", IDLE + "#https://example.test", "user@example.test" + IDLE,
    # Traversal, plain and encoded, and any other encoded or non-ASCII character.
    IDLE.replace("/no_", "/../dashboard-notify/no_"), IDLE.replace("/no_", "/./no_"), "/local/../local" + IDLE.removeprefix("/local"),
    IDLE.replace("/no_", "/%2e%2e/no_"), IDLE.replace("/no_", "%2Fno_"), IDLE.replace("no_", "n%6f_"), IDLE.replace("?", "%3F"),
    IDLE.replace("1765700000", "１７６５７０００００"), IDLE.replace("no_", "nо_"),
    # Another extension, or a second one.
    *(IDLE.replace(".png", other) for other in (".jpg", ".svg", ".html", ".PNG", "", ".png.html", ".tar.png")),
    # Another name or number, or a number no clock gives.
    IDLE.replace("no_notifications_", "no_notifications"), IDLE.replace("no_notifications_", "x_no_notifications_"),
    IDLE.replace("1765700000", ""), IDLE.replace("1765700000", "x"), IDLE.replace("1765700000", "-1"), IDLE.replace("1765700000", "1.5"),
    IDLE.replace("1765700000", "01765700000"), IDLE.replace("1765700000", "1_2"), IDLE.replace("1765700000", "1" * 13),
    IDLE.replace("1765700000", "1" * 400),
    # Another query, or more than one.
    IDLE_FILE + "?", IDLE_FILE + "?v=", IDLE_FILE + "?v=x", IDLE_FILE + "?v=-1", IDLE_FILE + "?v=01", IDLE_FILE + "?v=" + "1" * 13,
    IDLE_FILE + "?t=1", IDLE_FILE + "?V=1", IDLE + "&v=2", IDLE + "?v=2", IDLE + "&token=x",
]


def test_the_idle_picture_is_its_own_kind_and_never_a_rows_picture() -> None:
    assert idle_art(IDLE) == IDLE and idle_art(IDLE_FILE) == IDLE_FILE
    assert art_reference(IDLE) is None and notice_art(IDLE) is None and art_revision(IDLE) is None
    for value in APPROVED:
        assert idle_art(value) is None


@pytest.mark.parametrize("value", NOT_IDLE)
def test_any_other_idle_path_is_dropped_before_the_cache_and_never_named(value: object) -> None:
    assert idle_art(value) is None
    assert upstream_value("placeholder_url", value) is None
    assert notification_idle_art({"placeholder_url": value}) is None
    # Even a value that reached the cache some other way is neither named nor served.
    policy = _policy()
    raw = _raw()
    raw[NOTICES] = {"notifications": [], "active_index": 0, "placeholder_url": value}
    states = {**STATES, NOTICES: "0 notifications"}
    cache = {**_cache(policy, raw), NOTICES: raw[NOTICES]}
    assert "idleArt" not in policy.project("home", states, cache)["notices"]
    assert set(current_art(policy, states, cache).values()) == {POSTER_A, POSTER_B, COUNTDOWN_A}
    # Two of these names are legal pictures of a notice, and only as that.
    assert _approved(value) is None or notice_art(value) == value


def test_an_idle_path_is_retained_only_under_its_own_key() -> None:
    assert upstream_value("placeholder_url", IDLE) == IDLE
    assert upstream_value("image_url", IDLE) is None
    kept = upstream_value("notifications", [{"text": "Sample", "image_url": IDLE}])
    assert kept == [{"text": "Sample"}]


def test_the_idle_picture_is_reachable_only_while_home_names_it() -> None:
    policy = _policy()
    raw = _raw()
    assert IDLE not in current_art(policy, STATES, _cache(policy, raw)).values()
    raw[NOTICES] = {**raw[NOTICES], "notifications": []}
    states = {**STATES, NOTICES: "0 notifications"}
    cache = _cache(policy, raw)
    assert current_art(policy, states, cache)[photo_revision(IDLE)] == IDLE
    assert policy.project("home", states, cache)["notices"]["idleArt"] == photo_revision(IDLE)
    assert IDLE not in current_art(policy, {**states, NOTICES: "unavailable"}, cache).values()


def test_the_image_route_approves_every_path_home_can_name() -> None:
    # One path it refuses would empty the whole map, and with it every picture on Home.
    policy = _policy()
    raw = _raw()
    raw[NOTICES] = {**raw[NOTICES], "notifications": []}
    published = current_art(policy, {**STATES, NOTICES: "0 notifications"}, _cache(policy, raw))
    assert {POSTER_A, COUNTDOWN_A, IDLE} <= set(published.values())
    assert [path for path in published.values() if _approved(path) != path] == []
