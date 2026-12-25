"""Notice actions for one approved display: shared pause and resume, and dismiss.

The only call is ``script.dashboard_notify_relay`` with a fixed command:

* ``toggle_pause`` flips the shared rotation. A request names the state it wants, and
  nothing is sent when the publisher already reports it.
* ``next`` and ``previous`` move the shared rotation, as the deployed card's arrows do. They
  are sent only while it is paused, so a turn cannot slip in between.
* ``dismiss_if_current`` carries the publisher's key for the notice the screen confirmed.
  DashboardNotify checks again at removal that this occurrence is still paused and
  current. Older publishers lack the key and ignore the command. The gateway never
  sends the legacy positional ``dismiss``.

Requests are exactly ``{"op": "read"}``, ``{"op": "pause", "paused": <bool>}``,
``{"op": "dismiss", "notice": <token>}``, or ``show`` and ``clear`` with the ``text`` and
``createdAt`` of one notice as Home shows it. ``show`` pauses and puts that notice on every
display. ``clear`` does the same, dismisses it and gives back a rotation it paused, also when
its display goes to a room, loses its link or closes the page meanwhile. A token or
those words name one notice, never a position. They are compared with the publisher's
current list immediately before the call, with nothing awaited in between.

``conflict`` always means nothing was sent. An acknowledged call proves nothing: a reply
says ``confirmed`` only once the publisher's own state shows the result, and otherwise the
answer is ``unconfirmed``. Nothing is ever sent twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol, Self

from panel_gateway.card_context import Refused
from panel_gateway.summaries import notification_paused, notification_rows

SENSOR = "sensor.dashboard_notify_status"
RELAY = ("script", "dashboard_notify_relay")

SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
# A dismissal pauses every display. It lets them go again whatever became of the one that asked.
RETURNS = SERVICES
# The relay takes a command name, never a target.
TARGETS: frozenset[str] = frozenset()
# Beside ``notifications``, ``active_index`` and ``paused``, which Home already reads. The
# cache drops a null, so the second says whether a missing resume time is a real "never".
FIELDS: dict[str, frozenset[str]] = {SENSOR: frozenset({"pause_resume_at", "pause_auto_resume_s"})}

# A dismissal needs this many seconds before the pause, or any notice up to the shared
# index, ends by itself. It outlasts the call and its confirmation together.
QUIET = 15.0
# With this little left, rotation is about to resume by itself. A toggle then could pause it again.
RESUME_SOON = 4.0
# How long the publisher's state may trail the relay's acknowledgement: at most 6 s,
# counted in checks so that it ends whatever the clock does.
CHECKS = 60
CHECK_SECONDS = 0.1

# The most turns one request may stand for.
MAX_TURNS = 16

_CODES = frozenset({"rejected", "unavailable", "conflict", "unconfirmed", "busy"})
_TOKEN = re.compile(r"[0-9a-f]{32}", re.ASCII)
_DISMISS_KEY = re.compile(r"[0-9a-f]{64}", re.ASCII)
# Tokens are keyed per process, so a browser cannot work back to a publisher's own ID.
_KEY = secrets.token_bytes(32)


class CardContext(Protocol):
    """What this module uses of ``panel_gateway.card_context.CardContext``."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    def owe(self, give_back: Callable[[Self], Awaitable[None]]) -> None: ...
    def afterwards(self) -> Self: ...
    async def peek(self, entities: frozenset[str]) -> Mapping[str, tuple[str, Mapping[str, object]]]: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


@dataclass
class Hold:
    """The pause that one request asked for. Its resume time tells it from any that somebody sets later."""

    asked: bool = False
    seen: bool = False
    resume_at: float | None = None


@dataclass(frozen=True)
class Reading:
    paused: bool
    # Epoch seconds, or None while rotating or when the publisher never resumes by itself.
    resume_at: float | None
    # Every notice's own ID and expiry, in the publisher's order, whether shown here or not.
    expiries: Mapping[str, float]
    index: int
    # The notice at the shared index as this panel displays it, or None when it shows none.
    shown: Mapping[str, Any] | None
    token: str | None
    # Only the gateway and publisher exchange this key. Its absence disables dismissal.
    dismiss_key: str | None


def _seconds(raw: object) -> float | None:
    if type(raw) not in (int, float) or not isinstance(raw, (int, float)):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _token(identifier: str, created: float, text: str, dismiss_key: str | None) -> str:
    facts = json.dumps([identifier, created, text, dismiss_key]).encode()
    return hmac.new(_KEY, facts, hashlib.sha256).hexdigest()[:32]


def read_notices(ctx: CardContext) -> Reading | None:
    """The publisher's list and rotation, or ``None`` when it is not mapped or any part is unusable."""
    return _reading(ctx.states.get(SENSOR), ctx.attributes.get(SENSOR, {})) if SENSOR in ctx.entities else None


