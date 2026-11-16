"""The migrations must produce exactly the schema the models describe."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

from app.models import Base

EXPECTED_TABLES = {
    "food_item",
    "meal",
    "meal_item",
    "favourite_meal",
    "health_datapoint",
    "daily_summary",
    "goal",
    "insight",
    "review",
    "oauth_token",
    "llm_call",
}


def test_migrations_create_every_table(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
    assert tables == EXPECTED_TABLES


def test_models_and_migrations_agree(engine: Engine) -> None:
    """Fails when a model changes without a matching migration."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        differences = compare_metadata(context, Base.metadata)
    assert differences == []
