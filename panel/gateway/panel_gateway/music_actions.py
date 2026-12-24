"""Music detail for the existing UniFi Connect speaker cards (OP1423)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Protocol

from panel_gateway.connected import calendar_title
from panel_gateway.device_controls import _volume_level
from panel_gateway.media_track import TRACK_KEYS, track_line
from panel_gateway.room_exterior import ROOMS as EXTERIOR
from panel_gateway.room_keys import Row, key, offered, row
from panel_gateway.room_main import ROOMS as MAIN
from panel_gateway.room_picks import choice_row, order_keys, picked, source_row
from panel_gateway.room_power import item_key
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS
from panel_gateway.upstream import upstream_value


class CardContext(Protocol):
    """Structural subset for the isolated adapter until shared wiring lands."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


# Exact media-player cards in the native dashboard. The TV info buttons,
# voice grouping scripts and other mapped media entities confer no rights.
TARGETS: frozenset[str] = frozenset({
    "media_player.kitchen", "media_player.living_room", "media_player.study",
    "media_player.primary_bedroom", "media_player.primary_bathroom",
    "media_player.blue_room", "media_player.pink_room", "media_player.white_room",
    "media_player.kids_bathroom", "media_player.back_yard",
})
_PLAYERS = {
    item_key(view, entity): (entity, label)
    for rooms in (MAIN, UPSTAIRS, EXTERIOR)
    for view, rows in rooms.items()
    for entity, _, label in rows if entity in TARGETS
}
# What the rows of a room's speaker are made of. A card gets it as Home Assistant sends it.
_CHOSEN = frozenset({"source", "source_list", "shuffle", "repeat"})
# Title, artist and level are already in the connected media projection.
FIELDS: dict[str, frozenset[str]] = {
    entity: _CHOSEN | TRACK_KEYS | {"supported_features", "is_volume_muted", "group_members"} for entity in TARGETS
}
_GROUPING = 524288
_NAMES = dict(_PLAYERS.values())
_OTHERS = len(_PLAYERS)  # the place in a group row after the last speaker

# HA MediaPlayerEntityFeature bits, independent even for opposite directions.
_ACTIVE = {"playing", "paused", "idle", "on"}
_CALLS = {
    "previous": (16, "media_previous_track", {"playing", "paused"}),
    "play": (16384, "media_play", {"paused", "idle"}),
    "pause": (1, "media_pause", {"playing"}),
    "next": (32, "media_next_track", {"playing", "paused"}),
    "seek": (2, "media_seek", {"playing", "paused"}),
    "volume": (4, "volume_set", _ACTIVE),
    "mute": (8, "volume_mute", _ACTIVE),
    "unmute": (8, "volume_mute", _ACTIVE),
    "on": (128, "turn_on", {"off", "standby"}),
    "off": (256, "turn_off", _ACTIVE),
}
# Its source, shuffle and repeat are the rows that its room has, with the same rule: only what a row offers goes out.
_KEYS = frozenset({"select_source", "shuffle_set", "repeat_set", "join", "unjoin"})
SERVICES: frozenset[tuple[str, str]] = frozenset(
    ("media_player", service) for service in _KEYS | {service for _, service, _ in _CALLS.values()}
)

# Every open sheet of a speaker reads again and again. It sends nothing, and must not wait for another wall's tap.
SHARED = frozenset({"read"})


def _group(every: Mapping[str, Mapping[str, Any]], entity: str) -> list[str]:
    """Who plays together with ``entity``, the one that leads first. Alone it leads itself."""
    members = every.get(entity, {}).get("group_members")
    if type(members) is list and len(members) > 1 and entity in members and all(type(each) is str for each in members):
        return members
    return [entity]


