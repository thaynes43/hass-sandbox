"""A single Home request's scoped state and fixed service capabilities.

Handlers construct typed service data after validating their own intent schema.
No service, target, relay command or service data is derived by the HTTP router.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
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


_RULE = re.compile(r"FREQ=(?:DAILY|WEEKLY|MONTHLY|YEARLY)(?:;[A-Z]{2,10}=[A-Z0-9,+-]{1,120}){0,8}")


# What a person can type is limited in the form. A longer text of the calendar goes back unchanged.
_MAX_TEXT = 65_536


def _calendar_fields(event: object) -> bool:
    return (
        type(event) is dict and event.keys() == {"dtstart", "dtend", "summary", "description", "location"}
        and all(type(value) is str and len(value) <= _MAX_TEXT for value in event.values())
    )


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
    # What this card declares in RETURNS. Most declare nothing.
    _returns: frozenset[tuple[str, str]] = frozenset()
    _enabled: Callable[[], bool] = lambda: False
    _owed: list[Callable[[CardContext], Awaitable[None]]] = field(default_factory=list)

    @property
    def dispatched(self) -> bool:
        return self._sent.is_set()

    def valid(self) -> bool:
        return self._valid() and self._upstream.generation == self._generation

    def goes(self) -> None:
        """Something goes out on another line than the one to HA. From here on nobody can say that it was not sent."""
        self._sent.set()

    def owe(self, give_back: Callable[[CardContext], Awaitable[None]]) -> None:
        """Before a request takes something that every display shares: how to give it back.

        It runs once after the request, however that ended, and before another display gets its turn. This is the
        one thing that outlives the display, so it gets a context that no view stands behind: that one holds no
        reading, ``peek`` asks HA, and it can send only what the card declares in ``RETURNS``.
        """
        if not self._returns:
            raise ValueError("rejected")
        self._owed.append(give_back)

    @property
    def owes(self) -> bool:
        return bool(self._owed)

    async def settle(self) -> None:
        while self._owed:
            await self._owed.pop()(self)

    def afterwards(self) -> CardContext:
        """The connection to HA can be a new one each time, so this is asked for anew at each step."""
        return replace(
            self, _valid=self._enabled, _generation=self._upstream.generation, _services=self._returns,
            _sources=frozenset(), _fields={}, _targets=frozenset(), _owed=[],
        )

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
        *, onward: bool = False,
    ) -> None:
        """Change one HA identity. A deletion of a date may take every later one with it."""
        if (
            type(uid) is not str or not re.fullmatch(r"[!-~]{1,512}", uid)
            or (recurrence_id is not None and (
                type(recurrence_id) is not str or not re.fullmatch(r"[!-~]{1,512}", recurrence_id)
            ))
            or (onward is not False and (onward is not True or action != "delete" or recurrence_id is None))
        ):
            raise ValueError("rejected")
        message: dict[str, Any] = {"uid": uid}
        if recurrence_id is not None:
            message["recurrence_id"] = recurrence_id
        if onward:
            message["recurrence_range"] = "THISANDFUTURE"
        if action == "delete" and event is None:
            await self._calendar_event(target, 2, "delete", message)
        elif action == "edit" and _calendar_fields(event):
            await self._calendar_event(target, 4, "update", {**message, "event": event})
        else:
            raise ValueError("rejected")

    async def add_calendar_series(self, target: str, event: dict[str, str], rule: str) -> None:
        """Create a repeating event, which the create_event service cannot do."""
        if not _calendar_fields(event) or type(rule) is not str or not _RULE.fullmatch(rule):
            raise ValueError("rejected")
        await self._calendar_event(target, 1, "create", {"event": {**event, "rrule": rule}})

    async def _calendar_event(self, target: str, bit: int, command: str, data: dict[str, Any]) -> None:
        if (
            type(target) is not str or target not in self._targets or not target.startswith("calendar.")
            or "supported_features" not in self._fields.get(target, ())
        ):
            raise ValueError("rejected")
        upstream = self._upstream
        conn = upstream._conn
        if conn is None or target not in self._scope() or not upstream.controllable(target):
            raise ValueError("unavailable")
        flags = self.attributes.get(target, {}).get("supported_features")
        if type(flags) is not int or flags < 0 or not flags & bit:
            raise ValueError("rejected")
        message = {"type": f"calendar/event/{command}", "entity_id": target, **data}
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
