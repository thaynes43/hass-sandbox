"""Two-zone climate relay state machine against a synthetic send (OP1222).

Disconnected: no gateway, HA, device, network or real data. Entities are
synthetic and each test forges the observations and contexts, so what confirms is
explicit. ``confirmed`` here proves only the state machine, never an HA outcome.
"""

from __future__ import annotations

import pytest

from tests.climate_relay import ACTION_IDS, ENTITIES, ClimateRelay, parse_reading

HEAT = {"mode": "heat", "current": 68, "target": 70}
COOL = {"mode": "cool", "current": 76, "target": 74}
AUTO = {"mode": "auto", "current": 70, "low": 66, "high": 74}
OFF = {"mode": "off", "current": 65}


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail = False

    def __call__(self, call: dict[str, object]) -> None:
        if self.fail:
            raise RuntimeError("synthetic relay failure")
        self.calls.append(call)


def make(
    reading: dict[str, object] | None = None, zone: int = 1
) -> tuple[ClimateRelay, Recorder]:
    send = Recorder()
    relay = ClimateRelay(send)
    assert relay.observe(zone, dict(reading or HEAT)) is None
    return relay, send


def call(zone: int, service: str, data: dict[str, object]) -> dict[str, object]:
    return {"entity_id": ENTITIES[zone], "service": service, "data": data}


def test_fixed_ids_and_entities() -> None:
    assert ACTION_IDS == {"zone1.mode", "zone1.set", "zone2.mode", "zone2.set"}
    assert ENTITIES == {1: "climate.synthetic_zone1", 2: "climate.synthetic_zone2"}


@pytest.mark.parametrize(
    ("reading", "args", "service", "data"),
    [
        (HEAT, {"mode": "cool"}, "set_hvac_mode", {"hvac_mode": "cool"}),
        (OFF, {"mode": "auto"}, "set_hvac_mode", {"hvac_mode": "auto"}),
        (AUTO, {"mode": "off"}, "set_hvac_mode", {"hvac_mode": "off"}),
        (COOL, {"mode": "heat"}, "set_hvac_mode", {"hvac_mode": "heat"}),
    ],
)
def test_exact_mode_call(
    reading: dict[str, object],
    args: dict[str, object],
    service: str,
    data: dict[str, object],
) -> None:
    relay, send = make(reading, zone=2)
    assert relay.request("zone2.mode", args, "c1") == "accepted"
    assert send.calls == [call(2, service, data)]
    assert relay.pending(2) == "mode"
    assert relay.pending(1) is None


@pytest.mark.parametrize(
    ("reading", "args", "data"),
    [
        (HEAT, {"target": 71}, {"temperature": 71}),
        (HEAT, {"target": 69}, {"temperature": 69}),
        (COOL, {"target": 75}, {"temperature": 75}),
        (
            AUTO,
            {"low": 65, "high": 74},
            {"target_temp_low": 65, "target_temp_high": 74},
        ),
        (
            AUTO,
            {"low": 67, "high": 74},
            {"target_temp_low": 67, "target_temp_high": 74},
        ),
        (
            AUTO,
            {"low": 66, "high": 75},
            {"target_temp_low": 66, "target_temp_high": 75},
        ),
        (
            AUTO,
            {"low": 66, "high": 73},
            {"target_temp_low": 66, "target_temp_high": 73},
        ),
    ],
)
def test_exact_set_call(
    reading: dict[str, object], args: dict[str, object], data: dict[str, object]
) -> None:
    relay, send = make(reading)
    assert relay.request("zone1.set", args, "c1") == "accepted"
    assert send.calls == [call(1, "set_temperature", data)]


