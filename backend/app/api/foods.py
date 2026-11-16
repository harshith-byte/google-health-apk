"""Food lookup endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_off_client, get_usda_client
from app.clients.base import IncompleteNutritionError, UpstreamError
from app.clients.open_food_facts import OpenFoodFactsClient
from app.clients.usda import UsdaClient
from app.db import get_session
from app.schemas.foods import CustomFoodIn, FoodOut, FoodSearchOut
from app.services import foods as food_service

router = APIRouter(prefix="/foods", tags=["foods"])


@router.get("/barcode/{code}", response_model=FoodOut)
def get_food_by_barcode(
    code: str = Path(pattern=r"^\d{8,14}$", description="EAN or UPC barcode, digits only"),
    session: Session = Depends(get_session),
    off: OpenFoodFactsClient = Depends(get_off_client),
) -> FoodOut:
    """Look up a packaged food. The result is cached, so a barcode is fetched once."""
    try:
        item = food_service.get_by_barcode(session, off, code)
    except IncompleteNutritionError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Open Food Facts has no complete nutrition values for '{exc.name}'. "
            "Add it as a custom food instead.",
        ) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No product with this barcode in Open Food Facts",
        )
    return FoodOut.model_validate(item)


@router.get("/search", response_model=FoodSearchOut)
def search_foods(
    q: str = Query(min_length=2, max_length=100, description="Part of a food name"),
    limit: int = Query(default=15, ge=1, le=50),
    session: Session = Depends(get_session),
    usda: UsdaClient | None = Depends(get_usda_client),
) -> FoodSearchOut:
    """Search foods by name. Cached foods come first, then new matches from USDA."""
    result = food_service.search(session, usda, q.strip(), limit=limit)
    return FoodSearchOut(
        items=[FoodOut.model_validate(item) for item in result.items],
        remote_ok=result.remote_ok,
    )


@router.post("", response_model=FoodOut, status_code=status.HTTP_201_CREATED)
def create_custom_food(
    payload: CustomFoodIn, session: Session = Depends(get_session)
) -> FoodOut:
    """Add a food by hand, for example a home-cooked dish no database knows."""
    item = food_service.create_custom(session, **payload.model_dump())
    return FoodOut.model_validate(item)
