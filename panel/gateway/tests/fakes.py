"""Deterministic test doubles: fake clock, in-process mock HA, ASGI WebSocket driver.

Everything here is synthetic and in-process. Nothing opens a network socket.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

SYNTHETIC_HA_TOKEN = "synthetic-test-token"  # obvious test placeholder


async def settle(rounds: int = 60) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


class FakeClock:
    def __init__(self) -> None:
        self._now = 0.0
        self._seq = itertools.count()
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []

    def now(self) -> float:
        return self._now

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._sleepers, (self._now + max(0.0, seconds), next(self._seq), fut))
        await fut

    async def advance(self, seconds: float) -> None:
        target = self._now + seconds
        await settle()
        while self._sleepers and self._sleepers[0][0] <= target:
            when, _, fut = heapq.heappop(self._sleepers)
            self._now = max(self._now, when)
            if not fut.done():
                fut.set_result(None)
            await settle()
        self._now = target
        await settle()


class MockHAConnection:
    """One client connection to the mock HA websocket (text frames)."""

    def __init__(self, ha: MockHA) -> None:
        self.ha = ha
        self.outbox: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = False
        self.authed = False
        self.subs: dict[int, list[str]] = {}  # active subscription id -> entity filter
        self.outbox.put_nowait(json.dumps({"type": "auth_required", "ha_version": "mock"}))

    def push(self, msg: dict[str, Any]) -> None:
        if not self.closed:
            self.outbox.put_nowait(json.dumps(msg))

    async def send(self, text: str) -> None:
        if self.closed:
            raise ConnectionError("closed")
        fail = self.ha.fail_send_on_call
        if fail is not None and json.loads(text).get("type") == "call_service":
            self.ha.fail_send_on_call = None
            self.drop()
            raise fail
        self.ha.received.append(json.loads(text))
        self.ha.handle(self, json.loads(text))

    async def recv(self) -> str:
        item = await self.outbox.get()
        if item is None:
            raise ConnectionError("closed")
        return item

    async def close(self) -> None:
        self.drop()

    def drop(self) -> None:
        if not self.closed:
            self.closed = True
            self.outbox.put_nowait(None)
            if self in self.ha.connections:
                self.ha.connections.remove(self)


# HA forgets a call's context after this (CONTEXT_RECENT_TIME_SECONDS). What the target reports
# later has a context of its own, also while it still does what the call asked for.
CONTEXT_LIFE = 5.0


class MockHA:
    """Synthetic HA-compatible websocket at /api/websocket with a test-only identity.

    With a ``clock`` a target loses the context of its call after ``CONTEXT_LIFE``, as in HA,
    whatever context a test gives a later change.
    """

    def __init__(self, states: dict[str, str] | None = None) -> None:
        self.states: dict[str, str] = dict(states or {"light.fixture_lamp": "off"})
        self.up = True
        self.stall = False
        self.answer_pings = True
        self.hold_acks = False
        self.apply_service_calls = True
        self.connections: list[MockHAConnection] = []
        self.connect_attempts = 0
        self.connected_paths: list[str] = []
        self.received: list[dict[str, Any]] = []
        self.subscriptions: list[list[str] | None] = []
        self.unsubscribes: list[int] = []
        self.service_calls: list[dict[str, Any]] = []
        self.event_before_ack = False
        self.fail_send_on_call: BaseException | None = None
        self.ack_context: str | None = None  # next ACK's context id, so a test can forge events with it
        self.ack_has_context = True  # False: the ACK result carries no context (contextless fallback)
        self.hold_sub_events = False  # hold each subscription's initial event until released
        self.hold_unsub_acks = False  # hold each unsubscribe_events result until released
        self._held_unsub_acks: list[tuple[MockHAConnection, dict[str, Any]]] = []
        self._held: list[tuple[MockHAConnection, dict[str, Any]]] = []
        self._held_sub_events: list[tuple[MockHAConnection, int]] = []
        self.clock: FakeClock | None = None
        self._called: dict[str, float] = {}  # per target, when its last call arrived
        self._issued: dict[str, float] = {}  # per context of a call, when that call arrived
        self._reported: dict[str, object] = {}  # per target, the context of its last change
        self._ctx = itertools.count(1)
        self.attributes: dict[str, dict[str, Any]] = {}  # initial-event attributes per entity
        self.last_changed: dict[str, Any] = {}  # initial-event top-level ``lc`` per entity
        self.statistics: dict[str, Any] | None = None  # None: this HA refuses the read
        self.statistics_reads: list[dict[str, Any]] = []
        self.contexts: dict[str, str] = {e: self.new_context() for e in self.states}

    def new_context(self) -> str:
        return f"ctx-{next(self._ctx):06d}"

    def active_scopes(self) -> list[list[str]]:
        """Entity filters of every subscription still open on a live connection."""
        return [ids for conn in self.connections for ids in conn.subs.values()]

    # Transport interface used by the gateway.
    async def connect(self, url: str) -> MockHAConnection:
        self.connect_attempts += 1
        path = urlsplit(url).path
        self.connected_paths.append(path)
        if not self.up or path != "/api/websocket":
            raise ConnectionError("refused")
        conn = MockHAConnection(self)
        if self.stall:
            conn.outbox = asyncio.Queue()  # never says auth_required
        self.connections.append(conn)
        return conn

    def handle(self, conn: MockHAConnection, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if not conn.authed:
            if kind == "auth" and msg.get("access_token") == SYNTHETIC_HA_TOKEN:
                conn.authed = True
                conn.push({"type": "auth_ok", "ha_version": "mock"})
            else:
                conn.push({"type": "auth_invalid", "message": "bad"})
                conn.drop()
            return
        mid = msg.get("id")
        if kind == "ping":
            if self.answer_pings:
                conn.push({"id": mid, "type": "pong"})
        elif kind == "subscribe_entities":
            ids = msg.get("entity_ids")
            self.subscriptions.append(ids)
            if not isinstance(ids, list) or not ids or not isinstance(mid, int):  # empty means "all" in HA
                conn.push({"id": mid, "type": "result", "success": False})
                return
            conn.subs[mid] = list(ids)
            conn.push({"id": mid, "type": "result", "success": True, "result": None})
            if self.hold_sub_events:
                self._held_sub_events.append((conn, mid))
            else:
                self._initial_event(conn, mid)
        elif kind == "unsubscribe_events":
            sub = msg.get("subscription")
            self.unsubscribes.append(sub)  # type: ignore[arg-type]
            ok = isinstance(sub, int) and conn.subs.pop(sub, None) is not None
            reply = {"id": mid, "type": "result", "success": ok}
            if self.hold_unsub_acks:
                self._held_unsub_acks.append((conn, reply))
            else:
                conn.push(reply)
        elif kind == "call_service":
            self.service_calls.append(msg)
            if self.clock is not None and "target" in msg:
                self._called[msg["target"]["entity_id"]] = self.clock.now()
            if self.hold_acks:
                self._held.append((conn, msg))
            else:
                self._ack(conn, msg)
        elif kind == "recorder/statistics_during_period" and self.statistics is not None:
            self.statistics_reads.append(msg)
            conn.push({"id": mid, "type": "result", "success": True, "result": self.statistics})
        else:
            conn.push({"id": mid, "type": "result", "success": False})

    def _initial_event(self, conn: MockHAConnection, mid: int) -> None:
        ids = conn.subs.get(mid)
        if conn.closed or ids is None:
            return  # the subscription ended before HA got round to its first event
        added = {
            e: {
                "s": s,
                "a": {"friendly_name": "x", **self.attributes.get(e, {})},
                "c": self.contexts.get(e, "ctx-0"),
                **({"lc": self.last_changed[e]} if e in self.last_changed else {}),
            }
            for e, s in self.states.items()
            if e in ids
        }
        conn.push({"id": mid, "type": "event", "event": {"a": added}})

    def release_sub_events(self) -> None:
        """Send the held initial events (current state); ``hold_sub_events`` keeps holding new ones."""
        held, self._held_sub_events = self._held_sub_events, []
        for conn, mid in held:
            self._initial_event(conn, mid)

    def release_unsub_acks(self) -> None:
        held, self._held_unsub_acks = self._held_unsub_acks, []
        for conn, reply in held:
            conn.push(reply)

    def _ack(self, conn: MockHAConnection, msg: dict[str, Any]) -> None:
        context = self.ack_context or self.new_context()
        self.ack_context = None
        if (called := self._called.get(msg.get("target", {}).get("entity_id"))) is not None:
            self._issued[context] = called
        ack = {
            "id": msg["id"],
            "type": "result",
            "success": True,
            "result": {"context": {"id": context}} if self.ack_has_context else {},
        }
        if not self.event_before_ack:
            conn.push(ack)
        if self.apply_service_calls:
            entity = msg["target"]["entity_id"]
            self.set_state(entity, "on" if msg["service"] == "turn_on" else "off", context)
        if self.event_before_ack:
            conn.push(ack)

    def make_group(self, entity_id: str, key: str = "entity_id") -> None:
        """HA lists others behind it from its next first event on. A later command waits for the answer to it."""
        self.attributes[entity_id] = {**self.attributes.get(entity_id, {}), key: ["light.one_of_them", "light.another"]}

    def release_acks(self) -> None:
        held, self._held = self._held, []
        for conn, msg in held:
            if not conn.closed:
                self._ack(conn, msg)

    def set_state(self, entity_id: str, state: str, context: str | None = None) -> None:
        """Like HA: no state_changed event when the state does not change."""
        if self.states.get(entity_id) == state:
            return
        self.states[entity_id] = state
        change = {"+": self._aged(entity_id, {"s": state, "c": context or self.new_context()})}
        self.contexts[entity_id] = change["+"]["c"]
        for conn in list(self.connections):
            for sub_id, ids in list(conn.subs.items()):
                if entity_id in ids:
                    conn.push(
                        {
                            "id": sub_id,
                            "type": "event",
                            "event": {"c": {entity_id: change}},
                        }
                    )

    def _aged(self, entity_id: str, plus: dict[str, Any]) -> dict[str, Any]:
        """The change as HA sends it now: without the context of a call that is too long ago."""
        context = plus.get("c", self._reported.get(entity_id))
        name = context.get("id") if isinstance(context, dict) else context
        called = self._issued.get(name) if isinstance(name, str) else None
        if self.clock is not None and called is not None and self.clock.now() - called > CONTEXT_LIFE:
            context = self.new_context()
            plus = {**plus, "c": context}
        self._reported[entity_id] = context
        return plus

    def push_raw_event(self, event: dict[str, Any]) -> None:
        changed = event.get("c")
        if isinstance(changed, dict):
            event = {**event, "c": {
                eid: {**data, "+": self._aged(eid, data["+"])}
                if isinstance(data, dict) and isinstance(data.get("+"), dict) else data
                for eid, data in changed.items()
            }}
        for conn in list(self.connections):
            for sub_id in list(conn.subs):
                conn.push({"id": sub_id, "type": "event", "event": event})

    def go_down(self) -> None:
        self.up = False
        for conn in list(self.connections):
            conn.drop()


class PanelClient:
    """Drives the gateway ASGI app's /ws route in the same event loop."""

    def __init__(self, app: Callable[..., Awaitable[None]], headers: dict[str, str]) -> None:
        self.app = app
        self.headers = headers
        self.to_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.from_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.task: asyncio.Task[None] | None = None
        self.close_code: int | None = None
        self.accepted = False

    async def connect(self) -> bool:
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws",
            "raw_path": b"/ws",
            "root_path": "",
            "query_string": b"",
            "headers": [(k.lower().encode(), v.encode()) for k, v in self.headers.items()],
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
            "subprotocols": [],
            "state": {},
        }
        self.task = asyncio.ensure_future(self.app(scope, self.to_app.get, self.from_app.put))
        await self.to_app.put({"type": "websocket.connect"})
        await settle()
        msg = await self.from_app.get()
        if msg["type"] == "websocket.accept":
            self.accepted = True
            return True
        self.close_code = msg.get("code")
        return False

    async def send(self, obj: Any) -> None:
        await self.send_text(json.dumps(obj))
        await settle()

    async def send_text(self, text: str) -> None:
        await self.to_app.put({"type": "websocket.receive", "text": text})

    def drain(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not self.from_app.empty():
            msg = self.from_app.get_nowait()
            if msg["type"] == "websocket.send":
                out.append(json.loads(msg["text"]))
            elif msg["type"] == "websocket.close":
                self.close_code = msg.get("code", 1000)
        return out

    async def disconnect(self) -> None:
        await self.to_app.put({"type": "websocket.disconnect", "code": 1001})
        await settle()


async def asgi_get(app: Callable[..., Awaitable[None]], path: str) -> tuple[int, Any]:
    sent: list[dict[str, Any]] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    done = False

    async def receive() -> dict[str, Any]:
        nonlocal done
        if done:
            await asyncio.Event().wait()
        done = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    await app(scope, receive, send)
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(body) if body else None
