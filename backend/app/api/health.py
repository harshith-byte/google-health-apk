"""Liveness and token checks."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import get_session

public_router = APIRouter(tags=["health"])
protected_router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str


@public_router.get("/health", response_model=HealthResponse)
def health(session: Session = Depends(get_session)) -> HealthResponse:
    """Used by Docker and by you to check the API and database are up."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return HealthResponse(status="ok")


@protected_router.get("/auth/check", status_code=status.HTTP_204_NO_CONTENT)
def auth_check() -> Response:
    """Lets the app confirm its token is valid. Returns 204 with no body."""
    return Response(status_code=status.HTTP_204_NO_CONTENT)
