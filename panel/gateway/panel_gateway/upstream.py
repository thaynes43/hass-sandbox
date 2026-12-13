"""The single upstream HA WebSocket: auth, explicit subscribe_entities, liveness, recovery."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from collections.abc import Callable
from typing import Any, Protocol

from panel_gateway.clock import Clock, wait_for
from panel_gateway.config import Limits
from panel_gateway.policy import PolicyError, ServiceCall
from panel_gateway.transport import Connection, Transport

log = logging.getLogger("panel_gateway.upstream")

_MAX_STATE_LEN = 255


class UpstreamError(Exception):
    pass


class UpstreamListener(Protocol):
    def upstream_changed(self) -> None: ...

    def upstream_availability(self, available: bool) -> None: ...


def backoff_delay(attempt: int, rng: random.Random, cap: float) -> float:
    """Full jitter; the result, jitter included, never exceeds ``cap``."""
    ceiling = min(cap, 0.25 * (2 ** min(attempt, 16)))
    return rng.uniform(0.0, ceiling)


class Upstream:
    def __init__(
        self,
        transport: Transport,
        url: str,
        token: Callable[[], str],
        entity_ids: frozenset[str],
        allowed_calls: frozenset[ServiceCall],
        clock: Clock,
        rng: random.Random,
        limits: Limits,
    ) -> None:
        self._transport = transport
        self._url = url
        self._token = token
        self.entity_ids = entity_ids
        self._allowed_calls = allowed_calls
        self._clock = clock
        self._rng = rng
        self._limits = limits
        self.states: dict[str, str] = {}
        self.available = False
        self.reconnects = 0
        self.failed_attempts = 0
        self._listeners: set[UpstreamListener] = set()
        self._conn: Connection | None = None
        self._next_id = 1
        self._sub_id: int | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._task: asyncio.Task[None] | None = None

    def add_listener(self, listener: UpstreamListener) -> None:
        self._listeners.add(listener)

    def remove_listener(self, listener: UpstreamListener) -> None:
        self._listeners.discard(listener)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def call_service(self, call: ServiceCall) -> None:
        if call not in self._allowed_calls or call.entity_id not in self.entity_ids:
            raise PolicyError("service_not_allowed")
        conn = self._conn
        if conn is None or not self.available:
            raise UpstreamError("unavailable")
        msg = {
            "type": "call_service",
            "domain": call.domain,
            "service": call.service,
            "target": {"entity_id": call.entity_id},
        }
        reply = await self._request(conn, msg, self._limits.service_timeout)
        if reply.get("type") != "result" or reply.get("success") is not True:
            raise UpstreamError("service_failed")

    # -- internals -------------------------------------------------------------------

    def _id(self) -> int:
        mid = self._next_id
        self._next_id += 1
        return mid

    async def _request(self, conn: Connection, msg: dict[str, Any], timeout: float) -> dict[str, Any]:
        mid = self._id()
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        try:
            await conn.send(json.dumps({"id": mid, **msg}))
            return await wait_for(self._clock, fut, timeout)
        except TimeoutError:
            raise UpstreamError("timeout") from None
        except ConnectionError:
            raise UpstreamError("disconnected") from None
        finally:
            self._pending.pop(mid, None)

    async def _recv(self, conn: Connection) -> dict[str, Any]:
        text = await conn.recv()
        if len(text) > self._limits.max_upstream_message_bytes:
            raise UpstreamError("oversize")
        msg = json.loads(text)
        if not isinstance(msg, dict):
            raise UpstreamError("malformed")
        return msg

    async def _open(self) -> Connection:
        conn = await self._transport.connect(self._url)
        try:
            if (await self._recv(conn)).get("type") != "auth_required":
                raise UpstreamError("handshake")
            await conn.send(json.dumps({"type": "auth", "access_token": self._token()}))
            if (await self._recv(conn)).get("type") != "auth_ok":
                raise UpstreamError("auth")
            self._next_id = 1
            self._sub_id = self._id()
            await conn.send(
                json.dumps({"id": self._sub_id, "type": "subscribe_entities", "entity_ids": sorted(self.entity_ids)})
            )
            while True:
                msg = await self._recv(conn)
                if msg.get("id") != self._sub_id:
                    continue
                if msg.get("type") == "result" and msg.get("success") is not True:
                    raise UpstreamError("subscribe")
                event = msg.get("event")
                if msg.get("type") == "event" and isinstance(event, dict) and isinstance(event.get("a"), dict):
                    self.states.clear()  # the initial event is the fresh authoritative state
                    self._apply(event)
                    return conn
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.close()
            raise

    async def _run(self) -> None:
        attempt = 0
        while True:
            try:
                conn = await wait_for(self._clock, self._open(), self._limits.attempt_timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure means retry
                self.failed_attempts += 1
                log.info("upstream attempt failed kind=%s", type(exc).__name__)
                await self._clock.sleep(backoff_delay(attempt, self._rng, self._limits.backoff_cap))
                attempt += 1
                continue
            attempt = 0
            self._conn = conn
            self._set_available(True)
            try:
                await self._serve(conn)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any loss means reconnect
                log.info("upstream lost kind=%s", type(exc).__name__)
            finally:
                self._conn = None
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("upstream lost"))
                self._pending.clear()
                self._set_available(False)
                with contextlib.suppress(Exception):
                    await conn.close()
            self.reconnects += 1
            await self._clock.sleep(backoff_delay(0, self._rng, self._limits.backoff_cap))

    async def _serve(self, conn: Connection) -> None:
        reader = asyncio.ensure_future(self._reader(conn))
        pinger = asyncio.ensure_future(self._pinger(conn))
        try:
            done, _ = await asyncio.wait({reader, pinger}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise UpstreamError("ended")
        finally:
            for task in (reader, pinger):
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    async def _reader(self, conn: Connection) -> None:
        while True:
            msg = await self._recv(conn)
            mid = msg.get("id")
            kind = msg.get("type")
            if kind == "event" and mid == self._sub_id and isinstance(msg.get("event"), dict):
                self._apply(msg["event"])
                for listener in list(self._listeners):
                    listener.upstream_changed()
            elif kind in ("result", "pong") and isinstance(mid, int) and mid in self._pending:
                fut = self._pending[mid]
                if not fut.done():
                    fut.set_result(msg)

    async def _pinger(self, conn: Connection) -> None:
        while True:
            await self._clock.sleep(self._limits.ping_interval)
            reply = await self._request(conn, {"type": "ping"}, self._limits.ping_timeout)
            if reply.get("type") != "pong":
                raise UpstreamError("ping")

    def _apply(self, event: dict[str, Any]) -> None:
        added = event.get("a")
        if isinstance(added, dict):
            for eid, data in added.items():
                if eid in self.entity_ids and isinstance(data, dict):
                    self._store(eid, data.get("s"))
        changed = event.get("c")
        if isinstance(changed, dict):
            for eid, data in changed.items():
                plus = data.get("+") if isinstance(data, dict) else None
                if eid in self.entity_ids and isinstance(plus, dict) and "s" in plus:
                    self._store(eid, plus.get("s"))
        removed = event.get("r")
        if isinstance(removed, list):
            for eid in removed:
                if isinstance(eid, str):
                    self.states.pop(eid, None)

    def _store(self, eid: str, state: object) -> None:
        if isinstance(state, str) and len(state) <= _MAX_STATE_LEN:
            self.states[eid] = state

    def _set_available(self, available: bool) -> None:
        if available == self.available:
            return
        self.available = available
        log.info("upstream available=%s", available)
        for listener in list(self._listeners):
            listener.upstream_availability(available)
