"""Two-speaker volume relay state machine against a synthetic send (OP1226).

Disconnected: no gateway, HA, device, network or real data. Entities are
synthetic and each test forges the observations and contexts, so what confirms is
explicit. ``confirmed`` here proves only the state machine, never an HA outcome.
"""

from __future__ import annotations

import pytest

from tests.volume_relay import (
    ACTION_IDS,
    ENTITIES,
    VolumeRelay,
    allowed_levels,
    parse_reading,
)

PLAYING = {"state": "playing", "volume": 40}


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail: Exception | None = None

    def __call__(self, call: dict[str, object]) -> None:
        if self.fail is not None:
            raise self.fail
        self.calls.append(call)


def make(
    reading: dict[str, object] | None = None, speaker: str = "kitchen"
) -> tuple[VolumeRelay, Recorder]:
    send = Recorder()
    relay = VolumeRelay(send)
    assert relay.observe(speaker, dict(reading or PLAYING)) is None
    return relay, send


def at(volume: int, state: str = "playing") -> dict[str, object]:
    return {"state": state, "volume": volume}


def test_fixed_ids_and_entities() -> None:
    assert ACTION_IDS == {"kitchen.volume", "den.volume"}
    assert ENTITIES == {
        "kitchen": "media_player.synthetic_kitchen",
        "den": "media_player.synthetic_den",
    }


@pytest.mark.parametrize(
    ("volume", "levels"),
    [(40, {35, 45}), (0, {5}), (3, {8, 0}), (98, {100, 93}), (100, {95})],
)
def test_allowed_levels_clip_and_differ(volume: int, levels: set[int]) -> None:
    assert allowed_levels(volume) == levels


@pytest.mark.parametrize(
    ("speaker", "state", "volume", "level"),
    [
        ("kitchen", "playing", 40, 45),
        ("kitchen", "paused", 40, 35),
        ("den", "idle", 0, 5),
        ("den", "playing", 98, 100),
        ("den", "playing", 100, 95),
        ("kitchen", "playing", 3, 0),
    ],
)
def test_exact_call(speaker: str, state: str, volume: int, level: int) -> None:
    relay, send = make(at(volume, state), speaker)
    assert relay.request(f"{speaker}.volume", {"from": volume, "level": level}, "c1") == "accepted"
    assert send.calls == [
        {
            "entity_id": ENTITIES[speaker],
            "service": "volume_set",
            "data": {"volume_level": level / 100},
        }
    ]
    assert relay.pending(speaker) == level


@pytest.mark.parametrize(
    ("reading", "action", "args"),
    [
        (PLAYING, "kitchen.volume", {"from": 40, "level": 40}),  # no change
        (PLAYING, "kitchen.volume", {"from": 40, "level": 50}),  # stale or double step
        (PLAYING, "kitchen.volume", {"from": 40, "level": 41}),
        (PLAYING, "kitchen.volume", {"from": 40, "level": 45.0}),
        (PLAYING, "kitchen.volume", {"from": 40, "level": "45"}),
        (PLAYING, "kitchen.volume", {"from": 40, "level": True}),
        (at(1), "kitchen.volume", {"from": 1, "level": True}),  # True == 1 is still a bool
        (PLAYING, "kitchen.volume", {"from": 40, "level": 45, "extra": 1}),
        (PLAYING, "kitchen.volume", {"volume": 45}),
        (PLAYING, "kitchen.volume", {"level": 45}),
        (PLAYING, "kitchen.volume", {"from": 40.0, "level": 45}),
        (at(0), "kitchen.volume", {"from": False, "level": 5}),
        (at(45), "kitchen.volume", {"from": 35, "level": 40}),  # stale up would now turn down
        (PLAYING, "kitchen.volume", {}),
        (PLAYING, "kitchen.volume", None),
        (PLAYING, "kitchen.volume", [45]),
        (at(100), "kitchen.volume", {"from": 100, "level": 105}),
        (at(0), "kitchen.volume", {"from": 0, "level": -5}),
        (at(98), "kitchen.volume", {"from": 98, "level": 103}),
        (at(40, "buffering"), "kitchen.volume", {"from": 40, "level": 45}),
        (PLAYING, "den.volume", {"from": 40, "level": 45}),  # den never observed
        (PLAYING, "attic.volume", {"from": 40, "level": 45}),
        (PLAYING, "kitchen.mute", {"from": 40, "level": 45}),
        (PLAYING, "", {"from": 40, "level": 45}),
    ],
)
def test_rejected_requests_send_nothing(
    reading: dict[str, object], action: str, args: object
) -> None:
    relay, send = make(reading)
    assert relay.request(action, args, "c1") == "rejected"
    assert send.calls == []
    assert relay.pending("kitchen") is None
    # The context was not consumed by a rejection.
    relay.observe("kitchen", dict(PLAYING))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"


@pytest.mark.parametrize("action", [1, None, ("kitchen", "volume")])
def test_non_string_action_id_is_rejected(action: object) -> None:
    relay, send = make()
    assert relay.request(action, {"from": 40, "level": 45}, "c1") == "rejected"  # type: ignore[arg-type]
    assert send.calls == []


@pytest.mark.parametrize("context", ["", None, 7, "has space", "x" * 65, "ü", "a/b"])
def test_bad_context_is_rejected(context: object) -> None:
    relay, send = make()
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, context) == "rejected"  # type: ignore[arg-type]
    assert send.calls == []


