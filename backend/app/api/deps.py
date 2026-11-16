"""Shared FastAPI dependencies: the outside-service clients."""

import httpx
from fastapi import Depends, Request

from app.clients.claude import ClaudeClient
from app.clients.open_food_facts import OpenFoodFactsClient
from app.clients.usda import UsdaClient
from app.config import Settings, get_settings


def get_http_client(request: Request) -> httpx.Client:
    """The one HTTP client shared by the app, created at startup."""
    return request.app.state.http


def get_off_client(
    http: httpx.Client = Depends(get_http_client),
    settings: Settings = Depends(get_settings),
) -> OpenFoodFactsClient:
    return OpenFoodFactsClient(http, user_agent=settings.off_user_agent)


def get_usda_client(
    http: httpx.Client = Depends(get_http_client),
    settings: Settings = Depends(get_settings),
) -> UsdaClient | None:
    """None when no USDA key is configured; search then covers cached foods only."""
    if settings.usda_api_key is None:
        return None
    return UsdaClient(http, api_key=settings.usda_api_key)


def get_claude_client(
    http: httpx.Client = Depends(get_http_client),
    settings: Settings = Depends(get_settings),
) -> ClaudeClient | None:
    """None when no Claude API key is configured; recognition is then unavailable."""
    if settings.anthropic_api_key is None:
        return None
    return ClaudeClient(http, api_key=settings.anthropic_api_key)