def _together(ctx: CardContext, mine: str, other: str) -> tuple[tuple[str, str, dict[str, Any]] | None, str]:
    """The call that lets two speakers play the same, or ends it, and what its key says beforehand. None: not now.

    As the household's own voice command does it: a speaker joins the one that leads, never a member, because
    joining a member takes a group apart. The one that leads never leaves, because the music is its own. As in
    the original, Music Assistant takes a speaker out of its old group first. The original does not say so.
    One that leads a group with music stays there: Music Assistant leaves it out of a join and reports no error.
    """
    every, states = ctx.attributes, ctx.states
    ours, theirs = _group(every, mine), _group(every, other)
    if other in ours:
        if other == ours[0]:
            return (mine, "unjoin", {}), "Its music stops here" if states.get(mine) == "playing" else "This speaker leaves"
        return (other, "unjoin", {}), ""
    playing = states.get(other) == "playing"
    # The music that plays is the one that is shared, also when it plays there and not here. A silent speaker
    # goes to a group, too: there is nothing here to lose.
    if len(ours) == 1 and states.get(mine) != "playing" and (playing or len(theirs) > 1):
        leads, joins, says = theirs[0], mine, "Its music plays here" if playing else "Joins its group"
    else:
        if len(theirs) > 1 and other == theirs[0] and states.get(other) in {"playing", "paused"}:
            return None, "Leads its group's music"
        leads, joins = ours[0], other
        # A silent group ends when the one that leads it goes.
        says = ("Ends its group" if other == theirs[0] else "Leaves its group") if len(theirs) > 1 else "Stops its own music" if playing else ""
    # One without a card here may not be called, so nobody can join it.
    return ((leads, "join", {"group_members": [joins]}), says) if leads in ctx.entities & TARGETS else (None, "Another speaker leads")


def _group_row(ctx: CardContext, mine: str) -> list[Row]:
    """The other speakers that answer, each on while it plays the same as this one."""
    states, every = ctx.states, ctx.attributes

    def groups(entity: str, among: set[str]) -> bool:
        features = every.get(entity, {}).get("supported_features")
        return entity in ctx.entities and states.get(entity) in among and type(features) is int and bool(features & _GROUPING)

    if not groups(mine, _ACTIVE | {"buffering"}):
        return []
    ours = _group(every, mine)
    keys, names = [], []
    for at, (player, (entity, label)) in enumerate(_PLAYERS.items()):
        # One that is off wakes up when it joins. One that loads keeps its place in the row.
        if entity == mine or not groups(entity, _ACTIVE | {"off", "standby", "buffering"}):
            continue
        on = entity in ours
        if on:
            names.append(label)
        call, says = _together(ctx, mine, entity)
        ready = call is not None and "buffering" not in {states[mine], states[entity]}
        # Music Assistant leaves out a speaker that cannot play with the others, and reports no error.
        moves = call[2].get("group_members", [call[0]])[0] if call else ""
        miss = f"{_NAMES[moves]} did not {'leave' if on else 'join'}" if call else ""
        keys.append(key(player, label, given={"at": at, "on": not on}, on=on, ready=ready, says=says, miss=miss))
    if not TARGETS.issuperset(ours):
        # Grouped elsewhere with a speaker that has no card here. This one can still leave.
        names.append("others")
        leaves = ours[0] not in TARGETS and states[mine] != "buffering"
        keys.append(key("others", "Others", given={"at": _OTHERS, "on": False}, on=True, ready=leaves, says="Not on this list"))
    found = choice_row({}, "key_group", "Group", keys, None)
    # A long list is closed: its name says who is in the group.
    return [{**line, "name": "Group with " + ", ".join(names)} if names and "fold" in line else line for line in found]


def _track(attrs: Mapping[str, Any], state: str, features: int, now: float) -> dict[str, float | bool]:
    """How far a track is by now, its length, and whether it can be moved. While it loads it stays, and nobody can."""
    bit, _, states = _CALLS["seek"]
    if (line := track_line(attrs, state)) is None:
        return {}
    at, since, whole = line
    here = at if since is None else at + max(0.0, now - since)
    return {"at": round(min(here, whole), 1), "of": whole, **({"set": True} if features & bit and state in states else {})}


def _reading(ctx: CardContext, player: str) -> dict[str, Any]:
    entity, label = _PLAYERS[player]
    state = ctx.states.get(entity)
    if type(state) is not str or state not in _ACTIVE | {"off", "standby", "buffering", "unknown"}:
        state = "unavailable"
    attrs = ctx.attributes.get(entity, {})
    features = attrs.get("supported_features")
    if type(features) is not int or not 0 <= features <= 0x7FFFFFFF:
        features = 0

    level = attrs.get("volume_level")
    if state not in _ACTIVE or (type(level) is not float and type(level) is not int) or not 0 <= level <= 1:
        level = None
    muted = attrs.get("is_volume_muted")
    if state not in _ACTIVE or type(muted) is not bool:
        muted = None
    where = _track(attrs, state, features, ctx.now)
    actions = [
        op for op, (bit, _, states) in _CALLS.items()
        if op != "seek" and state in states and features & bit  # that one stands in the track
        and (op != "volume" or level is not None)
        and (op != "mute" or muted is False)
        and (op != "unmute" or muted is True)
    ]
    # A name or a choice of a speaker that is off or gone is an old one. While it loads, they wait.
    ready = state in _ACTIVE
    known = _known(attrs, features) if ready or state == "buffering" else {}
    shuffle, repeat = order_keys(known, ready)
    keys = row([*shuffle, *repeat]) + source_row(known, ready) + _group_row(ctx, entity)
    track = state in {"playing", "paused", "buffering"}
    title = attrs.get("media_title") if track else None
    artist = attrs.get("media_artist") if track else None
    # Include even a non-displayable track change in the precondition. Never
    # send raw metadata, entity names, HA contexts or capability masks.
    source = (player, state, features, level, muted,
              title if type(title) is str else None, artist if type(artist) is str else None, keys)
    revision = hashlib.sha256(json.dumps(source).encode()).hexdigest()[:32]
    return {
        "id": player, "home": item_key("home", entity), "label": label,
        "state": state, "percent": None if level is None else int(level * 100 + 0.5),
        "muted": muted, "title": calendar_title(title), "artist": calendar_title(artist),
        "actions": actions, "revision": revision, **({"keys": keys} if keys else {}), **({"track": where} if where else {}),
    }


