"""FastAPI application entry point."""

from fastapi import FastAPI

from app.api import protected_router, public_router
from app.config import get_settings


def create_app() -> FastAPI:
    # Fail at startup, not on the first request, if configuration is missing.
    get_settings()

    app = FastAPI(title="Health Tracker API", version="0.1.0")
    app.include_router(public_router)
    app.include_router(protected_router)
    return app


app = create_app()
