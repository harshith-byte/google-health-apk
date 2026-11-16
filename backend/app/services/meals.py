"""Meals and favourites.

Calories and macros are always computed here from food_item values. Nothing in
this module accepts nutrition numbers from a caller.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import FavouriteMeal, FoodItem, Meal, MealItem

# How many past meals to scan when building the list of distinct recent meals.
RECENT_SCAN_LIMIT = 60


class UnknownFoodError(Exception):
    """A meal or favourite refers to food ids that are not in food_item."""

    def __init__(self, missing_ids: list[int]) -> None:
        super().__init__(f"Unknown food_item ids: {missing_ids}")
        self.missing_ids = missing_ids


@dataclass(frozen=True)
class Nutrition:
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


@dataclass(frozen=True)
class ItemRequest:
    food_item_id: int
    grams: float
    ai_estimated_grams: float | None = None


@dataclass(frozen=True)
class FavouriteItemView:
    """One item of a favourite, priced with the food's current nutrition values."""

    food_item_id: int
    name: str
    brand: str | None
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


@dataclass(frozen=True)
class FavouriteView:
    id: int
    name: str
    items: list[FavouriteItemView]


def nutrition_for(food: FoodItem, grams: float) -> Nutrition:
    """Nutrition for a portion, from the food's per-100 g values."""
    factor = grams / 100
    return Nutrition(
        kcal=round(food.kcal_100g * factor, 2),
        protein_g=round(food.protein_100g * factor, 2),
        carbs_g=round(food.carbs_100g * factor, 2),
        fat_g=round(food.fat_100g * factor, 2),
    )


def _load_foods(session: Session, food_ids: set[int]) -> dict[int, FoodItem]:
    """Fetch foods by id, raising UnknownFoodError if any id does not exist."""
    foods = {
        food.id: food for food in session.scalars(select(FoodItem).where(FoodItem.id.in_(food_ids)))
    }
    missing = sorted(food_ids - foods.keys())
    if missing:
        raise UnknownFoodError(missing)
    return foods


def _with_items():
    return selectinload(Meal.items).selectinload(MealItem.food_item)


# --- meals -------------------------------------------------------------------


def create_meal(
    session: Session,
    *,
    eaten_at: datetime,
    meal_type: str,
    input_method: str,
    note: str | None,
    items: list[ItemRequest],
    photo_id: str | None = None,
) -> Meal:
    """Save a meal. Nutrition values are copied in from food_item at this moment.

    photo_id must already have been checked to name a stored photo.
    """
    foods = _load_foods(session, {item.food_item_id for item in items})
    meal = Meal(
        eaten_at=eaten_at,
        meal_type=meal_type,
        input_method=input_method,
        note=note,
        photo_path=photo_id,
    )
    for item in items:
        food = foods[item.food_item_id]
        nutrition = nutrition_for(food, item.grams)
        meal.items.append(
            MealItem(
                food_item=food,
                grams=item.grams,
                kcal=nutrition.kcal,
                protein_g=nutrition.protein_g,
                carbs_g=nutrition.carbs_g,
                fat_g=nutrition.fat_g,
                ai_estimated_grams=item.ai_estimated_grams,
            )
        )
    session.add(meal)
    session.flush()
    return meal


def meals_on_day(session: Session, day: date, tz: ZoneInfo) -> list[Meal]:
    """Meals eaten on a calendar day in the given time zone, earliest first."""
    # Both bounds are local midnights, so days with a clock change are 23 or 25 hours long.
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return list(
        session.scalars(
            select(Meal)
            .where(Meal.eaten_at >= start, Meal.eaten_at < end)
            .options(_with_items())
            .order_by(Meal.eaten_at, Meal.id)
        )
    )


def delete_meal(session: Session, meal_id: int) -> bool:
    """Delete a meal and its items. Returns False if there is no such meal."""
    meal = session.get(Meal, meal_id)
    if meal is None:
        return False
    session.delete(meal)
    session.flush()
    return True


def recent_distinct_meals(session: Session, limit: int = 10) -> list[Meal]:
    """The latest meals, newest first, skipping repeats of the same foods and amounts."""
    candidates = session.scalars(
        select(Meal)
        .options(_with_items())
        .order_by(Meal.eaten_at.desc(), Meal.id.desc())
        .limit(RECENT_SCAN_LIMIT)
    )
    seen: set[tuple[tuple[int, float], ...]] = set()
    distinct: list[Meal] = []
    for meal in candidates:
        signature = tuple(sorted((item.food_item_id, item.grams) for item in meal.items))
        if signature in seen:
            continue
        seen.add(signature)
        distinct.append(meal)
        if len(distinct) == limit:
            break
    return distinct


# --- favourites --------------------------------------------------------------


def _favourite_view(favourite: FavouriteMeal, foods: dict[int, FoodItem]) -> FavouriteView:
    items = []
    for entry in favourite.items:
        food = foods.get(entry["food_item_id"])
        if food is None:
            # The food no longer exists; leave the item out and keep the rest usable.
            continue
        nutrition = nutrition_for(food, entry["grams"])
        items.append(
            FavouriteItemView(
                food_item_id=food.id,
                name=food.name,
                brand=food.brand,
                grams=entry["grams"],
                kcal=nutrition.kcal,
                protein_g=nutrition.protein_g,
                carbs_g=nutrition.carbs_g,
                fat_g=nutrition.fat_g,
            )
        )
    return FavouriteView(id=favourite.id, name=favourite.name, items=items)


def create_favourite(session: Session, *, name: str, items: list[ItemRequest]) -> FavouriteView:
    foods = _load_foods(session, {item.food_item_id for item in items})
    favourite = FavouriteMeal(
        name=name,
        items=[{"food_item_id": item.food_item_id, "grams": item.grams} for item in items],
    )
    session.add(favourite)
    session.flush()
    return _favourite_view(favourite, foods)


def list_favourites(session: Session) -> list[FavouriteView]:
    favourites = list(session.scalars(select(FavouriteMeal).order_by(FavouriteMeal.name)))
    food_ids = {entry["food_item_id"] for favourite in favourites for entry in favourite.items}
    foods: dict[int, FoodItem] = {}
    if food_ids:
        rows = session.scalars(select(FoodItem).where(FoodItem.id.in_(food_ids)))
        foods = {food.id: food for food in rows}
    return [_favourite_view(favourite, foods) for favourite in favourites]


def delete_favourite(session: Session, favourite_id: int) -> bool:
    """Delete a favourite. Returns False if there is no such favourite."""
    favourite = session.get(FavouriteMeal, favourite_id)
    if favourite is None:
        return False
    session.delete(favourite)
    session.flush()
    return True
