"""Kitchen timer relay state machine against a synthetic send (OP1207).

Disconnected: no gateway, HA, device, network or real data. Each test forges the
observations, so what confirms is explicit. ``confirmed`` here proves only the
state machine, never an HA outcome.
"""

from __future__ import annotations

import json

import pytest

from tests.timer_relay import ACTION_IDS, MAX_SECONDS, TimerRelay

RUN = {"episode": "run1"}


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.fail = False

    def __call__(self, data: dict[str, str]) -> None:
        if self.fail:
            raise RuntimeError("synthetic relay failure")
        self.calls.append(data)


def make(
    state: str = "active", slot: int = 1, seconds: int = 300
) -> tuple[TimerRelay, Recorder]:
    send = Recorder()
    relay = TimerRelay(send)
    assert relay.observe(slot, state, "run1", seconds) is None
    return relay, send


def test_action_ids_are_fixed() -> None:
    assert ACTION_IDS == {
        f"timer{n}.{c}" for n in (1, 2, 3) for c in ("add", "cancel", "stop")
    }


@pytest.mark.parametrize(
    ("action", "state", "expected"),
    [
        ("add", "active", '{"slot":2,"seconds":60}'),
        ("add", "paused", '{"slot":2,"seconds":60}'),
        ("cancel", "active", '{"slot":2}'),
        ("cancel", "paused", '{"slot":2}'),
        ("stop", "ringing", '{"slot":2}'),
    ],
)
def test_exact_card_payload(action: str, state: str, expected: str) -> None:
    relay, send = make(state, slot=2)
    assert relay.request(f"timer2.{action}", RUN) == "accepted"
    assert send.calls == [{"command": action, "payload": expected}]
    parsed = json.loads(send.calls[0]["payload"])
    assert parsed == ({"slot": 2, "seconds": 60} if action == "add" else {"slot": 2})
    assert relay.pending(2) == action


@pytest.mark.parametrize(
    ("action", "state"),
    [
        ("add", "idle"),
        ("cancel", "idle"),
        ("stop", "idle"),
        ("stop", "active"),
        ("stop", "paused"),
        ("add", "ringing"),
        ("cancel", "ringing"),
    ],
)
def test_state_refuses_action(action: str, state: str) -> None:
    relay, send = make(state)
    assert relay.request(f"timer1.{action}", RUN) == "rejected"
    assert send.calls == [] and relay.pending(1) is None


def test_absent_and_invalid_slot_state_refuse() -> None:
    send = Recorder()
    relay = TimerRelay(send)
    assert relay.request("timer1.add", RUN) == "rejected"  # never observed
    for bad in [
        ("unavailable", "run1", 60),
        ("active", "", 60),
        ("active", "run1", -1),
        ("active", "run1", True),
    ]:
        state, episode, seconds = bad
        assert relay.observe(1, state, episode, seconds) is None
        assert relay.request("timer1.add", RUN) == "rejected"
    assert send.calls == []


@pytest.mark.parametrize(
    ("action_id", "args"),
    [
        ("timer4.add", RUN),
        ("timer0.add", RUN),
        ("timer1.pause", RUN),
        ("timer1", RUN),
        ("light.kitchen", RUN),
        ("timer1.add", {}),
        ("timer1.add", None),
        ("timer1.add", ["run1"]),
        ("timer1.add", {"episode": "run1", "seconds": 120}),
        ("timer1.add", {"episode": "run1", "slot": 2}),
        ("timer1.add", {"episode": 1}),
        ("timer1.add", {"episode": ""}),
        ("timer1.add", {"episode": "x" * 33}),
        ("timer1.add", {"episode": "run 1"}),
    ],
)
def test_bad_id_or_args_rejected(action_id: str, args: object) -> None:
    relay, send = make()
    assert relay.request(action_id, args) == "rejected"
    assert send.calls == []


def test_stale_episode_rejected() -> None:
    relay, send = make()
    assert relay.request("timer1.add", {"episode": "run0"}) == "rejected"
    relay.observe(1, "active", "run2", 300)
    assert relay.request("timer1.cancel", RUN) == "rejected"
    assert relay.request("timer1.cancel", {"episode": "run2"}) == "accepted"
    assert send.calls == [{"command": "cancel", "payload": '{"slot":1}'}]


def test_second_action_in_same_slot_rejected_other_slot_free() -> None:
    relay, send = make()
    relay.observe(3, "ringing", "run9", 120)
    assert relay.request("timer1.add", RUN) == "accepted"
    assert relay.request("timer1.add", RUN) == "rejected"
    assert relay.request("timer1.cancel", RUN) == "rejected"
    assert relay.request("timer3.stop", {"episode": "run9"}) == "accepted"
    assert len(send.calls) == 2


