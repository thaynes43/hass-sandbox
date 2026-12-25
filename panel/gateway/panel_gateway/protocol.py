"""Panel wire protocol v1: strict parsing of client messages, server message builders."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
SCHEMA_VERSION = 1

# WebSocket close codes the gateway uses.
CLOSE_BAD_MESSAGE = 4400
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_UNSUPPORTED = 4406
CLOSE_TIMEOUT = 4408
CLOSE_RATE = 4429
CLOSE_TOO_BIG = 1009
CLOSE_BUSY = 1013

_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
# As ``buildVersion`` in the client's vite.config.ts makes it, in every kind of build. It goes to the log, so no other word may.
# A view request names no more unfinished commands than this.
MAX_GIVEN = 32
_BUILD = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(\+[0-9a-f]{12})?")
_VIEW = re.compile(r"^[a-z0-9][a-z0-9/_-]{0,63}$")

TELEMETRY_FIELDS: dict[str, tuple[float, float]] = {
    "tapMs": (0, 60_000),
    "longTaskMs": (0, 60_000),
    "longTaskCount": (0, 10_000),
    "heapBytes": (0, 8 * 1024**3),
    "reconnectCount": (0, 10_000),
    "reconnectMs": (0, 600_000),
}


class ProtocolError(Exception):
    def __init__(self, reason: str, code: int = CLOSE_BAD_MESSAGE, request_id: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.request_id = request_id


@dataclass(frozen=True)
class Hello:
    version: int
    view_id: str
    request_id: str
    build: str | None = None  # the client's own version, for the log only. A client from before this field has none.


@dataclass(frozen=True)
class View:
    view_id: str
    request_id: str
    # Commands of cards that the display has begun on the view it leaves, and that have not ended.
    given: frozenset[int] = frozenset()


@dataclass(frozen=True)
class HeartbeatEcho:
    probe_id: str


@dataclass(frozen=True)
class Command:
    request_id: str
    epoch: int
    action_id: str
    args: Any
    heard: float | None = None  # ms since the display read our last heartbeat or snapshot. An older client has none.


@dataclass(frozen=True)
class Telemetry:
    metrics: dict[str, float]


ClientMessage = Hello | View | HeartbeatEcho | Command | Telemetry


def _no_dupes(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ProtocolError("duplicate_key")
        out[k] = v
    return out


def _reject_constant(_: str) -> Any:
    raise ProtocolError("non_finite")


def is_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.match(value))


def _is_pos_int(value: object) -> bool:
    return type(value) is int and value >= 1


def _keys(msg: dict[str, Any], keys: set[str], request_id: str | None = None) -> None:
    if set(msg) != keys:
        raise ProtocolError("fields", request_id=request_id)


def parse(text: str, max_bytes: int) -> ClientMessage:
    if len(text) > max_bytes or len(text.encode()) > max_bytes:
        raise ProtocolError("too_big", CLOSE_TOO_BIG)
    try:
        msg = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_reject_constant)
    except ValueError:
        raise ProtocolError("json") from None
    if not isinstance(msg, dict):
        raise ProtocolError("not_object")
    kind = msg.get("type")
    if kind == "hello":
        build = msg.pop("build", "")
        _keys(msg, {"type", "version", "viewId", "requestId"})
        if type(msg["version"]) is not int or not is_id(msg["requestId"]) or not isinstance(msg["viewId"], str):
            raise ProtocolError("hello_fields")
        # It goes into a log line, so nothing but a version may be in it.
        if build != "" and not (isinstance(build, str) and _BUILD.fullmatch(build)):
            raise ProtocolError("hello_fields")
        if msg["version"] != PROTOCOL_VERSION:
            raise ProtocolError("version", CLOSE_UNSUPPORTED)
        return Hello(msg["version"], msg["viewId"], msg["requestId"], build or None)
    if kind == "view":
        given = msg.pop("given", [])
        _keys(msg, {"type", "viewId", "requestId"})
        if not is_id(msg["requestId"]) or not isinstance(msg["viewId"], str):
            raise ProtocolError("view_fields")
        if not isinstance(given, list) or len(given) > MAX_GIVEN or not all(_is_pos_int(number) for number in given):
            raise ProtocolError("view_fields")
        return View(msg["viewId"], msg["requestId"], frozenset(given))
    if kind == "heartbeat":
        _keys(msg, {"type", "id", "available"})
        if not is_id(msg["id"]) or type(msg["available"]) is not bool:
            raise ProtocolError("heartbeat_fields")
        return HeartbeatEcho(msg["id"])
    if kind == "command":
        rid = msg.get("requestId")
        if not is_id(rid):
            raise ProtocolError("command_request_id")
        assert isinstance(rid, str)
        heard = msg.pop("heard", None)
        _keys(msg, {"type", "requestId", "epoch", "actionId", "args"}, rid)
        if not _is_pos_int(msg["epoch"]) or not is_id(msg["actionId"]) or not isinstance(msg["args"], dict):
            raise ProtocolError("command_fields", request_id=rid)
        if heard is not None and (type(heard) not in (int, float) or not 0 <= heard <= 60_000):
            raise ProtocolError("command_fields", request_id=rid)
        return Command(rid, msg["epoch"], msg["actionId"], msg["args"], heard)
    if kind == "telemetry":
        _keys(msg, {"type", "metrics"})
        return Telemetry(parse_metrics(msg["metrics"]))
    raise ProtocolError("type")


class TelemetryError(ProtocolError):
    pass


def parse_metrics(metrics: object) -> dict[str, float]:
    if not isinstance(metrics, dict) or not metrics:
        raise TelemetryError("telemetry_shape")
    out: dict[str, float] = {}
    for name, value in metrics.items():
        bounds = TELEMETRY_FIELDS.get(name)
        if bounds is None:
            raise TelemetryError("telemetry_field")
        if type(value) not in (int, float) or not math.isfinite(value):
            raise TelemetryError("telemetry_type")
        if not bounds[0] <= value <= bounds[1]:
            raise TelemetryError("telemetry_range")
        out[name] = float(value)
    return out


def valid_view_id(view_id: str) -> bool:
    return bool(_VIEW.match(view_id))


def snapshot(
    request_id: str,
    view_id: str,
    epoch: int,
    available: bool,
    model: dict[str, Any],
    *,
    grants: list[str] | None = None,
    cards: tuple[str, ...] = (),
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "type": "snapshot",
        "requestId": request_id,
        "viewId": view_id,
        "epoch": epoch,
        "seq": 0,
        "available": available,
        "model": model,
        "schemaVersion": SCHEMA_VERSION,
    }
    if grants is not None:
        message["grants"] = list(grants)
        # What a door or lock command and a `view` may carry. After a rollback, an older gateway would refuse them.
        message["heard"] = message["given"] = True
    if cards:
        message["cards"] = list(cards)
    return message


def diff(epoch: int, seq: int, changes: dict[str, Any], removed: list[str]) -> dict[str, Any]:
    return {"type": "diff", "epoch": epoch, "seq": seq, "changes": changes, "removed": removed}


def heartbeat(probe_id: str, available: bool) -> dict[str, Any]:
    return {"type": "heartbeat", "id": probe_id, "available": available}


def result(request_id: str, status: str) -> dict[str, Any]:
    assert status in ("accepted", "confirmed", "rejected", "error", "interrupted")
    return {"type": "result", "requestId": request_id, "status": status}
