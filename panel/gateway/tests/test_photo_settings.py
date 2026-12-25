"""Photos service state machine with invented metadata and no network or device."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from typing import Any, cast

import pytest

from panel_gateway.gateway import Gateway
from panel_gateway.photo_form import PHOTO_FORM
from panel_gateway.photo_reference import PHOTO_PICKER, photo_revision
from panel_gateway.photo_settings import FETCHER, PUBLISHERS, VIEWER, PhotoSettings
from panel_gateway.upstream import UpstreamError
from tests.fakes import FakeClock, settle
from tests.harness import async_test


class SyntheticUpstream:
    def __init__(self) -> None:
        self.available = True
        self.generation = 1
        self.subscribed = PUBLISHERS
        self.states = {FETCHER: "idle", VIEWER: "playing"}
        self.attributes: dict[str, dict[str, Any]] = {
            FETCHER: {"config": {"filters": [{"name": "Invented"}], "num_photos": 25}},
            VIEWER: {
                "paused": "false", "interval_seconds": 30,
                "pause_auto_resume_s": 600,
                "image_url": "/local/photo-frame/live/1/photo_0001.jpg",
            },
        }
        self.calls: list[tuple[str, dict[str, Any], int]] = []
        self.respond: Callable[[str, dict[str, Any]], None] | None = None
        self.fail = False
        self.hold: asyncio.Event | None = None

    def scope_ready(self, entities: frozenset[str]) -> bool:
        return self.available and entities <= self.subscribed

    async def photo_relay(self, command: str, payload: dict[str, Any], generation: int) -> None:
        self.calls.append((command, copy.deepcopy(payload), generation))
        if self.fail:
            raise UpstreamError("invented private error must not escape")
        if self.respond is not None:
            self.respond(command, payload)
        if self.hold is not None:
            await self.hold.wait()


class SyntheticGateway:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.upstream = SyntheticUpstream()
        self.home = True

    def view_active(self, view: str) -> bool:
        return self.home and view == "home"


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> tuple[PhotoSettings, SyntheticGateway]:
    # Parser validation is owned by test_photo_config; isolate transport semantics here.
    def parse(attrs: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(attrs.get("config"), dict):
            raise ValueError("invented private parse detail")  # noqa: TRY004 - parser's documented error contract
        return {
            "config": copy.deepcopy(attrs["config"]), "people": ["Invented person"],
            "albums": ["Invented album"], "active": 0, "empty": [],
        }

    def validate(proposed: object, current: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(proposed, dict) or set(proposed) != {"filters", "num_photos"}:
            raise ValueError("invented private validation detail")
        assert "config" in current and "people" in current
        return copy.deepcopy(proposed)

    monkeypatch.setattr("panel_gateway.photo_settings.photo_config", parse)
    monkeypatch.setattr("panel_gateway.photo_settings.validate_config", validate)
    gateway = SyntheticGateway()
    return PhotoSettings(cast(Gateway, gateway)), gateway


def test_read_is_sanitized_and_revision_tracks_only_configuration(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    first = photos.read()
    assert first["viewer"] == {"paused": False, "interval": 30, "resume": 600}
    assert first["form"] == PHOTO_FORM
    assert first["status"] == "idle" and len(first["revision"]) == 64
    assert "image_url" not in repr(first) and "/local/" not in repr(first)
    gateway.upstream.attributes[VIEWER]["interval_seconds"] = 45
    assert photos.read()["revision"] == first["revision"]
    gateway.upstream.attributes[FETCHER]["config"]["num_photos"] = 50
    assert photos.read()["revision"] != first["revision"]


def parsed() -> tuple[PhotoSettings, SyntheticGateway, dict[str, Any]]:
    """With the real validator, and the settings that are saved."""
    gateway = SyntheticGateway()
    saved: dict[str, Any] = {
        "filters": [{"name": "Trips", "selection": "album", "album_name": "Lakes"}], "num_photos": 20,
        "update_interval_minutes": 90, "download_quality": "preview", "location_aliases": {}, "favorite_people": [],
        "people_cutoff": 2, "show_favorite_people_only": False,
    }
    published = gateway.upstream.attributes[FETCHER]
    published.clear()
    published |= {
        **saved, "people_available": ["Ada"], "albums_available": [{"name": "Lakes"}, {"name": "Hills"}],
        "active_filter_index": 0, "empty_filters": [],
    }
    return PhotoSettings(cast(Gateway, gateway)), gateway, saved


# A form that has been through all three sources still holds what was typed for each.
TRIED = {"search_query": "a <b>lake", "search_pool_size": "many", "album_name": "Gone", "randomize": False}


@pytest.mark.parametrize(("own", "kept"), [
    ({"selection": "all_photos"}, {}),
    ({"selection": "search", "search_query": "a lake", "search_pool_size": 40},
     {"search_query": "a lake", "search_pool_size": 40, "randomize": False}),
    ({"selection": "album", "album_name": "Hills"}, {"album_name": "Hills", "randomize": False}),
])
@async_test
async def test_a_filter_is_saved_without_what_was_typed_for_another_source(own: dict[str, Any], kept: dict[str, Any]) -> None:
    photos, gateway, saved = parsed()

    def publish(_: str, payload: dict[str, Any]) -> None:
        config = {key: value for key, value in payload.items() if key != "request_id"}
        gateway.upstream.attributes[FETCHER] |= {
            **config, "config_save_status": "saved", "config_save_request_id": payload["request_id"],
        }

    gateway.upstream.respond = publish
    body = {"revision": photos.read()["revision"], "config": {**saved, "filters": [{"name": "Trips", **TRIED, **own}]}}
    sent = copy.deepcopy(body)
    await photos.command({"op": "save", **body}, lambda: True)
    assert body == sent
    [(_, payload, _)] = gateway.upstream.calls
    assert payload["filters"] == [{"name": "Trips", "selection": own["selection"], **kept}]
    # The form still holds all of it, and is told that this is what was saved.
    assert (await photos.command({"op": "check", **body}, lambda: True))["draft"] == "made"


@pytest.mark.parametrize("wrong", [
    # What belongs to the source is looked at as before.
    {"selection": "search", "search_query": "a <b>lake"}, {"selection": "search"},
    {"selection": "search", "search_query": "a lake", "search_pool_size": 0},
    {"selection": "search", "search_query": "a lake", "randomize": "no"},
    {"selection": "album", "album_name": "Gone"}, {"selection": "album"}, {"selection": "album", "album_name": "Hills", "randomize": 0},
    # So is what the gateway does not know, and what no source has for its own.
    {"selection": "all_photos", "album_id": "hidden"}, {"selection": "all_photos", "rating": 9},
    {"selection": "folder"}, {"selection": ["search"]}, {"selection": None}, {},
])
@async_test
async def test_only_known_fields_of_another_source_are_left_out(wrong: dict[str, Any]) -> None:
    photos, gateway, saved = parsed()
    gateway.upstream.fail = True  # so that one that is let through fails at once, and not as invalid
    revision = photos.read()["revision"]
    for filters in ([{"name": "Trips", **wrong}], [{"name": "Trips", "selection": "all_photos"}, {"name": "Lakes", **wrong}]):
        with pytest.raises(ValueError, match="^invalid$"):
            await photos.command({"op": "save", "revision": revision, "config": {**saved, "filters": filters}}, lambda: True)
    config: Any
    for config in (None, [], {}, {**saved, "filters": None}, {**saved, "filters": [None]}, {**saved, "filters": {"0": {}}}):
        with pytest.raises(ValueError, match="^invalid$"):
            await photos.command({"op": "save", "revision": revision, "config": config}, lambda: True)
    assert not gateway.upstream.calls


@async_test
async def test_a_draft_from_the_last_session_learns_what_became_of_it_and_nothing_is_written() -> None:
    photos, gateway, saved = parsed()
    published = gateway.upstream.attributes[FETCHER]
    before = photos.read()
    # As a display sends it: with what the gateway leaves out of its own words, and in another order.
    typed = {**saved, "filters": [{"paused": False, "album_name": "Hills", "selection": "album", "name": "Trips", "people": []}]}
    body = {"op": "check", "revision": before["revision"], "config": typed}

    async def check(**part: Any) -> str | None:
        answer = await photos.command({**body, **part}, lambda: True)
        assert {key: value for key, value in answer.items() if key != "draft"} == photos.read()
        return answer.get("draft")

    assert await check() is None  # nobody has saved anything
    assert await check(config={"half": "typed"}) is None
    published["filters"] = [{"name": "Trips", "selection": "album", "album_name": "Hills"}]
    assert await check() == "made"
    for other in ({**typed, "num_photos": 21}, saved, {"half": "typed"}, None):
        assert await check(config=other) == "taken"
    for wrong in ({"index": 0}, {"config": None, "op": "check", "more": 1}):
        with pytest.raises(ValueError, match="^invalid$"):
            await photos.command({**body, **wrong}, lambda: True)
    assert not gateway.upstream.calls


@pytest.mark.parametrize(("reported", "expected"), [
    ({"last_fetch": "2031-01-06T12:00:00-05:00", "last_fetch_filter": " Beach Days ", "last_fetch_count": 20},
     {"at": "2031-01-06T17:00:00Z", "text": "“Beach Days” · 20 photos"}),
    ({"last_fetch": "2031-01-06T12:00:00-05:00", "last_fetch_filter": "", "last_fetch_count": 1},
     {"at": "2031-01-06T17:00:00Z", "text": "1 photo"}),
    ({"last_fetch": "", "last_fetch_filter": "https://elsewhere.test", "last_fetch_count": True}, {"at": None, "text": ""}),
    ({}, {"at": None, "text": ""}),
])
def test_read_says_what_the_last_fetch_used(
    service: tuple[PhotoSettings, SyntheticGateway], reported: dict[str, Any], expected: dict[str, Any],
) -> None:
    photos, gateway = service
    gateway.upstream.attributes[FETCHER].update(reported)
    assert photos.read()["fetched"] == expected


@pytest.mark.parametrize("condition", ["offline", "scope", "home", "fetcher", "viewer", "attributes"])
def test_stale_or_incomplete_read_fails_closed(
    service: tuple[PhotoSettings, SyntheticGateway], condition: str,
) -> None:
    photos, gateway = service
    upstream = gateway.upstream
    if condition == "offline":
        upstream.available = False
    elif condition == "scope":
        upstream.subscribed = frozenset({FETCHER})
    elif condition == "home":
        gateway.home = False
    elif condition == "fetcher":
        upstream.states[FETCHER] = "unavailable"
    elif condition == "viewer":
        upstream.states[VIEWER] = "unknown"
    else:
        upstream.attributes[VIEWER]["paused"] = 1
    with pytest.raises(ValueError, match="^unavailable$"):
        photos.read()


@pytest.mark.parametrize("body", [
    None, [], {"op": "anything"}, {"op": "refresh", "entity": "script.arbitrary"},
    {"op": "pause", "paused": 1}, {"op": "show"}, {"op": "next", "photo": "0" * 24}, {"op": "interval", "seconds": True},
    {"op": "interval", "seconds": 0}, {"op": "interval", "seconds": 121},
    {"op": "resume", "seconds": -1}, {"op": "resume", "seconds": 86401},
    {"op": "fetch", "revision": "invalid", "index": 0},
])
@async_test
async def test_invalid_requests_never_dispatch(
    service: tuple[PhotoSettings, SyntheticGateway], body: object,
) -> None:
    photos, gateway = service
    with pytest.raises(ValueError, match="^invalid$"):
        await photos.command(body, lambda: True)
    assert not gateway.upstream.calls


@async_test
async def test_conflict_and_invalid_fetch_index_never_dispatch(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    with pytest.raises(ValueError, match="^conflict$"):
        await photos.command({"op": "save", "revision": "0" * 64, "config": {}}, lambda: True)
    for index in [-1, 1, True, "0"]:
        with pytest.raises(ValueError, match="^invalid$"):
            await photos.command(
                {"op": "fetch", "revision": photos.read()["revision"], "index": index}, lambda: True,
            )
    assert not gateway.upstream.calls


@async_test
async def test_scope_guard_before_and_after_dispatch(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    with pytest.raises(ValueError, match="^rejected$"):
        await photos.command({"op": "refresh"}, lambda: False)
    assert not gateway.upstream.calls
    allowed = True

    def revoke(command: str, payload: dict[str, Any]) -> None:
        nonlocal allowed
        allowed = False

    gateway.upstream.respond = revoke
    with pytest.raises(ValueError, match="^rejected$"):
        await photos.command({"op": "refresh"}, lambda: allowed)
    assert len(gateway.upstream.calls) == 1


@async_test
async def test_save_requires_own_persistence_ack_and_matching_config(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    before = photos.read()
    proposed = {"filters": [{"name": "Invented"}], "num_photos": 50}
    task = asyncio.create_task(photos.command(
        {"op": "save", "revision": before["revision"], "config": proposed}, lambda: True,
    ))
    await settle()
    command, payload, generation = gateway.upstream.calls[0]
    assert command == "update_config" and generation == 1
    assert payload["num_photos"] == 50 and len(payload["request_id"]) == 32
    attrs = gateway.upstream.attributes[FETCHER]
    attrs.update(config_save_request_id="someone-else", config_save_status="saved", config=proposed)
    await gateway.clock.advance(0.2)
    assert not task.done()
    attrs["config_save_request_id"] = payload["request_id"]
    await gateway.clock.advance(0.2)
    result = await task
    assert result["config"] == proposed and result["revision"] != before["revision"]


@pytest.mark.parametrize(("status", "error"), [
    ("error", "rejected"), ("saved", "conflict"),
])
@async_test
async def test_save_rejection_or_wrong_persisted_configuration_is_not_success(
    service: tuple[PhotoSettings, SyntheticGateway], status: str, error: str,
) -> None:
    photos, gateway = service
    proposed = {"filters": [{"name": "Invented"}], "num_photos": 50}

    def respond(command: str, payload: dict[str, Any]) -> None:
        attrs = gateway.upstream.attributes[FETCHER]
        attrs.update(config_save_request_id=payload["request_id"], config_save_status=status)

    gateway.upstream.respond = respond
    with pytest.raises(ValueError, match=f"^{error}$"):
        await photos.command(
            {"op": "save", "revision": photos.read()["revision"], "config": proposed}, lambda: True,
        )


@async_test
async def test_receipt_alone_times_out_and_serializes_pending_operations(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    task = asyncio.create_task(photos.command(
        {"op": "save", "revision": photos.read()["revision"], "config": photos.read()["config"]},
        lambda: True,
    ))
    await settle()
    with pytest.raises(ValueError, match="^busy$"):
        await photos.command({"op": "refresh"}, lambda: True)
    await gateway.clock.advance(31)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        await task
    assert len(gateway.upstream.calls) == 1


@pytest.mark.parametrize(("body", "command", "payload"), [
    ({"op": "pause", "paused": True}, "toggle_pause", {}),
    ({"op": "interval", "seconds": 45}, "set_interval", {"seconds": 45}),
    ({"op": "resume", "seconds": 0}, "set_pause_auto_resume", {"seconds": 0}),
])
@async_test
async def test_viewer_controls_require_observed_change(
    service: tuple[PhotoSettings, SyntheticGateway], body: dict[str, Any],
    command: str, payload: dict[str, Any],
) -> None:
    photos, gateway = service
    task = asyncio.create_task(photos.command(body, lambda: True))
    await settle()
    assert gateway.upstream.calls == [(command, payload, 1)]
    assert not task.done()
    attrs = gateway.upstream.attributes[VIEWER]
    if command == "toggle_pause":
        attrs["paused"] = "true"
        gateway.upstream.states[VIEWER] = "paused"
    elif command == "set_interval":
        attrs["interval_seconds"] = 45
    else:
        attrs["pause_auto_resume_s"] = 0
    await gateway.clock.advance(0.2)
    result = await task
    assert result == {} if command == "toggle_pause" else result["status"] == "idle"


def _album(gateway: SyntheticGateway, place: int = 1, gen: int = 1, count: int = 20) -> list[str]:
    names = tuple(f"photo_{n:04}.jpg" for n in range(count))
    paths = [f"/local/photo-frame/live/{gen}/{name}" for name in names]
    gateway.upstream.attributes[VIEWER]["image_url"] = paths[place]
    gateway.upstream.attributes[PHOTO_PICKER] = {"options": names}
    return paths


def _obey(gateway: SyntheticGateway) -> None:
    """A frame that does what the relay asks, at once."""
    upstream = gateway.upstream

    def respond(command: str, payload: dict[str, Any]) -> None:
        folder, name = upstream.attributes[VIEWER]["image_url"].rsplit("/", 1)
        if command == "toggle_pause":
            upstream.states[VIEWER] = "playing" if upstream.states[VIEWER] == "paused" else "paused"
        elif command == "select":
            upstream.attributes[VIEWER]["image_url"] = f"{folder}/{payload['image']}"
        else:
            number = int(name[6:10]) + (1 if command == "next" else -1)
            upstream.attributes[VIEWER]["image_url"] = f"{folder}/photo_{number:04}.jpg"

    upstream.respond = respond


@pytest.mark.parametrize("op", ["next", "previous"])
@async_test
async def test_manual_navigation_pauses_first_and_only_once(
    service: tuple[PhotoSettings, SyntheticGateway], op: str,
) -> None:
    photos, gateway = service
    _album(gateway, 5)
    _obey(gateway)
    assert await photos.command({"op": op}, lambda: True) == {}
    assert [call[0] for call in gateway.upstream.calls] == ["toggle_pause", op]
    await gateway.clock.advance(0.3)
    assert await photos.command({"op": op}, lambda: True) == {}
    assert [call[0] for call in gateway.upstream.calls] == ["toggle_pause", op, op]


@async_test
async def test_show_pauses_and_selects_one_near_photo_and_repeats_nothing(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    paths = _album(gateway, 1)
    _obey(gateway)
    body = {"op": "show", "photo": photo_revision(paths[3])}
    assert await photos.command(body, lambda: True) == {}
    expected = [("toggle_pause", {}, 1), ("select", {"image": "photo_0003.jpg"}, 1)]
    assert gateway.upstream.calls == expected
    assert await photos.command(body, lambda: True) == {}  # already there: nothing to send
    assert gateway.upstream.calls == expected


@pytest.mark.parametrize(("place", "to", "command", "lands"), [
    (4, 5, "next", 6), (6, 5, "previous", 4), (4, 6, "select", 6), (4, 4, None, 4),
])
@async_test
async def test_without_the_picker_a_step_is_the_frames_own_and_skips_a_missing_photo(
    service: tuple[PhotoSettings, SyntheticGateway], place: int, to: int, command: str | None, lands: int,
) -> None:
    photos, gateway = service
    upstream = gateway.upstream
    paths = _album(gateway, place)
    del upstream.attributes[PHOTO_PICKER]
    upstream.attributes[FETCHER]["last_fetch_count"] = 20
    upstream.states[VIEWER] = "paused"
    _obey(gateway)
    frame = upstream.respond
    assert frame is not None

    def respond(command: str, payload: dict[str, Any]) -> None:
        frame(command, payload)
        if upstream.attributes[VIEWER]["image_url"] == paths[5]:
            frame(command, payload)  # photo 5 failed to download, so the frame has no such option

    upstream.respond = respond
    assert await photos.command({"op": "show", "photo": photo_revision(paths[to])}, lambda: True) == {}
    assert [call[0] for call in upstream.calls] == ([command] if command else [])
    assert upstream.attributes[VIEWER]["image_url"] == paths[lands]


@async_test
async def test_show_refuses_photos_the_display_cannot_have(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    paths = _album(gateway, 1)
    for photo, error in (
        (photo_revision(paths[8]), "conflict"), ("0" * 24, "conflict"), ("photo_0002.jpg", "conflict"),
        (paths[2], "conflict"), (3, "invalid"), (None, "invalid"),
    ):
        with pytest.raises(ValueError, match=f"^{error}$"):
            await photos.command({"op": "show", "photo": photo}, lambda: True)
    with pytest.raises(ValueError, match="^rejected$"):
        await photos.command({"op": "show", "photo": photo_revision(paths[2])}, lambda: False)
    assert not gateway.upstream.calls


@async_test
async def test_a_jump_goes_to_a_place_of_the_album_the_display_sees(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    seen = photo_revision(_album(gateway, 1)[1])
    _obey(gateway)
    for place in (0, 21, True, "9", None, 9.0):
        with pytest.raises(ValueError, match="^invalid$"):
            await photos.command({"op": "jump", "photo": seen, "place": place}, lambda: True)
    assert not gateway.upstream.calls
    assert await photos.command({"op": "jump", "photo": seen, "place": 20}, lambda: True) == {}
    assert gateway.upstream.calls == [("toggle_pause", {}, 1), ("select", {"image": "photo_0019.jpg"}, 1)]
    await gateway.clock.advance(1)
    # The photo it saw is far away now, or of an album that has gone. Then the place says nothing.
    for gen in (1, 2):
        _album(gateway, 19 if gen == 1 else 1, gen=gen, count=20)
        with pytest.raises(ValueError, match="^conflict$"):
            await photos.command({"op": "jump", "photo": photo_revision("/local/photo-frame/live/1/photo_0010.jpg"), "place": 3}, lambda: True)
    assert len(gateway.upstream.calls) == 2


@async_test
async def test_show_waits_for_its_own_photo_or_a_new_album(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    paths = _album(gateway, 1)
    gateway.upstream.states[VIEWER] = "paused"
    body = {"op": "show", "photo": photo_revision(paths[2])}
    task = asyncio.create_task(photos.command(body, lambda: True))
    await settle()
    _album(gateway, 0)  # another display chose something else
    await gateway.clock.advance(0.2)
    assert not task.done()
    _album(gateway, 0, gen=2)  # the change brought a waiting album
    await gateway.clock.advance(0.2)
    assert await task == {}
    await gateway.clock.advance(1)
    task = asyncio.create_task(photos.command({"op": "show", "photo": photo_revision(_album(gateway)[2])}, lambda: True))
    await gateway.clock.advance(6)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        await task


@async_test
async def test_playback_works_while_the_fetcher_is_down_or_unreadable(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    _album(gateway)
    _obey(gateway)
    gateway.upstream.states[FETCHER] = "unavailable"
    gateway.upstream.attributes[FETCHER].clear()
    assert await photos.command({"op": "pause", "paused": True}, lambda: True) == {}
    gateway.upstream.states[VIEWER] = "unavailable"
    with pytest.raises(ValueError, match="^unavailable$"):
        await photos.command({"op": "pause", "paused": False}, lambda: True)


@async_test
async def test_navigation_with_no_new_image_is_unconfirmed(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    task = asyncio.create_task(photos.command({"op": "previous"}, lambda: True))
    await gateway.clock.advance(6)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        await task


@async_test
async def test_reconnect_during_confirmation_fails_and_unlocks(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    task = asyncio.create_task(photos.command({"op": "pause", "paused": True}, lambda: True))
    await settle()
    gateway.upstream.generation += 1
    await gateway.clock.advance(0.2)
    with pytest.raises(ValueError, match="^unavailable$"):
        await task
    await gateway.clock.advance(0.5)
    assert (await photos.command({"op": "refresh"}, lambda: True))["status"] == "idle"


@async_test
async def test_only_fixed_fetch_mapping_and_minimum_dispatch_gap(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    await photos.command({"op": "fetch", "revision": photos.read()["revision"], "index": 0}, lambda: True)
    assert gateway.upstream.calls == [("sync_filter", {"filter_index": 0, "filter_name": "Invented"}, 1)]
    with pytest.raises(ValueError, match="^busy$"):
        await photos.command({"op": "refresh"}, lambda: True)
    await gateway.clock.advance(0.5)
    await photos.command({"op": "refresh"}, lambda: True)
    assert gateway.upstream.calls[-1] == ("refresh_now", {}, 1)


@async_test
async def test_relay_failure_is_redacted_and_noop_does_not_toggle(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    assert await photos.command({"op": "pause", "paused": False}, lambda: True) == {}
    assert not gateway.upstream.calls
    gateway.upstream.fail = True
    with pytest.raises(ValueError, match="^unavailable$"):
        await photos.command({"op": "refresh"}, lambda: True)


@async_test
async def test_invalid_config_details_do_not_escape_or_dispatch(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    with pytest.raises(ValueError, match="^invalid$"):
        await photos.command(
            {"op": "save", "revision": photos.read()["revision"], "config": {}}, lambda: True,
        )
    assert not gateway.upstream.calls
    gateway.upstream.attributes[FETCHER].clear()
    with pytest.raises(ValueError, match="^unavailable$"):
        photos.read()


@async_test
async def test_cancellation_releases_command_lock_without_replay(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    gateway.upstream.hold = asyncio.Event()
    task = asyncio.create_task(photos.command({"op": "refresh"}, lambda: True))
    await settle()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gateway.upstream.hold = None
    await gateway.clock.advance(0.5)
    await photos.command({"op": "refresh"}, lambda: True)
    assert len(gateway.upstream.calls) == 2


@async_test
async def test_revoked_epoch_while_waiting_cannot_report_success(
    service: tuple[PhotoSettings, SyntheticGateway],
) -> None:
    photos, gateway = service
    allowed = True
    task = asyncio.create_task(photos.command({"op": "pause", "paused": True}, lambda: allowed))
    await settle()
    allowed = False
    gateway.upstream.states[VIEWER] = "paused"
    gateway.upstream.attributes[VIEWER]["paused"] = "true"
    await gateway.clock.advance(0.2)
    with pytest.raises(ValueError, match="^rejected$"):
        await task
