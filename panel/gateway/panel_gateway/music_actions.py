"""Music detail for the existing UniFi Connect speaker cards (OP1423)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Protocol

from panel_gateway.connected import calendar_title
from panel_gateway.device_controls import _volume_level
from panel_gateway.room_exterior import ROOMS as EXTERIOR
from panel_gateway.room_keys import offered, row
from panel_gateway.room_main import ROOMS as MAIN
from panel_gateway.room_picks import order_keys, picked, source_row
from panel_gateway.room_power import item_key
from panel_gateway.room_upstairs import ROOMS as UPSTAIRS


class CardContext(Protocol):
    """Structural subset for the isolated adapter until shared wiring lands."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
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
# Title, artist and level are already in the connected media projection.
FIELDS: dict[str, frozenset[str]] = {
    entity: frozenset({"supported_features", "is_volume_muted", "source", "source_list", "shuffle", "repeat"}) for entity in TARGETS
}

# HA MediaPlayerEntityFeature bits, independent even for opposite directions.
_ACTIVE = {"playing", "paused", "idle", "on"}
_CALLS = {
    "previous": (16, "media_previous_track", {"playing", "paused"}),
    "play": (16384, "media_play", {"paused", "idle"}),
    "pause": (1, "media_pause", {"playing"}),
    "next": (32, "media_next_track", {"playing", "paused"}),
    "volume": (4, "volume_set", _ACTIVE),
    "mute": (8, "volume_mute", _ACTIVE),
    "unmute": (8, "volume_mute", _ACTIVE),
    "on": (128, "turn_on", {"off", "standby"}),
    "off": (256, "turn_off", _ACTIVE),
}
# Its source, shuffle and repeat are the rows that its room has, with the same rule: only what a row offers goes out.
_KEYS = frozenset({"select_source", "shuffle_set", "repeat_set"})
SERVICES: frozenset[tuple[str, str]] = frozenset(
    ("media_player", service) for service in _KEYS | {service for _, service, _ in _CALLS.values()}
)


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
    actions = [
        op for op, (bit, _, states) in _CALLS.items()
        if state in states and features & bit
        and (op != "volume" or level is not None)
        and (op != "mute" or muted is False)
        and (op != "unmute" or muted is True)
    ]
    # A name or a choice of a speaker that is off or gone is an old one.
    known = attrs if state in _ACTIVE else {}
    shuffle, repeat = order_keys(known, True)
    keys = row([*shuffle, *repeat]) + source_row(known, True)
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
        "actions": actions, "revision": revision, **({"keys": keys} if keys else {}),
    }


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    if type(body) is not dict or type(op := body.get("op")) is not str:
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    if op == "read":
        if set(body) != {"op"}:
            raise ValueError("rejected")
        return {"players": [_reading(ctx, key) for key, (entity, _) in _PLAYERS.items() if entity in ctx.entities]}

    keys = {"op", "player", "revision"}
    player, revision = body.get("player"), body.get("revision")
    data: dict[str, Any] = {}
    if op == "volume":
        keys.add("percent")
        percent = body.get("percent")
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("rejected")
        data["volume_level"] = _volume_level(percent)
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
    if entity not in ctx.entities:
        raise ValueError("rejected")
    current = _reading(ctx, player)
    if current["revision"] != revision:
        raise ValueError("conflict")
    if op in _CALLS:
        if op not in current["actions"] or (op == "volume" and current["percent"] == body["percent"]):
            raise ValueError("rejected")
        service = _CALLS[op][1]
    else:
        choice = picked(ctx.attributes.get(entity, {}), op, body["args"])
        if choice is None or not offered({"details": current}, op, body["args"]):
            raise ValueError("rejected")
        service, data = choice

    try:
        await ctx.call("media_player", service, entity, data)
    except ValueError:
        raise ValueError("unconfirmed") from None
    if not ctx.valid():
        raise ValueError("unconfirmed")
    # The card context supplies no correlated state event. Only acknowledge dispatch.
    return {"sent": True}