@pytest.mark.parametrize(
    ("reading", "action", "args"),
    [
        (HEAT, "zone1.mode", {"mode": "heat"}),  # no change
        (HEAT, "zone1.mode", {"mode": "dry"}),
        (HEAT, "zone1.mode", {"mode": "HEAT"}),
        (HEAT, "zone1.mode", {"mode": 1}),
        (HEAT, "zone1.mode", {"mode": "cool", "extra": 1}),
        (HEAT, "zone1.mode", {}),
        (HEAT, "zone1.mode", None),
        (HEAT, "zone1.mode", ["mode", "cool"]),
        (HEAT, "zone1.set", {"target": 70}),  # no change
        (HEAT, "zone1.set", {"target": 72}),  # step 2
        (HEAT, "zone1.set", {"target": 71.0}),
        (HEAT, "zone1.set", {"target": "71"}),
        (HEAT, "zone1.set", {"target": True}),
        (HEAT, "zone1.set", {"low": 69, "high": 72}),
        (HEAT, "zone1.set", {"target": 71, "mode": "heat"}),
        ({"mode": "heat", "current": 60, "target": 85}, "zone1.set", {"target": 86}),
        ({"mode": "cool", "current": 60, "target": 55}, "zone1.set", {"target": 54}),
        (OFF, "zone1.set", {"target": 70}),
        (OFF, "zone1.set", {"low": 66, "high": 74}),
        (AUTO, "zone1.set", {"low": 66, "high": 74}),  # no change
        (AUTO, "zone1.set", {"low": 67, "high": 75}),  # both move
        (AUTO, "zone1.set", {"low": 64, "high": 74}),  # step 2
        (AUTO, "zone1.set", {"low": 66}),  # incomplete range
        (AUTO, "zone1.set", {"high": 75}),
        (AUTO, "zone1.set", {"target": 70}),
        (AUTO, "zone1.set", {"low": 66, "high": 74.0}),
        (AUTO, "zone1.set", {"low": False, "high": 74}),
        (
            {"mode": "auto", "current": 70, "low": 70, "high": 72},
            "zone1.set",
            {"low": 71, "high": 72},
        ),
        (
            {"mode": "auto", "current": 70, "low": 70, "high": 72},
            "zone1.set",
            {"low": 70, "high": 71},
        ),
        (
            {"mode": "auto", "current": 70, "low": 55, "high": 60},
            "zone1.set",
            {"low": 54, "high": 60},
        ),
        (
            {"mode": "auto", "current": 70, "low": 80, "high": 85},
            "zone1.set",
            {"low": 80, "high": 86},
        ),
        (HEAT, "zone2.mode", {"mode": "cool"}),  # zone 2 never observed
        (HEAT, "zone3.mode", {"mode": "cool"}),
        (HEAT, "zone1.heat", {"mode": "cool"}),
        (HEAT, "", {"mode": "cool"}),
    ],
)
def test_rejected_requests_send_nothing(
    reading: dict[str, object], action: str, args: object
) -> None:
    relay, send = make(reading)
    assert relay.request(action, args, "c1") == "rejected"
    assert send.calls == []
    assert relay.pending(1) is None
    # The context was not consumed by a rejection.
    assert (
        relay.request(
            "zone1.mode", {"mode": "off" if reading["mode"] != "off" else "heat"}, "c1"
        )
        == "accepted"
    )


def test_non_string_action_id_is_rejected() -> None:
    relay, send = make()
    assert relay.request(1, {"mode": "cool"}, "c1") == "rejected"  # type: ignore[arg-type]
    assert send.calls == []


@pytest.mark.parametrize("context", ["", None, 7, "has space", "x" * 65, "ü", "a/b"])
def test_bad_context_is_rejected(context: object) -> None:
    relay, send = make()
    assert relay.request("zone1.mode", {"mode": "cool"}, context) == "rejected"  # type: ignore[arg-type]
    assert send.calls == []


def test_context_cannot_be_reused_in_any_zone() -> None:
    relay, send = make()
    relay.observe(2, dict(COOL))
    assert relay.request("zone1.mode", {"mode": "cool"}, "c1") == "accepted"
    assert relay.request("zone2.mode", {"mode": "heat"}, "c1") == "rejected"
    assert relay.observe(1, {**HEAT, "mode": "cool"}, "c1") == "confirmed"
    assert relay.request("zone1.mode", {"mode": "heat"}, "c1") == "rejected"
    assert len(send.calls) == 1


