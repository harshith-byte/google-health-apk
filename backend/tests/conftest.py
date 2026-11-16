"""Shared test fixtures.

Tests run against a real Postgres database so JSONB, constraints and upserts
behave as they do in production. The schema is built by running the Alembic
migrations, so the migrations themselves are tested on every run.

TEST_DATABASE_URL is required (environment or .env) and has no default.
Everything in that database's public schema is dropped at the start of a test
session.
"""

import os
import secrets
import tempfile
from collections.abc import Iterator

from dotenv import dotenv_values

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# No credentials are committed: the database URL comes from the environment or
# from the git-ignored .env file, and the app token is generated for each run.
_dotenv = dotenv_values(os.path.join(BACKEND_DIR, "..", ".env"))
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or _dotenv.get("TEST_DATABASE_URL") or ""
if not TEST_DATABASE_URL:
    raise RuntimeError(
        "Set TEST_DATABASE_URL (in your shell or in .env) to a throwaway Postgres database "
        "whose name contains 'test'. See README.md."
    )
TEST_APP_TOKEN = secrets.token_hex(32)

# Configuration must be in the environment before the app is imported.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_TOKEN"] = TEST_APP_TOKEN
# Tests must never read or clean a real photo folder.
os.environ["PHOTO_DIR"] = tempfile.mkdtemp(prefix="health-tracker-test-photos-")

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine, create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402


def alembic_config() -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    return cfg


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    if "test" not in TEST_DATABASE_URL.rsplit("/", 1)[-1]:
        raise RuntimeError(
            "Refusing to run: TEST_DATABASE_URL must name a database containing 'test', "
            "because the test session drops everything in it."
        )
    engine = create_engine(TEST_DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after each test, even if the code under test commits."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    """An HTTP client with no token. Requests share the test's database session."""

    def override_session() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_APP_TOKEN}"}
