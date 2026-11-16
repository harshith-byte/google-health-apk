"""Application settings, read from environment variables or a .env file."""

from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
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

    # IANA time zone used to decide which calendar day a meal belongs to.
    local_timezone: str = "UTC"

    # Free key from https://fdc.nal.usda.gov/api-key-signup. Without it, food
    # search only covers foods already cached locally.
    usda_api_key: str | None = None
    # Open Food Facts asks every app to identify itself: name/version (contact).
    off_user_agent: str = "HealthTracker/0.1"

    # Key for the Claude API. Without it, photo and text recognition is switched off.
    anthropic_api_key: str | None = None
    # Model names are configuration, never hard-coded (see CLAUDE.md).
    recogniser_model: str = "claude-haiku-5-5"
    review_model: str = "claude-sonnet-5-5"

    # Where uploaded food photos are kept. Personal data: never inside the repo's
    # tracked files.
    photo_dir: Path = Path("data/photos")

    @field_validator("local_timezone")
    @classmethod
    def _timezone_must_exist(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Unknown time zone: {value!r}") from exc
        return value

    @field_validator("usda_api_key", "anthropic_api_key")
    @classmethod
    def _blank_or_placeholder_means_no_key(cls, value: str | None) -> str | None:
        """Treat an empty value, or an unfilled <placeholder> from .env.example, as no key."""
        if value is None:
            return None
        value = value.strip()
        if not value or (value.startswith("<") and value.endswith(">")):
            return None
        return value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.local_timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
