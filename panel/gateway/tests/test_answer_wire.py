"""What two open sheets are answered is whole, bounded and plain (OP1463).

The Music sheet and the notice sheet draw an answer as it comes and check nothing a second
time. This states the contract of both answers, as the display once checked it, and holds it
against hostile readings. The rows of the views have theirs in ``test_home_wire.py``. All
names, titles and notices are made up.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from typing import Any

import pytest

from panel_gateway import music_actions, notice_actions
from tests.test_home_wire import _NOW, _NUMBERS, _House, _plain, _text, _whole
from tests.test_music_actions import ALL, Context
from tests.test_notice_actions import Publisher
from tests.test_school_wire import _ODD

# A place in the track, source, shuffle, repeat and grouping.
_ROOM = 2 | 2048 | 32768 | 262144 | 524288
_OPERATIONS = {"previous", "play", "pause", "next", "volume", "mute", "unmute", "on", "off"}
_STATES = {"playing", "paused", "idle", "buffering", "on", "off", "standby", "unknown", "unavailable"}
_ITEM = re.compile(r"item_[a-f0-9]{24}", re.ASCII)
_HASH = re.compile(r"[a-f0-9]{32}", re.ASCII)


# --- the contract ----------------------------------------------------------------------

def check_keys(rows: Any) -> None:
    """The rows of keys of one device, as ``room_keys`` words them. No list is ever empty."""
    assert type(rows) is list and rows
    for row in rows:
        assert {"all"} <= set(row) <= {"all", "op", "now", "name", "fold", "tile"} and ("op" in row) == ("now" in row)
        assert "op" not in row or re.fullmatch("key_[a-z]+|position", row["op"])
        # Which of them is on, or None where the device does not say.
        assert row.get("now") is None or type(row["now"]) is str
        _plain(row.get("name", "-"), 400)
        assert type(row["all"]) is list and row["all"]
        for value, label, *more in row["all"]:
            # A source keeps the name that the speaker gives it, also an odd one.
            _text(value, 512, empty=True)
            _text(label, 512)
            assert label.strip()
            assert len(more) <= 1
            for name, held in (more[0] if more else {}).items():
                if name == "with":
                    assert held and all(type(each) in (int, bool) for each in held.values())
                elif name in ("on", "off"):
                    assert type(held) is bool
                else:
                    assert name in ("draw", "says", "tell", "miss")
                    _plain(held, 240)


def check_players(answer: dict[str, Any]) -> None:
    assert set(answer) == {"players"}
    players = answer["players"]
    assert type(players) is list and len(players) <= 10
    # The sheet lists them by these names, so each one is there once.
    assert len({name for player in players for name in (player["id"], player["home"])}) == 2 * len(players)
    for player in players:
        assert set(player) - {"keys", "track"} == {"id", "home", "revision", "label", "state", "percent", "muted", "title", "artist", "actions"}
        assert _ITEM.fullmatch(player["id"]) and _ITEM.fullmatch(player["home"]) and _HASH.fullmatch(player["revision"])
        _plain(player["label"], 80)
        assert player["state"] in _STATES
        # What a speaker that is off still reports is an old reading, and so is the title of one that plays nothing.
        assert player["state"] in {"playing", "paused", "idle", "on"} or player["percent"] is player["muted"] is None
        assert player["state"] in {"playing", "paused", "buffering"} or player["title"] is player["artist"] is None
        _whole(player["percent"] or 0, 0, 100)
        assert player["muted"] is None or type(player["muted"]) is bool
        for text in (player["title"], player["artist"]):
            assert text is None or text == text.strip()
            _plain(text or "-", 240)
        assert type(player["actions"]) is list and set(player["actions"]) <= _OPERATIONS
        assert len(set(player["actions"])) == len(player["actions"])
        assert "volume" not in player["actions"] or player["percent"] is not None
        if "keys" in player:
            check_keys(player["keys"])
        if "track" in player:
            track = player["track"]
            assert {"at", "of"} <= set(track) <= {"at", "of", "set"} and track.get("set", True) is True
            _whole(track["of"], 1, 360_000)
            assert type(track["at"]) in (int, float) and 0 <= track["at"] <= track["of"]


def check_notices(answer: dict[str, Any]) -> None:
    assert set(answer) - {"confirmed"} == {"paused", "resumeAt", "count", "notice"}
    assert type(answer["paused"]) is bool and answer.get("confirmed", True) is True
    if (notice := answer["notice"]) is None:
        return
    assert {"text", "token", "dismissible"} <= set(notice) <= {"text", "token", "dismissible", "createdAt", "expiresAt"}
    assert _HASH.fullmatch(notice["token"]) and type(notice["dismissible"]) is bool
    _plain(notice["text"], 512)
    # Compared with the row that Home was sent, so a time that is not known is not there at all.
    _whole(notice.get("createdAt", 1), 1, 4_102_444_800)


# --- hostile readings ------------------------------------------------------------------

def _speakers(house: _House) -> Context:
    ctx = Context(*music_actions.TARGETS)
    ctx.now = _NOW.timestamp()
    for entity in sorted(ctx.entities):
        ctx.states[entity] = house.pick([*_STATES], ("", " ", "Playing", "none", "x" * 300, "<b>"), 0.1)
        if house.rng.random() < 0.05:
            del ctx.states[entity]  # Home Assistant does not have it now
        ctx.attributes[entity] = {
            "supported_features": house.pick([ALL | _ROOM, ALL | _ROOM, ALL & ~4, 0], (*_ODD, *_NUMBERS)),
            "volume_level": house.pick([0, 0.25, 0.555, 1.0], (*_ODD, *_NUMBERS, 1.001, -0.2, float("nan"), float("inf"))),
            "is_volume_muted": house.pick([True, False], (*_ODD, *_NUMBERS), 0.2),
            "media_title": house.word(), "media_artist": house.word(),
            "media_duration": house.pick([245, 245.5], (*_ODD, *_NUMBERS)), "media_position": house.pick([0, 12.25, 244], (*_ODD, *_NUMBERS)),
            "media_position_updated_at": house.pick(["2026-12-15T16:59:00+00:00"]),
            "source": house.word(), "source_list": house.rows(house.word), "shuffle": house.pick([True, False]),
            "repeat": house.pick(["off", "all", "one"]), "group_members": house.pick([house.rng.sample(sorted(ctx.entities), 3), [entity], None]),
        }
    return ctx


def _desk(house: _House) -> Publisher:
    ctx = Publisher(*"abcd"[: house.rng.choice([0, 1, 2, 4])], paused=house.rng.random() < 0.6)
    for item in ctx.items:
        item["text"] = house.word()
        item["created_at"] = house.pick([item["created_at"], item["created_at"] + 0.5], (*_ODD, *_NUMBERS), 0.15)
        item["hidden"] = house.pick([False], (True, "yes", 1))
    ctx.index = house.rng.randrange(max(len(ctx.items), 1))
    ctx.publish()
    attributes = ctx.attributes["sensor.dashboard_notify_status"]
    attributes["paused"] = house.pick([ctx.paused], (*_ODD, 0, 1, "true"), 0.05)
    return ctx


def test_every_answer_about_the_speakers_is_whole_and_bounded() -> None:
    seen: Counter[str] = Counter()
    for seed in range(300):
        answer = _speakers(_House(seed)).send(op="read")
        try:
            check_players(answer)
        except AssertionError as error:
            raise AssertionError(f"house {seed}: {error}") from error
        for player in answer["players"]:
            seen.update([player["state"], *player["actions"], *(name for name, value in player.items() if value is not None)])
            seen.update(row.get("op", "a key") for row in player.get("keys", ()))
            seen.update("set" for _ in range("set" in player.get("track", {})))
    # What nothing reaches is not held.
    assert not [name for name in (*_STATES, *_OPERATIONS, "percent", "muted", "title", "artist", "keys", "track", "set", "a key", "key_source", "key_group") if not seen[name]]


def test_every_answer_about_the_notices_is_whole_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notice_actions, "CHECK_SECONDS", 0)
    seen: Counter[str] = Counter()

    def ask(ctx: Publisher, **body: Any) -> dict[str, Any]:
        try:
            answer = asyncio.run(notice_actions.handle(ctx, body))
        except ValueError:
            seen["refused"] += 1  # The display gets a code and no answer.
            return {}
        check_notices(answer)
        seen.update([str(body["op"]), *(answer["notice"] or {"none": 1})])
        return answer

    for seed in range(300):
        ctx = _desk(_House(seed))
        try:
            ask(ctx, op="read")
            notice = ask(ctx, op="pause", paused=True).get("notice")
            if notice:
                ask(ctx, op="dismiss", notice=notice["token"])
            ask(ctx, op="pause", paused=False)
        except AssertionError as error:
            raise AssertionError(f"house {seed}: {error}") from error
    assert not {"read", "pause", "dismiss", "refused", "none", "createdAt", "dismissible"} - set(seen)
