"""FastAPI factory. Requires an explicit Gateway; importing this module starts nothing."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse

from panel_gateway.gateway import Gateway


def create_app(gateway: Gateway) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await gateway.start()
        try:
            yield
        finally:
            await gateway.stop()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.websocket("/ws")
    async def panel_socket(websocket: WebSocket) -> None:
        await gateway.handle(websocket)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        status, body = gateway.health()
        return JSONResponse(body, status_code=status)

    @app.get("/metrics")
    async def metrics() -> JSONResponse:
        return JSONResponse(gateway.metrics())

    return app
