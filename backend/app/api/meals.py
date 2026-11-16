"""Meal and favourite endpoints."""

from datetime import date, datetime

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from app.api.deps import get_claude_client, get_usda_client
from app.clients.base import UpstreamError
from app.clients.claude import ClaudeClient
from app.clients.usda import UsdaClient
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
    RecogniseOut,
    Totals,
)
from app.services import meals as meal_service
from app.services import recognition as recognition_service
from app.services.meals import FavouriteView, ItemRequest, UnknownFoodError
from app.services.photos import (
    MAX_PHOTO_BYTES,
    InvalidPhotoError,
    PhotoStorageError,
    keep_photo,
    photo_available,
    save_draft_photo,
    validate_photo,
)
from app.services.recognition import MAX_TEXT_LENGTH, ImageInput

router = APIRouter(tags=["meals"])


def _unknown_food_error(exc: UnknownFoodError) -> HTTPException:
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


# --- recognition -------------------------------------------------------------


@router.post("/meals/recognize", response_model=RecogniseOut)
def recognise_meal(
    photo: UploadFile | None = File(default=None, description="JPEG, PNG or WebP, at most 5 MB"),
    text: str | None = Form(default=None, max_length=MAX_TEXT_LENGTH),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    claude: ClaudeClient | None = Depends(get_claude_client),
    usda: UsdaClient | None = Depends(get_usda_client),
) -> RecogniseOut:
    """Turn a photo and/or a description into a draft list of items.

    Saves no meal. The app shows the draft on the Confirm screen and then calls
    POST /meals with the corrected items.
    """
    text = (text or "").strip() or None
    if photo is None and text is None:
        raise HTTPException(status_code=422, detail="Send a photo, a text description, or both")
    if claude is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Recognition is not configured: set ANTHROPIC_API_KEY on the server",
        )

    image: ImageInput | None = None
    if photo is not None:
        # Read one byte past the limit so an oversized upload is detected
        # without loading all of it.
        try:
            data = photo.file.read(MAX_PHOTO_BYTES + 1)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The photo upload could not be read. Try again.",
            ) from exc
        try:
            image = ImageInput(media_type=validate_photo(data), data=data)
        except InvalidPhotoError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        draft = recognition_service.recognise(
            session, claude, usda, settings.recogniser_model, image=image, text=text
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    photo_id: str | None = None
    if image is not None:
        try:
            photo_id = save_draft_photo(settings.photo_dir, image.data, image.media_type)
        except PhotoStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
            ) from exc
    return RecogniseOut.from_draft(draft, photo_id)


# --- meals -------------------------------------------------------------------


@router.post("/meals", response_model=MealOut, status_code=status.HTTP_201_CREATED)
def create_meal(
    payload: MealIn,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> MealOut:
    """Save a confirmed meal. Calories and macros are computed from the food database."""
    if payload.photo_id is not None and not photo_available(settings.photo_dir, payload.photo_id):
        raise HTTPException(status_code=422, detail="Unknown photo_id")
    try:
        meal = meal_service.create_meal(
            session,
            eaten_at=payload.eaten_at,
            meal_type=payload.meal_type,
            input_method=payload.input_method,
            note=payload.note,
            photo_id=payload.photo_id,
            items=[
                ItemRequest(
                    food_item_id=item.food_item_id,
                    grams=item.grams,
                    ai_estimated_grams=item.ai_estimated_grams,
                )
                for item in payload.items
            ],
        )
    except UnknownFoodError as exc:
        raise _unknown_food_error(exc) from exc
    if payload.photo_id is not None:
        # Only now that the meal is valid does its photo stop being a draft. If
        # the move fails, the error rolls the meal back, so no meal is saved
        # pointing at a photo that clean-up would later delete.
        try:
            keep_photo(settings.photo_dir, payload.photo_id)
        except PhotoStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
            ) from exc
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
        raise _unknown_food_error(exc) from exc
    return _favourite_out(view)


@router.delete("/favourites/{favourite_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_favourite(favourite_id: int, session: Session = Depends(get_session)) -> Response:
    if not meal_service.delete_favourite(session, favourite_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such favourite")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
