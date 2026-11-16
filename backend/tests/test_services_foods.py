"""Food service behaviour that the endpoint tests cannot reach."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients.base import FoodData
from app.models import FoodItem
from app.services import foods as food_service

NUTELLA = FoodData(
    source="off",
    source_ref="3017624010701",
    name="Nutella",
    brand="Ferrero",
    kcal_100g=539,
    protein_100g=6.3,
    carbs_100g=57.5,
    fat_100g=30.9,
    default_serving_g=15,
)


def count_foods(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(FoodItem))


def pretend_the_first_cache_check_misses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate another request inserting the food just after this one looked for it."""
    real_find = food_service._find_cached
    calls = {"count": 0}

    def find(session: Session, source: str, source_ref: str) -> FoodItem | None:
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return real_find(session, source, source_ref)

    monkeypatch.setattr(food_service, "_find_cached", find)


def test_caching_a_new_food_stores_it(session: Session) -> None:
    item = food_service._get_or_cache_food(session, NUTELLA)
    assert item.id is not None
    assert item.name == "Nutella"
    assert count_foods(session) == 1


def test_caching_the_same_food_twice_returns_the_same_row(session: Session) -> None:
    first = food_service._get_or_cache_food(session, NUTELLA)
    second = food_service._get_or_cache_food(session, NUTELLA)
    assert second.id == first.id
    assert count_foods(session) == 1


def test_a_food_cached_by_a_concurrent_request_is_reused(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = food_service._get_or_cache_food(session, NUTELLA)
    pretend_the_first_cache_check_misses(monkeypatch)

    item = food_service._get_or_cache_food(session, NUTELLA)

    assert item.id == existing.id
    assert count_foods(session) == 1


def test_a_failed_duplicate_insert_does_not_undo_earlier_work(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The savepoint must protect whatever the request did before the clash."""
    food_service._get_or_cache_food(session, NUTELLA)
    earlier = food_service.create_custom(
        session,
        name="Saved before the clash",
        brand=None,
        kcal_100g=100,
        protein_100g=5,
        carbs_100g=10,
        fat_100g=3,
        default_serving_g=None,
    )
    pretend_the_first_cache_check_misses(monkeypatch)

    food_service._get_or_cache_food(session, NUTELLA)

    session.expire_all()
    assert session.get(FoodItem, earlier.id) is not None
    assert count_foods(session) == 2


def test_an_insert_failure_that_is_not_a_duplicate_is_raised(session: Session) -> None:
    """Bad data must surface as an error, not be mistaken for a concurrent insert."""
    invalid = FoodData(
        source="off",
        source_ref="12345678",
        name="Negative energy",
        brand=None,
        kcal_100g=-5,
        protein_100g=1,
        carbs_100g=1,
        fat_100g=1,
    )
    with pytest.raises(IntegrityError):
        food_service._get_or_cache_food(session, invalid)
    assert count_foods(session) == 0
