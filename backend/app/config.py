"""Application settings, read from environment variables or a .env file."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(
        description="SQLAlchemy URL, e.g. postgresql+psycopg://user:pass@localhost:5432/health"
    )
    # The single bearer token the Android app sends. Long enough to resist guessing.
    app_token: str = Field(min_length=32)

    # Model names are configuration, never hard-coded (see CLAUDE.md).
    recogniser_model: str = "claude-haiku-5-5"
    review_model: str = "claude-sonnet-5-5"


@lru_cache
def get_settings() -> Settings:
    return Settings()
