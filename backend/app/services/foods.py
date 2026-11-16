"""Food lookup: the local cache first, then the outside nutrition databases."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients.base import FoodData, UpstreamError
from app.clients.open_food_facts import OpenFoodFactsClient
from app.clients.usda import UsdaClient
from app.models import FoodItem, FoodSource


@dataclass(frozen=True)
class SearchResult:
    items: list[FoodItem]
    # False when the online database could not be searched, so the list holds
    # cached foods only.
    remote_ok: bool


def _find_cached(session: Session, source: str, source_ref: str) -> FoodItem | None:
    return session.scalar(
        select(FoodItem).where(FoodItem.source == source, FoodItem.source_ref == source_ref)
    )


def _get_or_cache_food(session: Session, data: FoodData) -> FoodItem:
    """Return the cached row for an upstream food, creating it if needed."""
    existing = _find_cached(session, data.source, data.source_ref)
    if existing is not None:
        return existing
    item = FoodItem(
        source=data.source,
        source_ref=data.source_ref,
        name=data.name,
        brand=data.brand,
        kcal_100g=data.kcal_100g,
        protein_100g=data.protein_100g,
        carbs_100g=data.carbs_100g,
        fat_100g=data.fat_100g,
        default_serving_g=data.default_serving_g,
    )
    try:
        # A savepoint, so a failed insert does not undo the rest of the request.
        with session.begin_nested():
            session.add(item)
    except IntegrityError:
        # Another request cached the same food between the check and the insert
        # (for example a double-tapped barcode scan). Use that row.
        existing = _find_cached(session, data.source, data.source_ref)
        if existing is None:
            raise
        return existing
    return item


def get_by_barcode(session: Session, off: OpenFoodFactsClient, barcode: str) -> FoodItem | None:
    """Look up a packaged food. Each barcode is fetched from Open Food Facts at most once."""
    cached = _find_cached(session, FoodSource.OFF, barcode)
    if cached is not None:
        return cached
    data = off.get_product(barcode)
    return _get_or_cache_food(session, data) if data is not None else None


def search(session: Session, usda: UsdaClient | None, query: str, limit: int = 15) -> SearchResult:
    """Search foods by name: cached foods first, then new matches from USDA.

    If USDA is unreachable or no key is configured, cached foods are still
    returned and remote_ok is False.
    """
    local = list(
        session.scalars(
            select(FoodItem)
            .where(FoodItem.name.icontains(query, autoescape=True))
            .order_by(FoodItem.name)
            .limit(limit)
        )
    )

    remote_ok = usda is not None
    remote: list[FoodItem] = []
    if usda is not None:
        try:
            remote = [_get_or_cache_food(session, data) for data in usda.search(query, limit=limit)]
        except UpstreamError:
            remote_ok = False

    seen = {item.id for item in local}
    merged = local + [item for item in remote if item.id not in seen]
    return SearchResult(items=merged[:limit], remote_ok=remote_ok)


def create_custom(
    session: Session,
    *,
    name: str,
    brand: str | None,
    kcal_100g: float,
    protein_100g: float,
    carbs_100g: float,
    fat_100g: float,
    default_serving_g: float | None,
) -> FoodItem:
    """Add a food entered by hand, such as a home-cooked dish."""
    item = FoodItem(
        source=FoodSource.CUSTOM,
        source_ref=None,
        name=name,
        brand=brand,
        kcal_100g=kcal_100g,
        protein_100g=protein_100g,
        carbs_100g=carbs_100g,
        fat_100g=fat_100g,
        default_serving_g=default_serving_g,
    )
    session.add(item)
    session.flush()
    return item
