"""SQLAlchemy models. Import every model here so Alembic sees the full schema."""

from app.models.base import Base
from app.models.food import (
    FavouriteMeal,
    FoodItem,
    FoodSource,
    InputMethod,
    Meal,
    MealItem,
    MealType,
)
from app.models.health import DailySummary, Goal, HealthDatapoint
from app.models.insight import Insight, Review
from app.models.system import LlmCall, OAuthToken

__all__ = [
    "Base",
    "DailySummary",
    "FavouriteMeal",
    "FoodItem",
    "FoodSource",
    "Goal",
    "HealthDatapoint",
    "InputMethod",
    "Insight",
    "LlmCall",
    "Meal",
    "MealItem",
    "MealType",
    "OAuthToken",
    "Review",
]
