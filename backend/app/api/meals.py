"""Meal and favourite endpoints."""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.schemas.meals import (
    FavouriteIn,
    FavouriteItemOut,
    FavouriteOut,
    FavouritesOut,
    MealIn,
    MealOut,
    MealsForDayOut,
    Totals,
)
from app.services import meals as meal_service
from app.services.meals import FavouriteView, ItemRequest, UnknownFoodError

router = APIRouter(tags=["meals"])


def _unknown_food(exc: UnknownFoodError) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail=f"Unknown food_item_id: {', '.join(str(i) for i in exc.missing_ids)}",
    )


def _favourite_out(view: FavouriteView) -> FavouriteOut:
    return FavouriteOut(
        id=view.id,
        name=view.name,
        items=[FavouriteItemOut(**vars(item)) for item in view.items],
        totals=Totals.of(view.items),
    )


# --- meals -------------------------------------------------------------------


@router.post("/meals", response_model=MealOut, status_code=status.HTTP_201_CREATED)
def create_meal(payload: MealIn, session: Session = Depends(get_session)) -> MealOut:
    """Save a confirmed meal. Calories and macros are computed from the food database."""
    try:
        meal = meal_service.create_meal(
            session,
            eaten_at=payload.eaten_at,
            meal_type=payload.meal_type,
            input_method=payload.input_method,
            note=payload.note,
            items=[ItemRequest(**item.model_dump()) for item in payload.items],
        )
    except UnknownFoodError as exc:
        raise _unknown_food(exc) from exc
    return MealOut.from_meal(meal)


@router.get("/meals", response_model=MealsForDayOut)
def list_meals(
    day: date | None = Query(
        default=None, alias="date", description="Day as YYYY-MM-DD. Defaults to today."
    ),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> MealsForDayOut:
    """Meals eaten on one calendar day, in the configured local time zone."""
    if day is None:
        day = datetime.now(settings.tz).date()
    meals = meal_service.meals_on_day(session, day, settings.tz)
    all_items = [item for meal in meals for item in meal.items]
    return MealsForDayOut(
        date=day,
        meals=[MealOut.from_meal(meal) for meal in meals],
        totals=Totals.of(all_items),
    )


@router.delete("/meals/{meal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meal(meal_id: int, session: Session = Depends(get_session)) -> Response:
    if not meal_service.delete_meal(session, meal_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such meal")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- favourites --------------------------------------------------------------


@router.get("/favourites", response_model=FavouritesOut)
def list_favourites(
    recent_limit: int = Query(default=10, ge=0, le=30),
    session: Session = Depends(get_session),
) -> FavouritesOut:
    """Saved favourites plus the latest distinct meals, for one-tap repeats."""
    recent = meal_service.recent_distinct_meals(session, recent_limit) if recent_limit else []
    return FavouritesOut(
        favourites=[_favourite_out(view) for view in meal_service.list_favourites(session)],
        recent=[MealOut.from_meal(meal) for meal in recent],
    )


@router.post("/favourites", response_model=FavouriteOut, status_code=status.HTTP_201_CREATED)
def create_favourite(payload: FavouriteIn, session: Session = Depends(get_session)) -> FavouriteOut:
    try:
        view = meal_service.create_favourite(
            session,
            name=payload.name,
            items=[ItemRequest(**item.model_dump()) for item in payload.items],
        )
    except UnknownFoodError as exc:
        raise _unknown_food(exc) from exc
    return _favourite_out(view)


@router.delete("/favourites/{favourite_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_favourite(favourite_id: int, session: Session = Depends(get_session)) -> Response:
    if not meal_service.delete_favourite(session, favourite_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such favourite")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
