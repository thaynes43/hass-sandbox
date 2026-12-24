"""Exercise the isolated Music adapter with synthetic readings and a recording caller."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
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
        self.now = 1_800_000_000.0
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
        entity: {"is_volume_muted", "supported_features", "source", "source_list", "shuffle", "repeat", "group_members",
                 "media_position", "media_position_updated_at", "media_duration"}
        for entity in TARGETS
    }
    assert SERVICES == {("media_player", service) for service in (
        "media_previous_track", "media_seek", "media_next_track", "media_pause", "media_play", "volume_set",
        "volume_mute", "turn_on", "turn_off", "select_source", "shuffle_set", "repeat_set",
        "join", "unjoin",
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


# As Home Assistant sends them: a card gets its own fields unchanged.
CHOICES = {"supported_features": ALL | 2048 | 32768 | 262144, "source_list": ["TV", "Line-in"], "source": "TV", "shuffle": False, "repeat": "off"}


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


@pytest.mark.parametrize("state", ["off", "standby", "unavailable", "unknown"])
def test_a_speaker_that_does_not_run_offers_no_choice(state: str) -> None:
    ctx = choosing()
    args = key(ctx, "Line-in")
    ctx.states[FIRST] = state
    assert "keys" not in ctx.send(op="read")["players"][0]
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("key_source", args=args))
    assert not ctx.calls


def test_while_it_loads_its_choices_keep_their_places_and_wait() -> None:
    ctx = choosing()
    before, args = ctx.send(op="read")["players"][0]["keys"], key(ctx, "Line-in")
    ctx.states[FIRST] = "buffering"
    after = ctx.send(op="read")["players"][0]["keys"]
    assert [[found[:2] for found in line["all"]] for line in after] == [[found[:2] for found in line["all"]] for line in before]
    assert all(found[2]["off"] for line in after for found in line["all"])
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("key_source", args=args))
    assert not ctx.calls


@pytest.mark.parametrize("names", [None, "TV\nLine-in", {"TV": 1}, [], [1, None], ["x" * 61], ["a\nb"]])
def test_a_list_that_is_none_offers_no_source(names: object) -> None:
    ctx = choosing(source_list=names)
    assert [line.get("op") for line in ctx.send(op="read")["players"][0]["keys"]] == [None]


def track(state: str = "playing", **changed: Any) -> Context:
    ctx = Context()
    ctx.states[FIRST] = state
    ctx.attributes[FIRST].update({
        "supported_features": ALL | 2, "media_position": 61.27, "media_duration": 245.6,
        "media_position_updated_at": "2027-01-15T07:59:50.500000+00:00", **changed,
    })
    return ctx


def where(ctx: Context) -> object:
    found = ctx.send(op="read")["players"][0].get("track")
    return found and (found["at"], found["of"], found.get("set", False))


def test_where_a_track_is_goes_on_from_the_last_report_while_it_plays() -> None:
    assert datetime.fromtimestamp(Context().now, UTC).isoformat() == "2027-01-15T08:00:00+00:00"
    assert where(track()) == (70.8, 245, True)
    # A page from before this refuses an operation that it does not know, so only the track names it.
    assert "seek" not in track().send(op="read")["players"][0]["actions"]
    assert where(track("paused")) == (61.3, 245, True) and where(track("buffering")) == (61.3, 245, False)
    # A clock ahead of this one, and a report from long ago: never before the last report, never behind the end.
    assert where(track(media_position_updated_at="2027-01-15T08:00:09+00:00")) == (61.3, 245, True)
    assert where(track(media_position_updated_at="2027-01-15T06:00:00+00:00")) == (245, 245, True)


def test_a_speaker_that_cannot_seek_says_where_it_is_and_takes_no_place() -> None:
    ctx = track(supported_features=ALL)
    assert where(ctx) == (70.8, 245, False)
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("seek", seconds=30))
    assert not ctx.calls


@pytest.mark.parametrize("changed", [
    {"media_duration": None}, {"media_duration": 0}, {"media_duration": float("nan")},
    {"media_duration": "245"}, {"media_duration": 400_000}, {"media_duration": True}, {"media_position": None}, {"media_position": -1},
    {"media_position": float("nan")}, {"media_position": "61"}, {"media_position_updated_at": None},
    {"media_position_updated_at": "soon"}, {"media_position_updated_at": 7}, {"media_position_updated_at": "0001-01-01T00:00:00"},
])
def test_a_stream_has_no_such_line(changed: dict[str, Any]) -> None:
    ctx = track(**changed)
    assert where(ctx) is None
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("seek", seconds=30))
    assert not ctx.calls


@pytest.mark.parametrize("state", ["idle", "on", "off", "standby", "unavailable", "unknown"])
def test_a_speaker_without_a_track_has_no_such_line(state: str) -> None:
    assert where(track(state)) is None


def test_moving_within_a_track_is_one_call_with_whole_seconds() -> None:
    for state in ("playing", "paused"):
        ctx = track(state)
        assert ctx.send(**ctx.request("seek", seconds=200)) == {"sent": True}
        assert ctx.calls == [("media_player", "media_seek", FIRST, {"seek_position": 200})]
    for seconds in (-1, 246, 12.5, True, "30", None):
        ctx = track()
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**ctx.request("seek", seconds=seconds))
        assert not ctx.calls
    ctx = track("buffering")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(**ctx.request("seek", seconds=30))
    assert not ctx.calls


def test_time_alone_never_makes_a_press_stale_and_another_song_does() -> None:
    ctx = track()
    body = ctx.request("seek", seconds=200)
    ctx.now += 5
    ctx.attributes[FIRST]["media_position"] = 63
    assert ctx.send(**body) == {"sent": True}
    ctx.attributes[FIRST]["media_title"] = "Another song"
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(**body)
    assert len(ctx.calls) == 1


HOUSE = ("media_player.kitchen", "media_player.study", "media_player.living_room")
GROUPS = ALL | 524288


def house(states: str = "playing idle idle", *groups: tuple[int, ...]) -> Context:
    """Kitchen, study and living room. Each group is given by places, the one that leads first."""
    ctx = Context(*HOUSE)
    for at, state in enumerate(states.split()):
        ctx.states[HOUSE[at]] = state
        ctx.attributes[HOUSE[at]].update(supported_features=GROUPS, group_members=[])
    for group in groups:
        for at in group:
            ctx.attributes[HOUSE[at]]["group_members"] = [HOUSE[each] for each in group]
    return ctx


def reading(ctx: Context, at: int) -> dict[str, Any]:
    home = item_key("home", HOUSE[at])
    return next(row for row in ctx.send(op="read")["players"] if row["home"] == home)


def members(ctx: Context, at: int) -> dict[str, str]:
    """What the group row of this speaker says of each other one."""
    row: dict[str, Any] = next((line for line in reading(ctx, at).get("keys", []) if line.get("op") == "key_group"), {"all": []})
    return {label: ("on" if more["on"] else "alone") + (" waits" if "off" in more else "") for _, label, more in row["all"]}


def says(ctx: Context, at: int, other: int) -> str:
    """The second line of the key for the other speaker: what a press will do."""
    name = reading(ctx, other)["label"]
    row = next(line for line in reading(ctx, at)["keys"] if line.get("op") == "key_group")
    return str(next(more.get("says", "") for _, label, more in row["all"] if label == name))


def press(ctx: Context, at: int, other: int) -> None:
    found = reading(ctx, at)
    label = reading(ctx, other)["label"]
    row = next(line for line in found["keys"] if line.get("op") == "key_group")
    args = next(more["with"] for _, name, more in row["all"] if name == label)
    assert ctx.send(op="key_group", player=found["id"], revision=found["revision"], args=args) == {"sent": True}


def test_a_speaker_shows_the_others_and_never_their_entities() -> None:
    ctx = house("playing idle idle", (0, 1))
    study, living = (reading(ctx, at)["label"] for at in (1, 2))
    assert members(ctx, 0) == {study: "on", living: "alone"}
    assert "media_player." not in json.dumps(ctx.send(op="read"))
    assert not ctx.calls


@pytest.mark.parametrize(("states", "groups", "at", "other", "service", "target", "joins", "word"), [
    ("playing idle idle", (), 0, 1, "join", 0, 1, ""),        # the other one comes along
    ("playing off idle", (), 0, 1, "join", 0, 1, ""),         # one that is off wakes up
    ("idle idle idle", (), 1, 0, "join", 1, 0, ""),
    ("playing playing idle", (), 0, 1, "join", 0, 1, "Stops its own music"),
    ("idle playing idle", (), 0, 1, "join", 1, 0, "Its music plays here"),  # this one goes to the music
    ("idle playing playing", ((2, 1),), 0, 1, "join", 2, 0, "Its music plays here"),  # and joins the one that leads
    ("idle idle idle", ((2, 1),), 0, 1, "join", 2, 0, "Joins its group"),
    ("playing playing idle", ((1, 0),), 0, 2, "join", 1, 2, ""),  # a member brings another to the one that leads
    # Music Assistant takes it out of its old group first, as after the original's dialog.
    ("playing playing playing", ((2, 1),), 0, 1, "join", 0, 1, "Leaves its group"),
    ("playing idle idle", ((2, 1),), 0, 1, "join", 0, 1, "Leaves its group"),
    ("playing idle idle", ((1, 2),), 0, 1, "join", 0, 1, "Ends its group"),
    ("idle playing playing", ((1, 2),), 0, 1, "join", 1, 0, "Its music plays here"),
    ("playing playing idle", ((0, 1),), 0, 1, "unjoin", 1, None, ""),
    ("playing playing playing", ((2, 0, 1),), 0, 1, "unjoin", 1, None, ""),
    ("playing playing idle", ((1, 0),), 0, 1, "unjoin", 0, None, "Its music stops here"),  # this one leaves, not the one that leads
    ("idle idle idle", ((1, 0),), 0, 1, "unjoin", 0, None, "This speaker leaves"),
])
def test_grouping_goes_to_the_one_that_leads_and_says_beforehand_what_it_does(
    states: str, groups: tuple[tuple[int, ...], ...], at: int, other: int, service: str, target: int, joins: int | None, word: str,
) -> None:
    ctx = house(states, *groups)
    assert says(ctx, at, other) == word
    press(ctx, at, other)
    data = {} if joins is None else {"group_members": [HOUSE[joins]]}
    assert ctx.calls == [("media_player", service, HOUSE[target], data)]


@pytest.mark.parametrize(("states", "groups", "at", "other", "word"), [
    ("playing idle idle", (), 0, 1, "{1} did not join"),
    ("idle playing idle", (), 0, 1, "{0} did not join"),  # this one goes to the music
    ("playing playing idle", ((0, 1),), 0, 1, "{1} did not leave"),
    ("playing playing idle", ((1, 0),), 0, 1, "{0} did not leave"),
    ("playing playing idle", ((1, 2),), 0, 1, None),  # cannot be pressed
])
def test_a_key_names_the_speaker_that_would_have_moved(
    states: str, groups: tuple[tuple[int, ...], ...], at: int, other: int, word: str | None,
) -> None:
    ctx = house(states, *groups)
    labels = [reading(ctx, each)["label"] for each in range(3)]
    row = next(line for line in reading(ctx, at)["keys"] if line.get("op") == "key_group")
    (more,) = [more for _, label, more in row["all"] if label == labels[other]]
    assert more.get("miss") == (word and word.format(*labels))


@pytest.mark.parametrize("state", ["playing", "paused"])
def test_the_one_that_leads_a_group_with_music_cannot_be_taken_and_its_key_says_why(state: str) -> None:
    ctx = house(f"playing {state} {state}", (1, 2))
    study, living = (reading(ctx, at)["label"] for at in (1, 2))
    assert members(ctx, 0) == {study: "alone waits", living: "alone"}
    assert (says(ctx, 0, 1), says(ctx, 0, 2)) == ("Leads its group's music", "Leaves its group")
    with pytest.raises(ValueError, match="^rejected$"):
        press(ctx, 0, 1)
    assert not ctx.calls


def test_what_a_key_said_is_what_it_does_or_it_is_refused() -> None:
    ctx = house("playing idle idle")
    found = reading(ctx, 0)
    row = next(line for line in found["keys"] if line.get("op") == "key_group")
    ctx.states[HOUSE[1]] = "playing"  # now it would lose its own music, and the key did not say so
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.send(op="key_group", player=found["id"], revision=found["revision"], args=row["all"][0][2]["with"])
    assert not ctx.calls


@pytest.mark.parametrize("leads", [True, False])
def test_a_group_with_a_speaker_that_has_no_card_can_be_left_but_not_led_from_here(leads: bool) -> None:
    ctx = house()
    ctx.attributes[HOUSE[0]]["group_members"] = [NEAR, HOUSE[0]] if leads else [HOUSE[0], NEAR]
    found = reading(ctx, 0)
    row = next(line for line in found["keys"] if line.get("op") == "key_group")
    *cards, others = row["all"]
    assert NEAR not in json.dumps(found) and others[:2] == ["others", "Others"]
    # Its own leader is out of reach, so nobody can be brought along. It can leave.
    assert [("off" in more, more["on"]) for _, _, more in [*cards, others]] == [(leads, False), (leads, False), (not leads, True)]
    assert [more.get("says") for _, _, more in cards] == (["Another speaker leads"] * 2 if leads else [None, None])
    body = {"op": "key_group", "player": found["id"], "revision": found["revision"], "args": others[2]["with"]}
    if leads:
        assert ctx.send(**body) == {"sent": True}
        assert ctx.calls == [("media_player", "unjoin", HOUSE[0], {})]
    else:
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.send(**body)
        assert not ctx.calls


def test_a_leader_that_this_card_cannot_reach_makes_the_others_wait() -> None:
    ctx = house("playing playing idle", (1, 0))
    ctx.entities = frozenset({HOUSE[0], HOUSE[2]})
    assert members(ctx, 0) == {reading(ctx, 2)["label"]: "alone waits"}


def test_only_speakers_that_can_group_and_answer_are_in_the_row() -> None:
    for state in ("unavailable", "unknown", "other"):
        ctx = house(f"playing {state} idle")
        assert list(members(ctx, 0)) == [reading(ctx, 2)["label"]]
        assert members(ctx, 1) == {}
    ctx = house()
    ctx.attributes[HOUSE[1]]["supported_features"] = ALL
    assert list(members(ctx, 0)) == [reading(ctx, 2)["label"]] and members(ctx, 1) == {}
    for state in ("off", "standby"):
        assert members(house(f"{state} idle idle"), 0) == {}
    ctx = house("buffering idle idle", (0, 1))
    assert set(members(ctx, 0).values()) == {"on waits", "alone waits"}
    # The third may still join them through the one that answers.
    assert set(members(ctx, 2).values()) == {"alone waits", "alone"}


@pytest.mark.parametrize("broken", [None, "media_player.study", [HOUSE[1], HOUSE[2]], [HOUSE[0], 5], {HOUSE[0]: 1, HOUSE[1]: 1}])
def test_a_group_that_cannot_be_read_is_none(broken: object) -> None:
    ctx = house()
    ctx.attributes[HOUSE[0]]["group_members"] = broken
    assert set(members(ctx, 0).values()) == {"alone"}


@pytest.mark.parametrize("args", [
    {}, None, [], {"at": 0}, {"on": True}, {"at": 99, "on": True}, {"at": -1, "on": True}, {"at": 1.0, "on": 1}, {"entity_id": HOUSE[1]},
])
def test_grouping_takes_only_an_offered_key(args: Any) -> None:
    ctx = house()
    found = reading(ctx, 0)
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.send(op="key_group", player=found["id"], revision=found["revision"], args=args)
    assert not ctx.calls


def test_a_long_group_row_says_in_its_name_who_is_in_it() -> None:
    ctx = Context(*TARGETS)
    for entity in TARGETS:
        ctx.attributes[entity].update(supported_features=GROUPS, group_members=[FIRST, SECOND] if entity in {FIRST, SECOND} else [])
    rows = {row["home"]: row["keys"][-1] for row in ctx.send(op="read")["players"]}
    grouped, alone = rows[item_key("home", FIRST)], rows[item_key("home", "media_player.back_yard")]
    label = next(found[1] for found in grouped["all"] if found[2]["on"])
    assert (grouped["name"], grouped["fold"], len(grouped["all"])) == (f"Group with {label}", True, 9)
    assert (alone["name"], alone["fold"]) == ("Group", True)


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
    ctx.attributes[FIRST]["source_list"] = ["Fixture Radio", "TV", "Line-in"]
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