def test_duplicate_pending_in_a_zone_is_rejected_but_other_zone_proceeds() -> None:
    relay, send = make()
    relay.observe(2, dict(AUTO))
    assert relay.request("zone1.set", {"target": 71}, "c1") == "accepted"
    assert relay.request("zone1.set", {"target": 69}, "c2") == "rejected"
    assert relay.request("zone1.mode", {"mode": "off"}, "c3") == "rejected"
    assert relay.request("zone2.set", {"low": 67, "high": 74}, "c4") == "accepted"
    assert [c["entity_id"] for c in send.calls] == [ENTITIES[1], ENTITIES[2]]


def test_mode_confirms_on_matching_zone_and_context() -> None:
    relay, _ = make()
    assert relay.request("zone1.mode", {"mode": "auto"}, "c1") == "accepted"
    assert relay.observe(1, dict(AUTO), "c1") == "confirmed"
    assert relay.pending(1) is None
    # The confirmed reading is the new baseline.
    assert relay.request("zone1.set", {"low": 65, "high": 74}, "c2") == "accepted"


@pytest.mark.parametrize(
    ("reading", "args", "result"),
    [
        (HEAT, {"target": 71}, {**HEAT, "target": 71, "current": 69}),
        (COOL, {"target": 73}, {**COOL, "target": 73}),
        (AUTO, {"low": 66, "high": 75}, {**AUTO, "high": 75}),
    ],
)
def test_set_confirms_on_expected_result(
    reading: dict[str, object], args: dict[str, object], result: dict[str, object]
) -> None:
    relay, _ = make(reading)
    assert relay.request("zone1.set", args, "c1") == "accepted"
    assert relay.observe(1, result, "c1") == "confirmed"
    assert relay.pending(1) is None


@pytest.mark.parametrize(
    ("reading", "action", "args", "result"),
    [
        (HEAT, "zone1.mode", {"mode": "cool"}, HEAT),
        (HEAT, "zone1.mode", {"mode": "cool"}, OFF),
        (HEAT, "zone1.set", {"target": 71}, HEAT),
        (HEAT, "zone1.set", {"target": 71}, {**HEAT, "target": 72}),
        (HEAT, "zone1.set", {"target": 71}, {**COOL, "target": 71}),
        (AUTO, "zone1.set", {"low": 67, "high": 74}, {**AUTO, "low": 67, "high": 75}),
        (AUTO, "zone1.set", {"low": 67, "high": 74}, AUTO),
    ],
)
def test_wrong_result_with_context_is_error(
    reading: dict[str, object],
    action: str,
    args: dict[str, object],
    result: dict[str, object],
) -> None:
    relay, _ = make(reading)
    assert relay.request(action, args, "c1") == "accepted"
    assert relay.observe(1, dict(result), "c1") == "error"
    assert relay.pending(1) is None


def test_unrelated_context_or_zone_neither_confirms_nor_fails() -> None:
    relay, _ = make()
    relay.observe(2, dict(HEAT))
    assert relay.request("zone1.set", {"target": 71}, "c1") == "accepted"
    target = {**HEAT, "target": 71}
    assert relay.observe(1, target) is None  # no context
    assert relay.observe(1, target, "other") is None
    assert relay.observe(1, dict(COOL), "other") is None
    assert relay.observe(2, target, "c1") is None  # right context, wrong zone
    assert relay.observe(3, target, "c1") is None
    assert relay.pending(1) == "set"
    assert relay.observe(1, target, "c1") == "confirmed"