def test_add_confirms_only_on_observed_plus_sixty() -> None:
    relay, _ = make(seconds=300)
    assert relay.request("timer1.add", RUN) == "accepted"
    assert relay.observe(1, "active", "run1", 300) is None  # receipt is not an outcome
    assert relay.observe(1, "paused", "run1", 330) is None
    assert relay.observe(1, "active", "run1", 360) == "confirmed"
    assert relay.pending(1) is None
    assert relay.request("timer1.add", RUN) == "accepted"  # baseline is now 360
    assert relay.observe(1, "active", "run1", 360) is None
    assert relay.observe(1, "paused", "run1", 420) == "confirmed"


@pytest.mark.parametrize("command", ["cancel", "stop"])
def test_cancel_and_stop_confirm_on_idle_same_episode(command: str) -> None:
    relay, _ = make("ringing" if command == "stop" else "active")
    assert relay.request(f"timer1.{command}", RUN) == "accepted"
    still = "ringing" if command == "stop" else "paused"
    assert relay.observe(1, still, "run1", 300) is None
    assert relay.observe(1, "idle", "run1", 300) == "confirmed"
    assert relay.request(f"timer1.{command}", RUN) == "rejected"  # idle now


def test_wrong_slot_observation_does_not_settle() -> None:
    relay, _ = make()
    relay.observe(2, "active", "run1", 300)
    assert relay.request("timer1.cancel", RUN) == "accepted"
    assert relay.observe(2, "idle", "run1", 300) is None
    assert relay.observe(4, "idle", "run1", 300) is None
    assert relay.observe(0, "idle", "run1", 300) is None
    assert relay.pending(1) == "cancel"
    assert relay.observe(1, "idle", "run1", 300) == "confirmed"


@pytest.mark.parametrize(
    ("command", "state", "observed"),
    [
        ("add", "active", ("active", "run2", 360)),  # new episode
        ("add", "active", ("idle", "run1", 360)),
        ("add", "active", ("ringing", "run1", 300)),
        ("cancel", "active", ("ringing", "run1", 300)),
        ("cancel", "active", ("idle", "run2", 300)),  # new episode
        ("stop", "ringing", ("active", "run1", 300)),
        ("stop", "ringing", ("idle", "run2", 300)),  # new episode
        ("add", "active", ("unavailable", "run1", 360)),
        ("cancel", "active", ("idle", "run1", -5)),
    ],
)
def test_contradicting_observation_errors(
    command: str, state: str, observed: tuple[str, str, int]
) -> None:
    relay, _ = make(state)
    assert relay.request(f"timer1.{command}", RUN) == "accepted"
    assert relay.observe(1, *observed) == "error"
    assert relay.pending(1) is None


def test_new_episode_after_terminal_accepts_again() -> None:
    relay, send = make()
    assert relay.request("timer1.add", RUN) == "accepted"
    assert relay.observe(1, "active", "run2", 600) == "error"
    assert relay.request("timer1.add", RUN) == "rejected"
    assert relay.request("timer1.add", {"episode": "run2"}) == "accepted"
    assert relay.observe(1, "active", "run2", 660) == "confirmed"
    assert len(send.calls) == 2


def test_send_failure_is_error_and_leaves_nothing_pending() -> None:
    relay, send = make()
    send.fail = True
    assert relay.request("timer1.add", RUN) == "error"
    assert relay.pending(1) is None
    send.fail = False
    assert relay.request("timer1.add", RUN) == "accepted"


def test_expire_errors_pending_only() -> None:
    relay, _ = make()
    assert relay.expire(1) is None
    assert relay.request("timer1.add", RUN) == "accepted"
    assert relay.expire(2) is None
    assert relay.pending(True) is None
    assert relay.expire(True) is None  # bool must not alias slot 1
    assert relay.expire(1) == "error"
    assert relay.expire(1) is None
    # A late outcome is not claimed.
    assert relay.observe(1, "active", "run1", 360) is None
    assert relay.request("timer1.cancel", RUN) == "accepted"


def test_reentrant_observation_from_send() -> None:
    outcomes: list[object] = []

    def send(data: dict[str, str]) -> None:
        outcomes.append(relay.observe(1, "idle", "run1", 300))

    relay = TimerRelay(send)
    relay.observe(1, "active", "run1", 300)
    assert relay.request("timer1.cancel", RUN) == "accepted"
    assert outcomes == ["confirmed"] and relay.pending(1) is None


def test_add_waits_for_pause_restoration() -> None:
    relay, send = make("paused")
    assert relay.request("timer1.add", RUN) == "accepted"
    # The script starts the timer, adjusts remaining time, then pauses it.
    assert relay.observe(1, "active", "run1", 360) is None
    assert relay.observe(1, "active", "run1", 360) is None
    assert relay.pending(1) == "add"
    assert relay.observe(1, "paused", "run1", 360) == "confirmed"
    assert len(send.calls) == 1


def test_add_requires_a_representable_duration() -> None:
    relay, send = make(seconds=MAX_SECONDS - 59)
    assert relay.request("timer1.add", RUN) == "rejected"
    assert send.calls == []
    assert relay.observe(1, "active", "run1", MAX_SECONDS - 60) is None
    assert relay.request("timer1.add", RUN) == "accepted"
    assert relay.observe(1, "active", "run1", MAX_SECONDS) == "confirmed"
