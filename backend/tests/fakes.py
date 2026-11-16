"""Helpers for faking outside services with canned HTTP responses."""

from collections.abc import Callable

import httpx

Handler = Callable[[httpx.Request], httpx.Response]


def http_client(handler: Handler) -> httpx.Client:
    """An httpx client whose every request is answered by handler. No network is used."""
    return httpx.Client(transport=httpx.MockTransport(handler))


def failing_http_client() -> httpx.Client:
    """An httpx client whose every request fails as if the network were down."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated network failure", request=request)

    return http_client(handler)


def off_product(
    barcode: str = "3017624010701",
    *,
    name: str | None = "Nutella",
    brands: str | None = "Ferrero, Nutella",
    nutriments: dict | None = None,
    serving_quantity: object = 15,
) -> dict:
    """An Open Food Facts v2 product response, in the shape the real API returns."""
    if nutriments is None:
        nutriments = {
            "energy-kcal_100g": 539,
            "energy-kj_100g": 2255,
            "proteins_100g": 6.3,
            "carbohydrates_100g": 57.5,
            "fat_100g": 30.9,
        }
    product: dict = {"nutriments": nutriments, "serving_quantity": serving_quantity}
    if name is not None:
        product["product_name"] = name
    if brands is not None:
        product["brands"] = brands
    return {"code": barcode, "status": 1, "status_verbose": "product found", "product": product}


def off_not_found(barcode: str) -> dict:
    return {"code": barcode, "status": 0, "status_verbose": "product not found"}


def usda_food(
    fdc_id: int = 171265,
    description: str = "Egg, whole, cooked, hard-boiled",
    *,
    kcal: float | None = 155,
    protein: float | None = 12.6,
    carbs: float | None = 1.12,
    fat: float | None = 10.6,
    energy_id: int = 1008,
) -> dict:
    """One food from a USDA foods/search response."""
    nutrients = []
    for nutrient_id, name, unit, value in (
        (1003, "Protein", "G", protein),
        (1004, "Total lipid (fat)", "G", fat),
        (1005, "Carbohydrate, by difference", "G", carbs),
        (energy_id, "Energy", "KCAL", kcal),
    ):
        if value is not None:
            nutrients.append(
                {"nutrientId": nutrient_id, "nutrientName": name, "unitName": unit, "value": value}
            )
    # Energy in kilojoules is also present in real responses and must be ignored.
    nutrients.append({"nutrientId": 1062, "nutrientName": "Energy", "unitName": "kJ", "value": 649})
    return {
        "fdcId": fdc_id,
        "description": description,
        "dataType": "SR Legacy",
        "foodNutrients": nutrients,
    }


def usda_search(*foods: dict) -> dict:
    return {"totalHits": len(foods), "currentPage": 1, "foods": list(foods)}