@pytest.mark.parametrize(
    "reading",
    [
        None,
        {},
        "heat",
        {"mode": "heat", "current": 68},  # missing target
        {"mode": "heat", "current": 68, "target": 70, "low": 66},
        {"mode": "auto", "current": 70, "low": 66},  # incomplete range
        {"mode": "auto", "current": 70, "low": 70, "high": 71},  # gap
        {"mode": "auto", "current": 70, "low": 74, "high": 66},
        {"mode": "off", "current": 65, "target": 70},
        {"mode": "dry", "current": 65},
        {"mode": "heat", "current": 68, "target": 86},
        {"mode": "heat", "current": 68, "target": 54},
        {"mode": "heat", "current": 68, "target": 70.5},
        {"mode": "heat", "current": True, "target": 70},
        {"mode": "heat", "current": 141, "target": 70},
        {**HEAT, "current": -41},
        {**HEAT, "current": float("nan")},
        {**HEAT, "current": float("inf")},
        {**HEAT, "extra": 0},
        {"mode": "heat", "current": "68", "target": 70},
        {"current": 68, "target": 70},
    ],
)
def test_invalid_reading_disables_commands_and_fails_pending(reading: object) -> None:
    assert parse_reading(reading) is None
    relay, send = make()
    assert relay.request("zone1.set", {"target": 71}, "c1") == "accepted"
    assert relay.observe(1, reading, "other") == "error"
    assert relay.pending(1) is None
    assert relay.request("zone1.mode", {"mode": "cool"}, "c2") == "rejected"
    assert relay.observe(1, dict(HEAT)) is None
    assert relay.request("zone1.mode", {"mode": "cool"}, "c2") == "accepted"
    assert len(send.calls) == 2


def test_expire_needs_matching_zone_and_context() -> None:
    relay, _ = make()
    assert relay.request("zone1.mode", {"mode": "cool"}, "c1") == "accepted"
    assert relay.expire(2, "c1") is None
    assert relay.expire(1, "c2") is None
    assert relay.expire(1, "") is None
    assert relay.expire(3, "c1") is None
    assert relay.pending(1) == "mode"
    assert relay.expire(1, "c1") == "error"
    assert relay.expire(1, "c1") is None
    # A late correlated observation after expiry resolves nothing.
    assert relay.observe(1, {**HEAT, "mode": "cool"}, "c1") is None


def test_send_failure_is_error_and_clears_pending() -> None:
    relay, send = make()
    send.fail = True
    assert relay.request("zone1.mode", {"mode": "cool"}, "c1") == "error"
    assert relay.pending(1) is None
    send.fail = False
    assert relay.request("zone1.mode", {"mode": "cool"}, "c1") == "rejected"  # spent
    assert relay.request("zone1.mode", {"mode": "cool"}, "c2") == "accepted"


@pytest.mark.parametrize("late_error", [False, True])
def test_reentrant_observation_can_confirm_before_accepted(late_error: bool) -> None:
    relay: ClimateRelay
    outcomes: list[object] = []

    def send(c: dict[str, object]) -> None:
        outcomes.append(relay.observe(1, {**HEAT, "mode": "cool"}, "c1"))
        if late_error:
            raise RuntimeError("transport failed after resolution")

    relay = ClimateRelay(send)
    relay.observe(1, dict(HEAT))
    assert relay.request("zone1.mode", {"mode": "cool"}, "c1") == "accepted"
    assert outcomes == ["confirmed"]
    assert relay.pending(1) is None


def test_each_call_is_a_fresh_dict() -> None:
    relay, send = make()
    relay.observe(2, dict(HEAT))
    relay.request("zone1.set", {"target": 71}, "c1")
    relay.request("zone2.set", {"target": 71}, "c2")
    assert send.calls[0] is not send.calls[1]
    assert send.calls[0]["data"] is not send.calls[1]["data"]
    assert send.calls[0]["data"] == send.calls[1]["data"] == {"temperature": 71}


def test_fractional_current_does_not_change_the_target_step() -> None:
    relay = ClimateRelay(lambda _: None)
    assert relay.observe(1, {**HEAT, "current": 66.4}) is None
    assert relay.request("zone1.set", {"target": 71}, "c1") == "accepted"
    assert relay.observe(1, {**HEAT, "current": 66.5, "target": 71}, "c1") == "confirmed"
