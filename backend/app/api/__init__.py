"""Route handlers. Keep business logic in app.services."""

from fastapi import APIRouter, Depends

from app.api import foods, health, meals
from app.auth import require_token

# Routes that need no token: liveness check (and, in M3, the Google OAuth callback).
public_router = APIRouter()
public_router.include_router(health.public_router)

# Everything else requires the bearer token.
protected_router = APIRouter(dependencies=[Depends(require_token)])
protected_router.include_router(health.protected_router)
protected_router.include_router(foods.router)
protected_router.include_router(meals.router)
