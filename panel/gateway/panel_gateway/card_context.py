"""A single Home request's scoped state and fixed service capabilities.

Handlers construct typed service data after validating their own intent schema.
No service, target, relay command or service data is derived by the HTTP router.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from panel_gateway.upstream import Upstream, UpstreamError

# HA merges selectors in service_data with its explicit target. Never allow a
# second addressing channel, including for targetless relay scripts.
_SELECTORS = frozenset({
    "target", "entity_id", "entity_ids", "area_id", "device_id", "floor_id", "label_id",
})


class Refused(ValueError):
    """Home Assistant answered that it did not do it. A handler that makes no difference reads ``unconfirmed``."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


def _refused(reply: dict[str, Any]) -> Refused:
    error = reply.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return Refused("unconfirmed", code if isinstance(code, str) else None)


@dataclass(frozen=True)
class CardContext:
    _upstream: Upstream
    _generation: int
    _valid: Callable[[], bool]
    _sources: frozenset[str]
    _fields: Mapping[str, frozenset[str]]
    _services: frozenset[tuple[str, str]]
    _targets: frozenset[str]
    _restricted: bool = False
    _sent: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def dispatched(self) -> bool:
        return self._sent.is_set()

    def valid(self) -> bool:
        return self._valid() and self._upstream.generation == self._generation

    @property
    def now(self) -> float:
        return time.time()

    @property
    def entities(self) -> frozenset[str]:
        return self._upstream.entity_ids & self._sources if self._restricted else self._upstream.entity_ids

    def _scope(self) -> frozenset[str]:
        if not self.valid():
            return frozenset()
        return self._sources & self._upstream.subscribed & self._upstream.desired

    @property
    def states(self) -> Mapping[str, str]:
        cache = self._upstream.states
        return {e: cache[e] for e in self._scope() if e in cache}

    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]:
        result = {}
        for entity in self._scope():
            # A missing/rejected raw field must not fall back to a lossy summary.
            fields = self._fields.get(entity, frozenset())
            attrs = {k: v for k, v in self._upstream.attributes.get(entity, {}).items() if k not in fields}
            raw = self._upstream.card_attributes.get(entity, {})
            attrs.update({k: raw[k] for k in fields if k in raw})
            if attrs:
                result[entity] = attrs
        return result

    async def peek(self, entities: frozenset[str]) -> Mapping[str, tuple[str, Mapping[str, object]]]:
        """The state and attributes now of entities that some view of this gateway is bound to. Server code names them."""
        if not self.valid() or self._restricted:
            raise ValueError("unavailable")
        try:
            return await self._upstream.peek(entities, self._generation)
        except UpstreamError:
            raise ValueError("unavailable") from None

    async def change_calendar_event(
        self, target: str, action: str, uid: str, recurrence_id: str | None, event: dict[str, str] | None,
    ) -> None:
        """The two calendar WS commands operate on one HA identity. No series ranges."""
        if (
            type(target) is not str or target not in self._targets or not target.startswith("calendar.")
            or "supported_features" not in self._fields.get(target, ())
            or type(uid) is not str or not re.fullmatch(r"[!-~]{1,512}", uid)
            or (recurrence_id is not None and (
                type(recurrence_id) is not str or not re.fullmatch(r"[!-~]{1,512}", recurrence_id)
            ))
        ):
            raise ValueError("rejected")
        message: dict[str, Any] = {"entity_id": target, "uid": uid}
        if recurrence_id is not None:
            message["recurrence_id"] = recurrence_id
        if action == "delete" and event is None:
            bit = 2
            message["type"] = "calendar/event/delete"
        elif (
            action == "edit" and type(event) is dict
            and event.keys() == {"dtstart", "dtend", "summary", "description", "location"}
            and all(type(value) is str and len(value) <= 120 for value in event.values())
        ):
            bit = 4
            message.update(type="calendar/event/update", event=event)
        else:
            raise ValueError("rejected")

        upstream = self._upstream
        conn = upstream._conn
        if conn is None or target not in self._scope() or not upstream.controllable(target):
            raise ValueError("unavailable")
        flags = self.attributes.get(target, {}).get("supported_features")
        if type(flags) is not int or flags < 0 or not flags & bit:
            raise ValueError("rejected")
        self._sent.set()
        try:
            reply = await upstream._request(conn, message, upstream._limits.service_timeout)
        except UpstreamError:
            raise ValueError("unconfirmed") from None
        if not self.valid() or not isinstance(reply, dict) or reply.get("type") != "result":
            raise ValueError("unconfirmed")
        if reply.get("success") is not True:
            error = reply.get("error")
            if isinstance(error, dict) and error.get("code") in (
                "not_supported", "unauthorized", "not_allowed", "unknown_command", "not_found",
            ):
                raise ValueError("unavailable")
            raise _refused(reply)
        if "result" not in reply or reply["result"] is not None or "error" in reply:
            raise ValueError("unconfirmed")

    async def call(
        self, domain: str, service: str, target: str | None,
        data: dict[str, Any], *, response: bool = False,
    ) -> dict[str, Any]:
        """Send once on this generation's existing socket. ACK is not confirmation."""
        if (
            type(domain) is not str or type(service) is not str or (domain, service) not in self._services
            or type(data) is not dict or _SELECTORS.intersection(data) or type(response) is not bool
        ):
            raise ValueError("rejected")
        message: dict[str, Any] = {
            "type": "call_service", "domain": domain, "service": service, "service_data": data,
        }
        if domain == "script":
            if target is not None or service in {"turn_on", "turn_off", "toggle", "reload"}:
                raise ValueError("rejected")
        else:
            if type(target) is not str or target not in self._targets or not target.startswith(domain + "."):
                raise ValueError("rejected")
            if target not in self._scope() or not self._upstream.controllable(target):
                raise ValueError("unavailable")
            message["target"] = {"entity_id": target}
        if response:
            message["return_response"] = True
        if len(json.dumps(message, allow_nan=False)) > 262_144:
            raise ValueError("rejected")
        upstream = self._upstream
        conn = upstream._conn
        if conn is None or not self.valid():
            raise ValueError("unavailable")
        self._sent.set()
        try:
            reply = await upstream._request(conn, message, upstream._limits.service_timeout)
        except UpstreamError:
            raise ValueError("unconfirmed") from None
        if not self.valid():
            raise ValueError("unconfirmed")
        if not isinstance(reply, dict) or reply.get("type") != "result":
            raise ValueError("unconfirmed")
        if reply.get("success") is not True:
            raise _refused(reply)
        result = reply.get("result")
        if not isinstance(result, dict) or (response and "response" not in result):
            raise ValueError("unconfirmed")
        return result
