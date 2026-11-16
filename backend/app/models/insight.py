"""Computed insights and weekly reviews."""

from datetime import date
from typing import Any

from sqlalchemy import Date, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, JsonType


class Insight(CreatedAtMixin, Base):
    """A finding computed by code for one week, with the numbers behind it."""

    __tablename__ = "insight"
    __table_args__ = (UniqueConstraint("week_start", "check_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[date] = mapped_column(Date)
    check_name: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType)


class Review(CreatedAtMixin, Base):
    """The weekly review written by the agent, and the user's rating of each suggestion."""

    __tablename__ = "review"

    id: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, unique=True)
    text: Mapped[str] = mapped_column(Text)
    suggestions: Mapped[list[dict[str, Any]]] = mapped_column(JsonType)
    feedback: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