def _known(attrs: Mapping[str, Any], features: int) -> dict[str, object]:
    """These attributes as a room has them: bounded, and a list of names as one text."""
    return {"supported_features": features, **{name: upstream_value(name, attrs.get(name)) for name in _CHOSEN}}


def _choice(ctx: CardContext, entity: str, op: str, args: object) -> tuple[str, str, dict[str, Any]] | None:
    """The call of a key that this speaker offers now, with its target."""
    if op != "key_group":
        attrs = ctx.attributes.get(entity, {})
        found = picked(_known(attrs, attrs["supported_features"]), op, args)
        return (entity, *found) if found else None
    if not isinstance(args, dict) or type(args.get("at")) is not int or type(args.get("on")) is not bool:
        return None
    if args["at"] == _OTHERS:
        return entity, "unjoin", {}
    return _together(ctx, entity, list(_PLAYERS.values())[args["at"]][0])[0]


async def handle(ctx: CardContext, body: dict[str, Any], *, own: frozenset[str] | None = None) -> dict[str, Any]:
    """Home's sheet has every speaker. A room gives its ``own``, and no other one is read or told there."""
    if type(body) is not dict or type(op := body.get("op")) is not str:
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    mine = ctx.entities if own is None else ctx.entities & own
    if op == "read":
        if set(body) != {"op"}:
            raise ValueError("rejected")
        return {"players": [_reading(ctx, key) for key, (entity, _) in _PLAYERS.items() if entity in mine]}

    keys = {"op", "player", "revision"}
    player, revision = body.get("player"), body.get("revision")
    data: dict[str, Any] = {}
    if op == "volume":
        keys.add("percent")
        percent = body.get("percent")
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("rejected")
        data["volume_level"] = _volume_level(percent)
    elif op == "seek":
        keys.add("seconds")
        if type(seconds := body.get("seconds")) is not int or seconds < 0:
            raise ValueError("rejected")
        data["seek_position"] = seconds
    elif op in {"mute", "unmute"}:
        data["is_volume_muted"] = op == "mute"
    elif op.startswith("key_"):
        keys.add("args")
    elif op == "off":
        keys.add("confirm")
        if body.get("confirm") is not True:
            raise ValueError("rejected")
    if (
        (op not in _CALLS and not op.startswith("key_")) or set(body) != keys
        or type(player) is not str or player not in _PLAYERS
        or type(revision) is not str or not re.fullmatch("[0-9a-f]{32}", revision)
    ):
        raise ValueError("rejected")
    entity, _ = _PLAYERS[player]
    if entity not in mine:
        raise ValueError("rejected")
    current = _reading(ctx, player)
    if current["revision"] != revision:
        raise ValueError("conflict")
    if op in _CALLS:
        track = current.get("track", {})
        if (
            "set" not in track or body["seconds"] > track["of"] if op == "seek"
            else op not in current["actions"] or (op == "volume" and current["percent"] == body["percent"])
        ):
            raise ValueError("rejected")
        service = _CALLS[op][1]
    else:
        choice = _choice(ctx, entity, op, body["args"]) if offered({"details": current}, op, body["args"]) else None
        if choice is None:
            raise ValueError("rejected")
        entity, service, data = choice

    try:
        await ctx.call("media_player", service, entity, data)
    except ValueError:
        raise ValueError("unconfirmed") from None
    if not ctx.valid():
        raise ValueError("unconfirmed")
    # The card context supplies no correlated state event. Only acknowledge dispatch.
    return {"sent": True}
