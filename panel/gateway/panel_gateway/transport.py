"""Upstream transport: one text-frame WebSocket to an HA-compatible endpoint."""

from __future__ import annotations

from typing import Protocol

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed


class Connection(Protocol):
    async def send(self, text: str) -> None: ...

    async def recv(self) -> str: ...

    async def close(self) -> None: ...


class Transport(Protocol):
    async def connect(self, url: str) -> Connection: ...


class _WsConnection:
    """Adapts websockets; a native socket closure surfaces as ``ConnectionError``."""

    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws

    async def send(self, text: str) -> None:
        try:
            await self._ws.send(text)
        except ConnectionClosed as exc:
            raise ConnectionError("upstream closed") from exc

    async def recv(self) -> str:
        try:
            frame = await self._ws.recv()
        except ConnectionClosed as exc:
            raise ConnectionError("upstream closed") from exc
        if not isinstance(frame, str):
            raise ConnectionError("binary frame from upstream")
        return frame

    async def close(self) -> None:
        await self._ws.close()


class WebSocketsTransport:
    """Production transport. Constructed only from explicit configuration."""

    def __init__(self, max_size: int, open_timeout: float) -> None:
        self._max_size = max_size
        self._open_timeout = open_timeout

    async def connect(self, url: str) -> Connection:
        ws = await connect(
            url,
            max_size=self._max_size,
            open_timeout=self._open_timeout,
            ping_interval=None,
        )
        return _WsConnection(ws)
