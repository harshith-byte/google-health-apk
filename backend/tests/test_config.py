import pytest
from pydantic import ValidationError

from app.config import Settings


def test_short_app_token_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://x/y", app_token="too-short")


def test_model_names_come_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://x/y",
        app_token="a" * 32,
        recogniser_model="some-other-model",
    )
    assert settings.recogniser_model == "some-other-model"
    assert settings.review_model == "claude-sonnet-5-5"


@pytest.mark.parametrize("token", ["", "a" * 31])
def test_app_token_below_32_characters_is_rejected(token: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://x/y", app_token=token)


def test_app_token_of_exactly_32_characters_is_accepted() -> None:
    settings = Settings(_env_file=None, database_url="postgresql+psycopg://x/y", app_token="a" * 32)
    assert settings.app_token == "a" * 32


def test_missing_app_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_TOKEN", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://x/y")


def test_none_app_token_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://x/y", app_token=None)
