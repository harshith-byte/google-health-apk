"""OAuth tokens and the log of model calls."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin


class OAuthToken(Base):
    """Refresh token for an outside provider. The token is stored encrypted, never in plain text."""

    __tablename__ = "oauth_token"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), unique=True)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text)
    scopes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LlmCall(CreatedAtMixin, Base):
    """One row per Claude API call, so real spend can be tracked."""

    __tablename__ = "llm_call"

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(32), index=True)
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    # Null when the model's price is not known, so unknown is never recorded as free.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
