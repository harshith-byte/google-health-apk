"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api import protected_router, public_router
from app.config import get_settings
from app.services.photos import delete_old_drafts

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # One shared HTTP client for all outside services. The timeout keeps a slow
    # upstream from hanging a request to this API.
    app.state.http = httpx.Client(timeout=httpx.Timeout(10.0, connect=5.0))
    # Photos that were recognised but never saved as a meal are abandoned drafts.
    # (From M3 this should also run on the scheduler, not only at startup.)
    deleted = delete_old_drafts(get_settings().photo_dir)
    if deleted:
        logger.info("Deleted %d abandoned draft photo(s)", deleted)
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