def test_context_cannot_be_reused_on_any_speaker() -> None:
    relay, send = make()
    relay.observe("den", dict(PLAYING))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.request("den.volume", {"from": 40, "level": 45}, "c1") == "rejected"
    assert relay.observe("kitchen", at(45), "c1") == "confirmed"
    assert relay.request("kitchen.volume", {"from": 45, "level": 50}, "c1") == "rejected"
    assert len(send.calls) == 1


def test_second_request_while_pending_is_rejected_other_speaker_proceeds() -> None:
    relay, send = make()
    relay.observe("den", at(20, "paused"))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.request("kitchen.volume", {"from": 40, "level": 35}, "c2") == "rejected"
    assert relay.request("den.volume", {"from": 20, "level": 15}, "c3") == "accepted"
    assert [c["entity_id"] for c in send.calls] == [ENTITIES["kitchen"], ENTITIES["den"]]


def test_confirm_moves_baseline_and_old_step_goes_stale() -> None:
    relay, _ = make()
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.observe("kitchen", at(45, "paused"), "c1") == "confirmed"
    assert relay.pending("kitchen") is None
    assert relay.request("kitchen.volume", {"from": 40, "level": 35}, "c2") == "rejected"  # stale
    assert relay.request("kitchen.volume", {"from": 45, "level": 50}, "c2") == "accepted"


@pytest.mark.parametrize("result", [PLAYING, at(50), at(44), at(46, "idle")])
def test_wrong_volume_with_context_is_error(result: dict[str, object]) -> None:
    relay, _ = make()
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.observe("kitchen", dict(result), "c1") == "error"
    assert relay.pending("kitchen") is None


def test_unrelated_context_speaker_or_buffering_neither_confirms_nor_fails() -> None:
    relay, send = make()
    relay.observe("den", dict(PLAYING))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.observe("kitchen", at(45)) is None  # no context
    assert relay.observe("kitchen", at(45), "other") is None
    assert relay.observe("kitchen", at(10), "other") is None
    assert relay.observe("den", at(45), "c1") is None  # right context, wrong speaker
    assert relay.observe("attic", at(45), "c1") is None
    assert relay.observe(1, at(45), "c1") is None  # type: ignore[arg-type]
    assert relay.observe("kitchen", at(45, "buffering"), "c1") is None
    assert relay.pending("kitchen") == 45
    assert relay.observe("kitchen", at(45), "c1") == "confirmed"
    assert len(send.calls) == 1


def test_buffering_blocks_requests_until_settled() -> None:
    relay, send = make()
    relay.observe("kitchen", at(40, "buffering"))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "rejected"
    relay.observe("kitchen", at(40, "idle"))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert len(send.calls) == 1


@pytest.mark.parametrize(
    "reading",
    [
        None,
        {},
        "playing",
        {"state": "playing"},  # absent volume
        {"volume": 40},
        {"state": "playing", "volume": None},
        {"state": "playing", "volume": 40.0},
        {"state": "playing", "volume": 0.4},
        {"state": "playing", "volume": "40"},
        {"state": "playing", "volume": True},
        {"state": "playing", "volume": -1},
        {"state": "playing", "volume": 101},
        {"state": "playing", "volume": float("nan")},
        {"state": "off", "volume": 40},
        {"state": "PLAYING", "volume": 40},
        {"state": None, "volume": 40},
        {"state": "playing", "volume": 40, "muted": False},
    ],
)
def test_invalid_reading_blocks_requests_and_fails_pending(reading: object) -> None:
    assert parse_reading(reading) is None
    relay, send = make()
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.observe("kitchen", reading, "other") == "error"
    assert relay.pending("kitchen") is None
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c2") == "rejected"
    assert relay.observe("kitchen", dict(PLAYING)) is None
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c2") == "accepted"
    assert len(send.calls) == 2


def test_expire_needs_matching_speaker_and_context() -> None:
    relay, _ = make()
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert relay.expire("den", "c1") is None
    assert relay.expire("kitchen", "c2") is None
    assert relay.expire("kitchen", "") is None
    assert relay.expire("attic", "c1") is None
    assert relay.pending("kitchen") == 45
    assert relay.expire("kitchen", "c1") == "error"
    assert relay.expire("kitchen", "c1") is None
    # A late correlated observation after expiry resolves nothing.
    assert relay.observe("kitchen", at(45), "c1") is None


@pytest.mark.parametrize("failure", [RuntimeError("boom"), TimeoutError("slow")])
def test_send_failure_is_error_and_spends_context(failure: Exception) -> None:
    relay, send = make()
    send.fail = failure
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "error"
    assert relay.pending("kitchen") is None
    send.fail = None
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "rejected"
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c2") == "accepted"


@pytest.mark.parametrize("late_error", [False, True])
def test_reentrant_observation_can_confirm_before_accepted(late_error: bool) -> None:
    relay: VolumeRelay
    outcomes: list[object] = []

    def send(_: dict[str, object]) -> None:
        outcomes.append(relay.observe("kitchen", at(45), "c1"))
        if late_error:
            raise RuntimeError("transport failed after resolution")

    relay = VolumeRelay(send)
    relay.observe("kitchen", dict(PLAYING))
    assert relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1") == "accepted"
    assert outcomes == ["confirmed"]
    assert relay.pending("kitchen") is None


def test_each_call_is_a_fresh_dict() -> None:
    relay, send = make()
    relay.observe("den", dict(PLAYING))
    relay.request("kitchen.volume", {"from": 40, "level": 45}, "c1")
    relay.request("den.volume", {"from": 40, "level": 45}, "c2")
    assert send.calls[0] is not send.calls[1]
    assert send.calls[0]["data"] is not send.calls[1]["data"]
    assert send.calls[0]["data"] == send.calls[1]["data"] == {"volume_level": 0.45}
