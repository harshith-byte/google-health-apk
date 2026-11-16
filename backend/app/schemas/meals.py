"""Request and response models for meals and favourites."""

from datetime import date, datetime

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from app.models import InputMethod, Meal, MealType
from app.schemas.foods import FoodOut
from app.services.photos import PHOTO_ID_PATTERN
from app.services.recognition import Draft

MAX_GRAMS = 5000
MAX_ITEMS = 50


class Totals(BaseModel):
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float

    @classmethod
    def of(cls, items: list) -> "Totals":
        """Sum any objects that carry kcal, protein_g, carbs_g and fat_g."""
        return cls(
            kcal=round(sum(item.kcal for item in items), 2),
            protein_g=round(sum(item.protein_g for item in items), 2),
            carbs_g=round(sum(item.carbs_g for item in items), 2),
            fat_g=round(sum(item.fat_g for item in items), 2),
        )


# --- meals -------------------------------------------------------------------


class MealItemIn(BaseModel):
    food_item_id: int
    grams: float = Field(gt=0, le=MAX_GRAMS)
    # The model's original estimate, when the item came from photo or text
    # recognition. Kept to measure how accurate recognition is.
    ai_estimated_grams: float | None = Field(default=None, gt=0, le=MAX_GRAMS)


class MealIn(BaseModel):
    # Must carry a UTC offset, so the day a meal belongs to is never ambiguous.
    eaten_at: AwareDatetime
    meal_type: MealType
    input_method: InputMethod
    note: str | None = Field(default=None, max_length=1000)
    # The photo_id returned by POST /meals/recognize, when the meal came from a photo.
    photo_id: str | None = Field(default=None, pattern=PHOTO_ID_PATTERN)
    items: list[MealItemIn] = Field(min_length=1, max_length=MAX_ITEMS)


class MealItemOut(BaseModel):
    id: int
    food_item_id: int
    name: str
    brand: str | None
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    ai_estimated_grams: float | None


class MealOut(BaseModel):
    id: int
    eaten_at: datetime
    meal_type: str
    input_method: str
    note: str | None
    photo_id: str | None
    items: list[MealItemOut]
    totals: Totals

    @classmethod
    def from_meal(cls, meal: Meal) -> "MealOut":
        return cls(
            id=meal.id,
            eaten_at=meal.eaten_at,
            meal_type=meal.meal_type,
            input_method=meal.input_method,
            note=meal.note,
            photo_id=meal.photo_path,
            items=[
                MealItemOut(
                    id=item.id,
                    food_item_id=item.food_item_id,
                    name=item.food_item.name,
                    brand=item.food_item.brand,
                    grams=item.grams,
                    kcal=item.kcal,
                    protein_g=item.protein_g,
                    carbs_g=item.carbs_g,
                    fat_g=item.fat_g,
                    ai_estimated_grams=item.ai_estimated_grams,
                )
                for item in meal.items
            ],
            totals=Totals.of(meal.items),
        )


class MealsForDayOut(BaseModel):
    date: date
    meals: list[MealOut]
    totals: Totals


# --- recognition -------------------------------------------------------------


class DraftItemOut(BaseModel):
    name: str
    # The model's estimate. Show it with a "~" and let the user correct it.
    estimated_grams: float
    confidence: str
    # True when the app should highlight the item: the model was unsure, or no
    # matching food was found.
    low_confidence: bool
    # Best match in the food database, or null when the user must search or add
    # a custom food. Calories and macros come from this, never from the model.
    match: FoodOut | None
    alternatives: list[FoodOut]


class RecogniseOut(BaseModel):
    """A draft for the Confirm screen. Nothing has been saved as a meal."""

    # Pass this back as photo_id in POST /meals. Null for text-only recognition.
    photo_id: str | None
    items: list[DraftItemOut]
    # False when the online food database could not be searched.
    remote_ok: bool

    @classmethod
    def from_draft(cls, draft: Draft, photo_id: str | None) -> "RecogniseOut":
        return cls(
            photo_id=photo_id,
            items=[
                DraftItemOut(
                    name=item.name,
                    estimated_grams=item.estimated_grams,
                    confidence=item.confidence,
                    low_confidence=item.low_confidence,
                    match=FoodOut.model_validate(item.match) if item.match else None,
                    alternatives=[FoodOut.model_validate(food) for food in item.alternatives],
                )
                for item in draft.items
            ],
            remote_ok=draft.remote_ok,
        )


# --- favourites --------------------------------------------------------------


class FavouriteItemIn(BaseModel):
    food_item_id: int
    grams: float = Field(gt=0, le=MAX_GRAMS)


class FavouriteIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    items: list[FavouriteItemIn] = Field(min_length=1, max_length=MAX_ITEMS)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class FavouriteItemOut(BaseModel):
    food_item_id: int
    name: str
    brand: str | None
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


class FavouriteOut(BaseModel):
    id: int
    name: str
    items: list[FavouriteItemOut]
    totals: Totals


class FavouritesOut(BaseModel):
    favourites: list[FavouriteOut]
    # The latest distinct meals, for one-tap repeats.
    recent: list[MealOut]
