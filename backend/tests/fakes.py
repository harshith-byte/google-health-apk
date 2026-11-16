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


# --- Claude API ----------------------------------------------------------------

JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 64
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP_BYTES = b"RIFF\x40\x00\x00\x00WEBPVP8 " + b"\x00" * 64


def recognised(
    name: str = "boiled egg",
    grams: float = 100,
    confidence: str = "high",
    search_terms: list[str] | None = None,
    **extra: object,
) -> dict:
    """One item as the model reports it through the report_food_items tool."""
    item: dict = {
        "name": name,
        "estimated_grams": grams,
        "confidence": confidence,
        "search_terms": ["egg, boiled"] if search_terms is None else search_terms,
    }
    item.update(extra)
    return item


def claude_tool_response(
    *items: dict,
    tool_name: str = "report_food_items",
    input_tokens: int = 1800,
    output_tokens: int = 120,
    stop_reason: str = "tool_use",
) -> dict:
    """A Messages API response in which the model called the tool with the given items."""
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "test-model",
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_test",
                "name": tool_name,
                "input": {"items": list(items)},
            }
        ],
        "stop_reason": stop_reason,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def claude_text_response(text: str = "I cannot help with that.") -> dict:
    """A response with prose only: the model did not call the tool."""
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 900, "output_tokens": 15},
    }


def claude_error(error_type: str, message: str = "details from the API") -> dict:
    return {"type": "error", "error": {"type": error_type, "message": message}}
