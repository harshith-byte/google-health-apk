"""Schema behaviour: constraints, cascades and JSON round-trips."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    DailySummary,
    FavouriteMeal,
    FoodItem,
    Goal,
    HealthDatapoint,
    Insight,
    LlmCall,
    Meal,
    MealItem,
    OAuthToken,
    Review,
)


def make_food(**overrides: object) -> FoodItem:
    values: dict[str, object] = {
        "source": "off",
        "source_ref": "4001234567890",
        "name": "Oat flakes",
        "kcal_100g": 372.0,
        "protein_100g": 13.5,
        "carbs_100g": 58.7,
        "fat_100g": 7.0,
    }
    values.update(overrides)
    return FoodItem(**values)


def make_meal(food: FoodItem) -> Meal:
    return Meal(
        eaten_at=datetime(2026, 11, 16, 8, 30, tzinfo=UTC),
        meal_type="breakfast",
        input_method="barcode",
        items=[
            MealItem(food_item=food, grams=60, kcal=223.2, protein_g=8.1, carbs_g=35.2, fat_g=4.2)
        ],
    )


def test_meal_with_items_round_trips(session: Session) -> None:
    food = make_food()
    meal = make_meal(food)
    session.add(meal)
    session.flush()
    session.expire_all()

    loaded = session.get(Meal, meal.id)
    assert loaded is not None
    assert loaded.eaten_at == datetime(2026, 11, 16, 8, 30, tzinfo=UTC)
    assert len(loaded.items) == 1
    assert loaded.items[0].food_item.name == "Oat flakes"
    assert loaded.items[0].ai_estimated_grams is None
    assert loaded.created_at is not None


def test_deleting_a_meal_deletes_its_items(session: Session) -> None:
    meal = make_meal(make_food())
    session.add(meal)
    session.flush()

    session.delete(meal)
    session.flush()

    assert session.scalar(select(func.count()).select_from(MealItem)) == 0
    # The food stays in the cache.
    assert session.scalar(select(func.count()).select_from(FoodItem)) == 1


def test_a_food_used_in_a_meal_cannot_be_deleted(session: Session) -> None:
    food = make_food()
    session.add(make_meal(food))
    session.flush()

    session.delete(food)
    with pytest.raises(IntegrityError):
        session.flush()


def test_the_same_barcode_cannot_be_cached_twice(session: Session) -> None:
    session.add_all([make_food(), make_food(name="Duplicate")])
    with pytest.raises(IntegrityError):
        session.flush()


def test_several_custom_foods_without_a_source_ref_are_allowed(session: Session) -> None:
    session.add_all(
        [
            make_food(source="custom", source_ref=None, name="Home dal"),
            make_food(source="custom", source_ref=None, name="Home curry"),
        ]
    )
    session.flush()


@pytest.mark.parametrize(
    "bad_values",
    [
        {"source": "invented"},
        {"kcal_100g": -1.0},
    ],
)
def test_invalid_food_is_rejected(session: Session, bad_values: dict[str, object]) -> None:
    session.add(make_food(**bad_values))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize(
    "bad_values",
    [
        {"meal_type": "brunch"},
        {"input_method": "telepathy"},
    ],
)
def test_invalid_meal_is_rejected(session: Session, bad_values: dict[str, object]) -> None:
    values: dict[str, object] = {
        "eaten_at": datetime(2026, 11, 16, 12, 0, tzinfo=UTC),
        "meal_type": "lunch",
        "input_method": "text",
    }
    values.update(bad_values)
    session.add(Meal(**values))
    with pytest.raises(IntegrityError):
        session.flush()


def test_meal_item_grams_must_be_positive(session: Session) -> None:
    meal = make_meal(make_food())
    meal.items[0].grams = 0
    session.add(meal)
    with pytest.raises(IntegrityError):
        session.flush()


def test_health_datapoint_is_unique_per_type_and_start(session: Session) -> None:
    start = datetime(2026, 11, 15, 23, 10, tzinfo=UTC)
    session.add(HealthDatapoint(data_type="sleep", start_time=start, value={"minutes": 431}))
    session.flush()

    session.add(HealthDatapoint(data_type="sleep", start_time=start, value={"minutes": 440}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_health_datapoint_json_round_trips(session: Session) -> None:
    value = {"minutes": 431, "stages": {"deep": 62, "rem": 95}, "tags": ["main"]}
    point = HealthDatapoint(
        data_type="sleep", start_time=datetime(2026, 11, 15, 23, 10, tzinfo=UTC), value=value
    )
    session.add(point)
    session.flush()
    session.expire_all()

    assert session.get(HealthDatapoint, point.id).value == value


def test_daily_summary_defaults_and_nullable_metrics(session: Session) -> None:
    session.add(DailySummary(date=date(2026, 11, 15)))
    session.flush()
    session.expire_all()

    summary = session.get(DailySummary, date(2026, 11, 15))
    assert summary.meals_logged == 0
    assert summary.steps is None
    assert summary.updated_at is not None


def test_goal_needs_at_least_one_bound(session: Session) -> None:
    session.add(Goal(metric="kcal", valid_from=date(2026, 11, 1)))
    with pytest.raises(IntegrityError):
        session.flush()


def test_goal_min_cannot_exceed_max(session: Session) -> None:
    session.add(Goal(metric="kcal", min_value=2500, max_value=2000, valid_from=date(2026, 11, 1)))
    with pytest.raises(IntegrityError):
        session.flush()


def test_goal_history_is_kept_per_metric(session: Session) -> None:
    session.add_all(
        [
            Goal(metric="kcal", min_value=2000, max_value=2400, valid_from=date(2026, 11, 1)),
            Goal(metric="kcal", min_value=2200, max_value=2600, valid_from=date(2026, 12, 1)),
            Goal(metric="protein_g", min_value=120, valid_from=date(2026, 11, 1)),
        ]
    )
    session.flush()
    assert session.scalar(select(func.count()).select_from(Goal)) == 3


def test_one_review_per_week(session: Session) -> None:
    week = date(2026, 11, 9)
    session.add(Review(week_start=week, text="First", suggestions=[]))
    session.flush()

    session.add(Review(week_start=week, text="Second", suggestions=[]))
    with pytest.raises(IntegrityError):
        session.flush()


def test_one_insight_per_check_per_week(session: Session) -> None:
    week = date(2026, 11, 9)
    session.add(Insight(week_start=week, check_name="sleep_vs_baseline", payload={"n_days": 7}))
    session.flush()

    session.add(Insight(week_start=week, check_name="sleep_vs_baseline", payload={"n_days": 6}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_remaining_tables_accept_a_row(session: Session) -> None:
    session.add_all(
        [
            FavouriteMeal(name="Usual breakfast", items=[{"food_item_id": 1, "grams": 60}]),
            OAuthToken(provider="google_health", refresh_token_encrypted="ciphertext"),
            LlmCall(
                purpose="recognise",
                model="claude-haiku-5-5",
                input_tokens=2000,
                output_tokens=500,
                cost_usd=Decimal("0.000450"),
            ),
        ]
    )
    session.flush()
    session.expire_all()

    call = session.scalars(select(LlmCall)).one()
    assert call.cost_usd == Decimal("0.000450")
