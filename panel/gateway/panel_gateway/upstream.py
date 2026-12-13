"""The single upstream HA WebSocket: auth, explicit subscribe_entities, liveness, recovery."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from panel_gateway.clock import Clock, wait_for
from panel_gateway.config import Limits
from panel_gateway.policy import PolicyError, ServiceCall
from panel_gateway.transport import Connection, Transport

log = logging.getLogger("panel_gateway.upstream")

_MAX_STATE_LEN = 255
_MAX_CONTEXT_LEN = 64
_OBSERVATIONS_PER_ENTITY = 8


class UpstreamError(Exception):
    pass


class UpstreamListener(Protocol):
    def upstream_changed(self) -> None: ...

    def upstream_availability(self, available: bool) -> None: ...


@dataclass(frozen=True)
class Dispatch:
    """A service call HA acknowledged: what a confirmation must be correlated with."""

    generation: int
    mark: int  # observation counter before the call was sent
    context_id: str | None  # HA's context for the call, when the result carries one


def _context_id(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("id")
    if isinstance(value, str) and 0 < len(value) <= _MAX_CONTEXT_LEN:
        return value
    return None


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
        self.entity_ids = entity_ids  # the allowlist: the most that may ever be subscribed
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
        self._sub_ready: asyncio.Future[None] | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._task: asyncio.Task[None] | None = None
        # Subscription scope: what active views need now, and what HA was last asked for.
        self.desired: frozenset[str] = frozenset()
        self.subscribed: frozenset[str] = frozenset()
        self._scope_lock = asyncio.Lock()
        # Each ready upstream connection is a new generation; state and commands are bound to it.
        self.generation = 0
        self._obs_seq = 0
        # Per entity, the last few observations: (sequence, HA context, state HA reported with it).
        self._observations: dict[str, deque[tuple[int, str | None, str | None]]] = {}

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

    async def set_scope(self, entities: frozenset[str]) -> None:
        """Subscribe exactly ``entities`` (within the allowlist); an empty scope subscribes nothing."""
        self.desired = entities & self.entity_ids
        conn = self._conn
        if conn is None or not self.available:
            return  # the next connection subscribes the desired scope
        try:
            await self._sync_scope(conn)
        except (UpstreamError, ConnectionError) as exc:
            log.info("upstream scope sync failed kind=%s", exc)
            with contextlib.suppress(Exception):
                await conn.close()  # fail closed: reconnect subscribes the desired scope afresh

    async def call_service(self, call: ServiceCall, generation: int) -> Dispatch:
        if call not in self._allowed_calls or call.entity_id not in self.entity_ids:
            raise PolicyError("service_not_allowed")
        conn = self._conn
        if conn is None or not self.available:
            raise UpstreamError("unavailable")
        if generation != self.generation:
            raise UpstreamError("stale_generation")
        if call.entity_id not in self.subscribed:
            raise UpstreamError("scope_not_ready")  # HA has not sent the target's first event yet
        msg = {
            "type": "call_service",
            "domain": call.domain,
            "service": call.service,
            "target": {"entity_id": call.entity_id},
        }
        mark = self._obs_seq
        reply = await self._request(conn, msg, self._limits.service_timeout)
        if reply.get("type") != "result" or reply.get("success") is not True:
            raise UpstreamError("service_failed")
        result = reply.get("result")
        context = _context_id(result.get("context")) if isinstance(result, dict) else None
        return Dispatch(generation=generation, mark=mark, context_id=context)

    def scope_ready(self, entities: frozenset[str]) -> bool:
        """True when HA is available and has sent the first event for every entity in ``entities``.

        Until then the cache holds nothing authoritative for them on this connection.
        """
        return self.available and self._conn is not None and entities <= self.subscribed

    def correlated_states(self, entity_id: str, dispatch: Dispatch) -> list[str | None]:
        """States HA reported for ``entity_id`` with observations correlated to ``dispatch``.

        An observation counts when it arrived after the call was sent, on the same
        connection, and, when HA returned a context for the call, carries that context.
        Each entry is the state recorded with that observation, never the current
        cache, so a later change by another actor cannot lend a match to the command.
        ``None`` means the observation carried no usable state.
        """
        if dispatch.generation != self.generation or not self.available:
            return []
        return [
            state
            for seq, context, state in self._observations.get(entity_id, ())
            if seq > dispatch.mark and (dispatch.context_id is None or context == dispatch.context_id)
        ]

    # -- internals -------------------------------------------------------------------

    def _id(self) -> int:
        mid = self._next_id
        self._next_id += 1
        return mid

    async def _request(
        self,
        conn: Connection,
        msg: dict[str, Any],
        timeout: float,
        mid: int | None = None,
    ) -> dict[str, Any]:
        mid = self._id() if mid is None else mid
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        try:
            await conn.send(json.dumps({"id": mid, **msg}))
            return await wait_for(self._clock, fut, timeout)
        except TimeoutError:
            raise UpstreamError("timeout") from None
        except OSError:  # ConnectionError included: the socket closed during send or wait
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
            self._sub_id = None
            self.subscribed = frozenset()
            self.states.clear()
            self._observations.clear()
            if self.desired:
                await self._subscribe_inline(conn, self.desired)
            return conn
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.close()
            raise

    async def _subscribe_inline(self, conn: Connection, scope: frozenset[str]) -> None:
        """Subscribe during the handshake, before the reader runs; return after the first event."""
        sub_id = self._id()
        await conn.send(
            json.dumps(
                {
                    "id": sub_id,
                    "type": "subscribe_entities",
                    "entity_ids": sorted(scope),
                }
            )
        )
        while True:
            msg = await self._recv(conn)
            if msg.get("id") != sub_id:
                continue
            if msg.get("type") == "result" and msg.get("success") is not True:
                raise UpstreamError("subscribe")
            event = msg.get("event")
            if msg.get("type") == "event" and isinstance(event, dict) and isinstance(event.get("a"), dict):
                self._sub_id = sub_id
                self.subscribed = scope
                self._replace(event)
                return

    async def _sync_scope(self, conn: Connection) -> None:
        """Move the live subscription to the desired scope. Serialised; runs with the reader."""
        async with self._scope_lock:
            scope = self.desired
            if scope == self.subscribed or conn is not self._conn:
                return
            old = self._sub_id
            self._sub_id = None  # events for the old subscription are ignored from here on
            self.subscribed = frozenset()
            if old is not None:
                reply = await self._request(
                    conn,
                    {"type": "unsubscribe_events", "subscription": old},
                    self._limits.service_timeout,
                )
                if reply.get("success") is not True:
                    raise UpstreamError("unsubscribe")
            for eid in [e for e in self.states if e not in scope]:
                del self.states[eid]
            if scope:
                ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                self._sub_ready = ready
                sub_id = self._id()
                self._sub_id = sub_id
                try:
                    reply = await self._request(
                        conn,
                        {"type": "subscribe_entities", "entity_ids": sorted(scope)},
                        self._limits.service_timeout,
                        mid=sub_id,
                    )
                    if reply.get("success") is not True:
                        raise UpstreamError("subscribe")
                    await wait_for(self._clock, ready, self._limits.service_timeout)
                except TimeoutError:
                    raise UpstreamError("subscribe_timeout") from None
                finally:
                    self._sub_ready = None
                self.subscribed = scope
            self._notify()

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener.upstream_changed()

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
            self.generation += 1
            self._set_available(True)
            try:
                await self._serve(conn)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any loss means reconnect
                log.info("upstream lost kind=%s", type(exc).__name__)
            finally:
                self._conn = None
                self._sub_id = None
                self.subscribed = frozenset()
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
        # The scope may have changed while connecting; converge once the reader runs.
        sync = asyncio.ensure_future(self.set_scope(self.desired))
        try:
            done, _ = await asyncio.wait({reader, pinger}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise UpstreamError("ended")
        finally:
            for task in (reader, pinger, sync):
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    async def _reader(self, conn: Connection) -> None:
        while True:
            msg = await self._recv(conn)
            mid = msg.get("id")
            kind = msg.get("type")
            if kind == "event" and mid is not None and mid == self._sub_id and isinstance(msg.get("event"), dict):
                ready = self._sub_ready
                if ready is not None and not ready.done():
                    self._replace(msg["event"])  # the first event is the fresh authoritative state
                    ready.set_result(None)
                else:
                    self._apply(msg["event"])
                self._notify()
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

    def _replace(self, event: dict[str, Any]) -> None:
        self.states.clear()
        self._apply(event)

    def _apply(self, event: dict[str, Any]) -> None:
        scope = self.subscribed | self.desired
        added = event.get("a")
        if isinstance(added, dict):
            for eid, data in added.items():
                if eid in scope and eid in self.entity_ids and isinstance(data, dict):
                    self._observe(eid, data.get("c"), self._store(eid, data.get("s")))
        changed = event.get("c")
        if isinstance(changed, dict):
            for eid, data in changed.items():
                plus = data.get("+") if isinstance(data, dict) else None
                if eid in scope and eid in self.entity_ids and isinstance(plus, dict):
                    # An attribute-only change leaves the state as it was when HA reported it.
                    state = self._store(eid, plus.get("s")) if "s" in plus else self.states.get(eid)
                    self._observe(eid, plus.get("c"), state)
        removed = event.get("r")
        if isinstance(removed, list):
            for eid in removed:
                if isinstance(eid, str):
                    self.states.pop(eid, None)

    def _observe(self, eid: str, context: object, state: str | None) -> None:
        self._obs_seq += 1
        ring = self._observations.setdefault(eid, deque(maxlen=_OBSERVATIONS_PER_ENTITY))
        ring.append((self._obs_seq, _context_id(context), state))

    def _store(self, eid: str, state: object) -> str | None:
        """Cache a valid reported state and return it; an invalid one is ignored (``None``)."""
        if isinstance(state, str) and len(state) <= _MAX_STATE_LEN:
            self.states[eid] = state
            return state
        return None

    def _set_available(self, available: bool) -> None:
        if available == self.available:
            return
        self.available = available
        log.info("upstream available=%s", available)
        for listener in list(self._listeners):
            listener.upstream_availability(available)
