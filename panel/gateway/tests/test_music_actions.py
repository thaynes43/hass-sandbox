"""Exercise the isolated Music adapter with synthetic readings and a recording caller."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from panel_gateway.music_actions import FIELDS, SERVICES, TARGETS, handle
from panel_gateway.room_power import item_key

FIRST = "media_player.kitchen"
SECOND = "media_player.study"
NEAR = "media_player.kitchen_2"
TV = "media_player.primary_bedroom_lg_tv"
ALL = 1 | 4 | 8 | 16 | 32 | 128 | 256 | 16384


class Context:
    def __init__(self, *entities: str) -> None:
        self.entities = frozenset(entities or (FIRST,))
        self.states = {key: "playing" for key in self.entities}
        self.attributes: dict[str, dict[str, Any]] = {
            key: {"supported_features": ALL, "is_volume_muted": False, "volume_level": 0.25,
                  "media_title": "A song", "media_artist": "An artist"}
            for key in self.entities
        }
        self.live = True
        self.failure = ""
        self.calls: list[tuple[str, str, str | None, dict[str, Any]]] = []

    def valid(self) -> bool:
        return self.live

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        assert not response and self.live
        self.calls.append((domain, service, target, data))
        if self.failure == "disconnect":
            self.live = False
        if self.failure == "error":
            raise ValueError("not for the display")
        return {"context": {"id": "internal"}, "response": {"secret": "internal"}}

    def send(self, **body: Any) -> dict[str, Any]:
        return asyncio.run(handle(self, body))

    def request(self, op: str, index: int = 0, **fields: Any) -> dict[str, Any]:
        row = self.send(op="read")["players"][index]
        return {"op": op, "player": row["id"], "revision": row["revision"], **fields}


def test_mapped_only_opaque_projection_and_declarations() -> None:
    ctx = Context(FIRST, SECOND, NEAR, TV)
    ctx.attributes[FIRST].update(media_title=FIRST, media_artist="https://example.invalid", friendly_name="internal")
    result = ctx.send(op="read")
    first, second = result["players"]
    assert first["id"] == item_key("rooms/kitchen-dining", FIRST)
    assert first["home"] == item_key("home", FIRST)
    assert first["title"] is first["artist"] is None
    assert first["percent"] == 25 and first["muted"] is False
    assert second["title"] == "A song" and second["artist"] == "An artist"
    assert first["revision"] != second["revision"]
    assert all(word not in json.dumps(result) for word in ("media_player.", "internal", "https:", "supported_features"))
    assert not ctx.calls
    assert len(TARGETS) == 10 and TARGETS.isdisjoint({NEAR, TV})
    assert FIELDS == {
        entity: {"is_volume_muted", "supported_features", "source", "source_list", "shuffle", "repeat"} for entity in TARGETS
    }
    assert SERVICES == {("media_player", service) for service in (
        "media_previous_track", "media_next_track", "media_pause", "media_play", "volume_set",
        "volume_mute", "turn_on", "turn_off", "select_source", "shuffle_set", "repeat_set",
    )}
    assert Context(TV, NEAR).send(op="read") == {"players": []}


@pytest.mark.parametrize(("op", "bit", "state", "service", "data"), [
    ("previous", 16, "playing", "media_previous_track", {}),
    ("next", 32, "paused", "media_next_track", {}),
    ("pause", 1, "playing", "media_pause", {}),
    ("play", 16384, "idle", "media_play", {}),
    ("mute", 8, "paused", "volume_mute", {"is_volume_muted": True}),
    ("unmute", 8, "on", "volume_mute", {"is_volume_muted": False}),
    ("on", 128, "off", "turn_on", {}),
    ("on", 128, "standby", "turn_on", {}),
    ("off", 256, "idle", "turn_off", {}),
])
def test_only_declared_direction_and_service(
    op: str, bit: int, state: str, service: str, data: dict[str, Any]
) -> None:
    ctx = Context(FIRST, SECOND)
    ctx.attributes[SECOND].update(supported_features=bit, is_volume_muted=op == "unmute")
    ctx.states[SECOND] = state
    assert ctx.send(op="read")["players"][1]["actions"] == [op]
    request = ctx.request(op, 1)
    if op == "off":
        request["confirm"] = True
    assert ctx.send(**request) == {"sent": True}
    assert ctx.calls == [("media_player", service, SECOND, data)]


# As ``upstream_value`` keeps a list.
CHOICES = {"supported_features": ALL | 2048 | 32768 | 262144, "source_list": "TV\nLine-in", "source": "TV", "shuffle": False, "repeat": "off"}


def choosing(**changed: Any) -> Context:
    ctx = Context()
    ctx.attributes[FIRST].update(CHOICES | changed)
    return ctx


def key(ctx: Context, value: str) -> dict[str, Any]:
    """The arguments that the reading gives this key."""
    rows = ctx.send(op="read")["players"][0]["keys"]
    return dict(next(found[2]["with"] for line in rows for found in line["all"] if found[0] == value))


def test_a_speaker_offers_the_choices_of_its_room() -> None:
    order, source = choosing().send(op="read")["players"][0]["keys"]
    assert [found[1] for found in order["all"]] == ["Shuffle", "Repeat"]
    assert (source["op"], source["now"], [found[1] for found in source["all"]]) == ("key_source", "TV", ["TV", "Line-in"])
    for silent in (Context(), choosing(supported_features=ALL)):
        assert "keys" not in silent.send(op="read")["players"][0]


@pytest.mark.parametrize("state", ["off", "standby", "unavailable", "unknown", "buffering"])
def test_a_speaker_that_does_not_run_offers_no_choice(state: str) -> None:
    ctx = choosing()
    args = key(ctx, "Line-in")
    ctx.states[FIRST] = state
    assert "keys" not in ctx.send(op="read")["players"][0]
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("key_source", args=args))
    assert not ctx.calls


@pytest.mark.parametrize(("op", "value", "service", "data"), [
    ("key_source", "Line-in", "select_source", {"source": "Line-in"}),
    ("key_shuffle", "key_shuffle", "shuffle_set", {"shuffle": True}),
    ("key_repeat", "key_repeat", "repeat_set", {"repeat": "all"}),
])
def test_a_choice_goes_out_once_with_the_speakers_own_name(op: str, value: str, service: str, data: dict[str, Any]) -> None:
    ctx = choosing()
    assert ctx.send(**ctx.request(op, args=key(ctx, value))) == {"sent": True}
    assert ctx.calls == [("media_player", service, FIRST, data)]


@pytest.mark.parametrize(("op", "args"), [
    ("key_source", {"at": 0, "mark": 0}), ("key_source", {"at": 9, "mark": 0}), ("key_source", {"at": 1}), ("key_source", {}),
    ("key_source", {"at": True, "mark": 0}), ("key_source", None), ("key_source", "Line-in"), ("key_source", {"source": "Line-in"}),
    ("key_shuffle", {"on": False}), ("key_shuffle", {"on": 1}), ("key_shuffle", {"on": True, "at": 1}),
    ("key_repeat", {"at": 2}), ("key_repeat", {"at": True}), ("key_repeat", {"at": 1.0}), ("key_effect", {"at": 0, "mark": 0}), ("key_", {}),
])
def test_only_exactly_an_offered_choice_is_sent(op: str, args: Any) -> None:
    ctx = choosing()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request(op, args=args))
    assert not ctx.calls


def test_where_it_is_already_and_without_arguments_nothing_is_sent() -> None:
    ctx = choosing()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("key_source", args=key(ctx, "TV")))
    for body in (ctx.request("key_source"), ctx.request("next", args={}), ctx.request("key_shuffle", args={"on": True}, percent=5)):
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**body)
    assert not ctx.calls


def test_a_changed_list_is_a_changed_speaker() -> None:
    ctx = choosing()
    body = ctx.request("key_source", args=key(ctx, "Line-in"))
    ctx.attributes[FIRST]["source_list"] = "Fixture Radio\nTV\nLine-in"
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**body)
    # The display asks again with the new reading. The old place now has another name, and the mark says so.
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("key_source", args=body["args"]))
    assert not ctx.calls


@pytest.mark.parametrize("percent", [0, 1, 29, 57, 58, 99, 100])
def test_exact_volume_including_integrations_that_truncate(percent: int) -> None:
    ctx = Context()
    ctx.send(**ctx.request("volume", percent=percent))
    assert len(ctx.calls) == 1
    domain, service, target, data = ctx.calls[0]
    assert (domain, service, target) == ("media_player", "volume_set", FIRST)
    assert set(data) == {"volume_level"}
    assert 0 <= data["volume_level"] <= 1
    assert int(data["volume_level"] * 100) == percent


@pytest.mark.parametrize("bad", [None, True, 0.25, 20.0, -1, 101, "1", {}, [], 25])
def test_volume_never_coerces_or_repeats(bad: object) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("volume", percent=bad))
    assert not ctx.calls


@pytest.mark.parametrize("change", [
    {"player": FIRST}, {"player": NEAR}, {"player": "*"}, {"player": []},
    {"player": item_key("rooms/study-foyer", SECOND)}, {"revision": None}, {"revision": "short"},
    {"op": "turn_off"}, {"op": "read"}, {"op": []}, {"op": "off"}, {"op": "off", "confirm": 1},
    {"service": "media_play"}, {"data": {}}, {"entity_id": SECOND}, {"percent": 80},
    {"op": "volume"}, {"op": "mute", "muted": True}, {"url": "https://example.invalid"},
])
def test_closed_write_shape(change: dict[str, Any]) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**(ctx.request("next") | change))
    assert not ctx.calls


@pytest.mark.parametrize("bad", [True, -1, "32", 32.0, [], None, 2**40 + 32, 1024])
def test_missing_or_invalid_capability_fails_closed(bad: object) -> None:
    ctx = Context()
    ctx.attributes[FIRST]["supported_features"] = bad
    assert ctx.send(op="read")["players"][0]["actions"] == []
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("next"))
    assert not ctx.calls


@pytest.mark.parametrize("bad", [1.001, -0.2, True, "0.7", None, float("nan"), float("inf")])
def test_bad_level_and_mute_hide_only_the_affected_controls(bad: object) -> None:
    ctx = Context()
    ctx.attributes[FIRST].update(volume_level=bad, is_volume_muted=1)
    row = ctx.send(op="read")["players"][0]
    assert row["percent"] is row["muted"] is None
    assert set(row["actions"]) == {"previous", "next", "pause", "off"}


@pytest.mark.parametrize("state", ["unavailable", "unknown", "buffering", "other"])
def test_no_actions_for_unsettled_readings(state: str) -> None:
    ctx = Context()
    ctx.states[FIRST] = state
    assert ctx.send(op="read")["players"][0]["actions"] == []
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("off", confirm=True))
    assert not ctx.calls


@pytest.mark.parametrize("change", [
    {"media_title": "Another track"}, {"is_volume_muted": True},
    {"volume_level": .251}, {"supported_features": 0},
])
def test_changed_reading_or_player_is_never_retargeted(change: dict[str, Any]) -> None:
    ctx = Context(FIRST, SECOND)
    request = ctx.request("next")
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**(request | {"player": ctx.request("next", 1)["player"]}))
    ctx.attributes[FIRST].update(change)
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**request)
    ctx.entities = frozenset({SECOND})
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**request)
    assert not ctx.calls


@pytest.mark.parametrize("failure", ["disconnect", "error"])
def test_no_retry_or_raw_error_on_lost_ack(failure: str) -> None:
    ctx = Context()
    request = ctx.request("next")
    ctx.live = False
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.send(**request)
    assert not ctx.calls
    ctx.live = True
    ctx.failure = failure
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.send(**request)
    assert len(ctx.calls) == 1