def _reading(state: str | None, attrs: Mapping[str, Any]) -> Reading | None:
    items, index, paused = attrs.get("notifications"), attrs.get("active_index"), notification_paused(attrs)
    if not isinstance(items, list) or type(index) is not int or paused is None:
        return None
    count = len(items)
    # The publisher writes its count into the state. A fault, or a list from another moment, differs.
    if state != f"{count} notification{'' if count == 1 else 's'}" or not 0 <= index < max(count, 1):
        return None

    resume_at = None
    if paused:
        after, resume_at = _seconds(attrs.get("pause_auto_resume_s")), _seconds(attrs.get("pause_resume_at"))
        if after is None or (after > 0 and resume_at is None):
            return None

    expiries: dict[str, float] = {}
    for item in items:
        identifier = item.get("id") if isinstance(item, Mapping) else None
        expires = _seconds(item.get("expires_at")) if isinstance(item, Mapping) else None
        if not isinstance(identifier, str) or not identifier or identifier in expiries or expires is None:
            return None
        expiries[identifier] = expires

    # The row exactly as Home sends it, so a hidden or withheld notice is never offered here.
    shown = next((row for row in notification_rows(attrs) if row["active"]), None)
    token = None
    dismiss_key = None
    if shown is not None:
        item = items[index]
        created, text = _seconds(item.get("created_at")), item.get("text")
        if created is None or not isinstance(text, str):
            return None
        key = item.get("dismiss_key")
        if isinstance(key, str) and _DISMISS_KEY.fullmatch(key):
            dismiss_key = key
        token = _token(item["id"], created, text, dismiss_key)
    return Reading(paused, resume_at, expiries, index, shown, token, dismiss_key)


def dismissible(reading: Reading, now: float) -> bool:
    """Whether to offer a dismissal, leaving time for the relay and confirmation."""
    if reading.dismiss_key is None or not reading.paused:
        return False
    # An earlier notice that expires moves every later one up under the same index.
    ends = list(reading.expiries.values())[: reading.index + 1]
    if reading.resume_at is not None:
        ends.append(reading.resume_at)
    return min(ends) - now > QUIET


def _snapshot(reading: Reading, now: float) -> dict[str, Any]:
    notice = None
    if reading.shown is not None:
        notice = {key: reading.shown[key] for key in ("text", "createdAt", "expiresAt") if key in reading.shown}
        notice |= {"token": reading.token, "dismissible": dismissible(reading, now)}
    return {
        "paused": reading.paused,
        "resumeAt": None if reading.resume_at is None else int(reading.resume_at),
        "count": len(reading.expiries),
        "notice": notice,
    }


def _current(ctx: CardContext) -> Reading:
    reading = read_notices(ctx) if ctx.valid() else None
    if reading is None:
        raise ValueError("unavailable")
    return reading


async def _send(ctx: CardContext, command: str, payload: str = "{}") -> None:
    try:
        await ctx.call(*RELAY, None, {"command": command, "payload": payload})
    except Refused:
        raise
    except ValueError as error:
        code = str(error)
        # An unknown failure may have reached HA, so it never reads as refused.
        raise ValueError(code if code in _CODES else "unconfirmed") from None


async def _pause(ctx: CardContext, wanted: bool, hold: Hold | None = None) -> dict[str, Any]:
    hold = hold or Hold()
    before = _current(ctx)
    if before.paused is not wanted:
        if wanted and not before.expiries:
            raise ValueError("conflict")  # nothing to hold
        ending = not wanted and before.resume_at is not None and abs(before.resume_at - ctx.now) <= RESUME_SOON
        if not ending:
            hold.asked = True
            try:
                await _send(ctx, "toggle_pause")
            except ValueError as error:
                # One that never left pauses nothing. Of the others nobody knows.
                hold.asked = str(error) == "unconfirmed" and not isinstance(error, Refused)
                raise
    for check in range(CHECKS + 1):
        if not ctx.valid():
            break
        after = read_notices(ctx)
        if after is not None and after.paused is wanted:
            hold.seen, hold.resume_at = True, after.resume_at
            return {"confirmed": True, **_snapshot(after, ctx.now)}
        if check < CHECKS:
            await asyncio.sleep(CHECK_SECONDS)
    raise ValueError("unconfirmed")


