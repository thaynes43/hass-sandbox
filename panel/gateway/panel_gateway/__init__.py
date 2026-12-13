"""ASGI entry point for gateway scaffold smoke tests."""

from fastapi import FastAPI

app = FastAPI(openapi_url=None)
