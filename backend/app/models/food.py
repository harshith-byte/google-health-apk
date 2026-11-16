"""Foods, meals and favourites."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, JsonType, in_list


class FoodSource(StrEnum):
    OFF = "off"  # Open Food Facts
    USDA = "usda"  # USDA FoodData Central
    CUSTOM = "custom"  # entered by hand


class MealType(StrEnum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    DINNER = "dinner"
    SNACK = "snack"


class InputMethod(StrEnum):
    BARCODE = "barcode"
    PHOTO = "photo"
    TEXT = "text"
    REPEAT = "repeat"
    MANUAL = "manual"


class FoodItem(CreatedAtMixin, Base):
    """Local cache of every food that has been looked up.

    Nutrition values here are the only source of calories and macros in the
    system. The model never supplies them.
    """

    __tablename__ = "food_item"
    __table_args__ = (
        UniqueConstraint("source", "source_ref"),
        CheckConstraint(in_list("source", FoodSource), name="source_valid"),
        CheckConstraint(
            "kcal_100g >= 0 AND protein_100g >= 0 AND carbs_100g >= 0 AND fat_100g >= 0",
            name="nutrition_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    # Barcode for Open Food Facts, FDC id for USDA, null for custom foods.
    source_ref: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    brand: Mapped[str | None] = mapped_column(String(255))
    kcal_100g: Mapped[float] = mapped_column(Float)
    protein_100g: Mapped[float] = mapped_column(Float)
    carbs_100g: Mapped[float] = mapped_column(Float)
    fat_100g: Mapped[float] = mapped_column(Float)
    default_serving_g: Mapped[float | None] = mapped_column(Float)


class Meal(CreatedAtMixin, Base):
    __tablename__ = "meal"
    __table_args__ = (
        CheckConstraint(in_list("meal_type", MealType), name="meal_type_valid"),
        CheckConstraint(in_list("input_method", InputMethod), name="input_method_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    eaten_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    meal_type: Mapped[str] = mapped_column(String(16))
    input_method: Mapped[str] = mapped_column(String(16))
    photo_path: Mapped[str | None] = mapped_column(String(512))
    note: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["MealItem"]] = relationship(
        back_populates="meal", cascade="all, delete-orphan", order_by="MealItem.id"
    )


class MealItem(Base):
    """One food within a meal.

    Nutrition values are copied in at log time so later edits to food_item do
    not rewrite history. ai_estimated_grams keeps the model's original guess so
    recognition accuracy can be measured.
    """

    __tablename__ = "meal_item"
    __table_args__ = (CheckConstraint("grams > 0", name="grams_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    meal_id: Mapped[int] = mapped_column(ForeignKey("meal.id", ondelete="CASCADE"), index=True)
    food_item_id: Mapped[int] = mapped_column(ForeignKey("food_item.id", ondelete="RESTRICT"))
    grams: Mapped[float] = mapped_column(Float)
    kcal: Mapped[float] = mapped_column(Float)
    protein_g: Mapped[float] = mapped_column(Float)
    carbs_g: Mapped[float] = mapped_column(Float)
    fat_g: Mapped[float] = mapped_column(Float)
    ai_estimated_grams: Mapped[float | None] = mapped_column(Float)

    meal: Mapped[Meal] = relationship(back_populates="items")
    food_item: Mapped[FoodItem] = relationship()


class FavouriteMeal(CreatedAtMixin, Base):
    """A saved meal for one-tap repeats. items is a list of {food_item_id, grams}."""

    __tablename__ = "favourite_meal"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    items: Mapped[list[dict[str, Any]]] = mapped_column(JsonType)
