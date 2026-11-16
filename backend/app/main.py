"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api import protected_router, public_router
from app.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # One shared HTTP client for all outside services. The timeout keeps a slow
    # upstream from hanging a request to this API.
    app.state.http = httpx.Client(timeout=httpx.Timeout(10.0, connect=5.0))
    try:
        yield
    finally:
        app.state.http.close()


def create_app() -> FastAPI:
    # Fail at startup, not on the first request, if configuration is missing.
    get_settings()

    app = FastAPI(title="Health Tracker API", version="0.1.0", lifespan=lifespan)
    app.include_router(public_router)
    app.include_router(protected_router)
    return app


app = create_app()