async def _dismiss(ctx: CardContext, token: str) -> dict[str, Any]:
    before = _current(ctx)
    now = ctx.now
    if before.token is None or not hmac.compare_digest(before.token, token) or not dismissible(before, now):
        raise ValueError("conflict")
    target = list(before.expiries)[before.index]
    # What must survive: every other notice that was not about to end by itself.
    others = {name for name, ends in before.expiries.items() if name != target and ends - now > QUIET}
    await _send(ctx, "dismiss_if_current", json.dumps({"key": before.dismiss_key}))
    for check in range(CHECKS + 1):
        if not ctx.valid():
            break
        after = read_notices(ctx)
        if after is not None and not others <= after.expiries.keys():
            break  # another notice went: the shared index moved, or another display dismissed too
        if after is not None and target not in after.expiries:
            return {"confirmed": True, **_snapshot(after, ctx.now)}
        if check < CHECKS:
            await asyncio.sleep(CHECK_SECONDS)
    raise ValueError("unconfirmed")


def _named(ctx: CardContext, text: str, created: int | None) -> str:
    """The publisher's own ID of the one notice Home shows with exactly these words and time."""
    _current(ctx)
    found = [
        item["id"]
        for item in ctx.attributes[SENSOR]["notifications"]
        for row in notification_rows({"notifications": [item], "active_index": 0})
        if row["text"] == text and row.get("createdAt") == created
    ]
    if len(found) != 1:
        raise ValueError("conflict")
    return str(found[0])


async def _show(ctx: CardContext, text: str, created: int | None, hold: Hold | None = None) -> dict[str, Any]:
    _named(ctx, text, created)
    await _pause(ctx, True, hold)
    name, before = _named(ctx, text, created), _current(ctx)
    names = list(before.expiries)
    ahead = (names.index(name) - before.index) % len(names)
    turns, command = min((ahead, "next"), (len(names) - ahead, "previous"))
    if turns > MAX_TURNS:
        raise ValueError("conflict")
    for _ in range(turns):
        await _send(ctx, command)
    for check in range(CHECKS + 1):
        if not ctx.valid():
            break
        after = read_notices(ctx)
        if after is not None and after.paused and list(after.expiries)[after.index : after.index + 1] == [name]:
            return {"confirmed": True, **_snapshot(after, ctx.now)}
        if check < CHECKS:
            await asyncio.sleep(CHECK_SECONDS)
    raise ValueError("unconfirmed")


async def _clear(ctx: CardContext, text: str, created: int | None) -> dict[str, Any]:
    hold = Hold()
    ctx.owe(partial(_give_back, hold=hold))
    shown = await _show(ctx, text, created, hold)
    # _dismiss reads the list again and compares this token and the publisher's key with it.
    return await _dismiss(ctx, str(shown["notice"]["token"]))


async def _give_back(ctx: CardContext, *, hold: Hold) -> None:
    """Lets the rotation go again that this request paused, and no other one.

    The display may be in a room by now, or gone, and then no view tells the publisher's state. So HA is asked, and
    without an answer nothing is sent. The one toggle leaves only while the pause seen is still the one that was asked
    for: somebody else may have resumed it meanwhile, and may even have paused anew.
    """
    if not hold.asked:
        return
    sent, checks = False, 0
    while checks <= CHECKS:
        after = ctx.afterwards()
        with suppress(ValueError):  # HA is away. The time limit of this whole step ends that.
            state, attributes = (await after.peek(frozenset({SENSOR}))).get(SENSOR, ("", {}))
            checks += 1
            reading = _reading(state, attributes)
            if reading is not None and reading.paused and not hold.seen:
                hold.seen, hold.resume_at = True, reading.resume_at  # it had not shown yet
            if reading is not None and hold.seen:
                if not reading.paused or reading.resume_at != hold.resume_at:
                    return
                ending = reading.resume_at is not None and reading.resume_at - ctx.now <= RESUME_SOON
                if not sent and not ending:
                    sent, checks = True, 0
                    try:
                        await _send(after, "toggle_pause")
                    except ValueError as error:
                        sent = str(error) != "unavailable"  # that one never left
        await asyncio.sleep(CHECK_SECONDS)
    if sent or not hold.seen:  # The pause may also show later than this looks for it.
        raise ValueError("unconfirmed")


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    """Answers one request, or raises ``ValueError`` with one of the fixed codes."""
    if type(body) is not dict or type(body.get("op")) is not str:
        raise ValueError("rejected")
    op, keys = body["op"], set(body)
    if op == "read" and keys == {"op"}:
        return _snapshot(_current(ctx), ctx.now)
    if op == "pause" and keys == {"op", "paused"} and type(body["paused"]) is bool:
        return await _pause(ctx, body["paused"])
    if op == "dismiss" and keys == {"op", "notice"} and type(body["notice"]) is str and _TOKEN.fullmatch(body["notice"]):
        return await _dismiss(ctx, body["notice"])
    if op in ("show", "clear") and keys == {"op", "text", "createdAt"}:
        text, created = body["text"], body["createdAt"]
        if type(text) is str and 0 < len(text) <= 512 and (created is None or type(created) is int):
            return await (_show if op == "show" else _clear)(ctx, text, created)
    raise ValueError("rejected")
