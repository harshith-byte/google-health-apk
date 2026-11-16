"""Types shared by the outside-service clients."""

import math
from dataclasses import dataclass


class UpstreamError(Exception):
    """An outside service failed, timed out or returned something unusable."""


class IncompleteNutritionError(Exception):
    """The food exists upstream but lacks calories or a macro, so it cannot be logged as is."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Nutrition data is incomplete for: {name}")
        self.name = name


@dataclass(frozen=True)
class FoodData:
    """A food as returned by a nutrition database, before it is cached in food_item."""

    source: str
    source_ref: str
    name: str
    brand: str | None
    kcal_100g: float
    protein_100g: float
    carbs_100g: float
    fat_100g: float
    default_serving_g: float | None = None


def to_number(value: object) -> float | None:
    """Convert an upstream value to a non-negative finite float, or None if it is unusable.

    Community databases return numbers as numbers, as strings, or not at all.
    """
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number
