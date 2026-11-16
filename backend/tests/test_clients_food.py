"""The food-database clients, tested against canned responses. No network is used."""

import httpx
import pytest

from app.clients.base import IncompleteNutritionError, UpstreamError, to_number
from app.clients.open_food_facts import OpenFoodFactsClient
from app.clients.usda import UsdaClient
from tests.fakes import (
    failing_http_client,
    http_client,
    off_not_found,
    off_product,
    usda_food,
    usda_search,
)

USER_AGENT = "HealthTrackerTests/0.0"


def off_client(handler) -> OpenFoodFactsClient:
    return OpenFoodFactsClient(http_client(handler), user_agent=USER_AGENT)


def usda_client(handler) -> UsdaClient:
    return UsdaClient(http_client(handler), api_key="not-a-real-key")


# --- to_number ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (539, 539.0),
        (6.3, 6.3),
        ("30", 30.0),
        ("12.5", 12.5),
        (0, 0.0),
        (None, None),
        ("", None),
        ("n/a", None),
        (-1, None),
        (float("nan"), None),
        (float("inf"), None),
        (True, None),
        ([], None),
    ],
)
def test_to_number(value: object, expected: float | None) -> None:
    assert to_number(value) == expected


# --- Open Food Facts ---------------------------------------------------------


def test_off_returns_a_product() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=off_product())

    food = off_client(handler).get_product("3017624010701")

    assert food is not None
    assert food.source == "off"
    assert food.source_ref == "3017624010701"
    assert food.name == "Nutella"
    assert food.brand == "Ferrero"
    assert (food.kcal_100g, food.protein_100g, food.carbs_100g, food.fat_100g) == (
        539.0,
        6.3,
        57.5,
        30.9,
    )
    assert food.default_serving_g == 15.0

    request = seen[0]
    assert request.url.path == "/api/v2/product/3017624010701"
    assert request.url.host == "world.openfoodfacts.org"
    assert "nutriments" in request.url.params["fields"]
    assert request.headers["User-Agent"] == USER_AGENT


def test_off_unknown_barcode_returns_none() -> None:
    client = off_client(lambda r: httpx.Response(200, json=off_not_found("00000000")))
    assert client.get_product("00000000") is None


def test_off_http_404_returns_none() -> None:
    client = off_client(lambda r: httpx.Response(404, json=off_not_found("00000000")))
    assert client.get_product("00000000") is None


def test_off_falls_back_to_kilojoules() -> None:
    nutriments = {
        "energy-kj_100g": 2255,
        "proteins_100g": 6.3,
        "carbohydrates_100g": 57.5,
        "fat_100g": 30.9,
    }
    client = off_client(lambda r: httpx.Response(200, json=off_product(nutriments=nutriments)))
    food = client.get_product("3017624010701")
    assert food is not None
    assert food.kcal_100g == pytest.approx(539.0, abs=0.1)


def test_off_accepts_numbers_sent_as_strings() -> None:
    nutriments = {
        "energy-kcal_100g": "372",
        "proteins_100g": "13.5",
        "carbohydrates_100g": "58.7",
        "fat_100g": "7",
    }
    body = off_product(nutriments=nutriments, serving_quantity="40")
    food = off_client(lambda r: httpx.Response(200, json=body)).get_product("4001234567890")
    assert food is not None
    assert food.kcal_100g == 372.0
    assert food.default_serving_g == 40.0


@pytest.mark.parametrize("missing", ["proteins_100g", "carbohydrates_100g", "fat_100g"])
def test_off_product_missing_a_macro_is_incomplete(missing: str) -> None:
    nutriments = {
        "energy-kcal_100g": 539,
        "proteins_100g": 6.3,
        "carbohydrates_100g": 57.5,
        "fat_100g": 30.9,
    }
    del nutriments[missing]
    client = off_client(lambda r: httpx.Response(200, json=off_product(nutriments=nutriments)))
    with pytest.raises(IncompleteNutritionError) as error:
        client.get_product("3017624010701")
    assert error.value.name == "Nutella"


def test_off_product_without_any_energy_is_incomplete() -> None:
    nutriments = {"proteins_100g": 6.3, "carbohydrates_100g": 57.5, "fat_100g": 30.9}
    client = off_client(lambda r: httpx.Response(200, json=off_product(nutriments=nutriments)))
    with pytest.raises(IncompleteNutritionError):
        client.get_product("3017624010701")


def test_off_zero_values_are_valid_not_missing() -> None:
    """Water or diet drinks really are zero; that must not count as missing data."""
    nutriments = {
        "energy-kcal_100g": 0,
        "proteins_100g": 0,
        "carbohydrates_100g": 0,
        "fat_100g": 0,
    }
    body = off_product(name="Sparkling water", nutriments=nutriments, serving_quantity=None)
    food = off_client(lambda r: httpx.Response(200, json=body)).get_product("12345678")
    assert food is not None
    assert food.kcal_100g == 0.0
    assert food.default_serving_g is None


def test_off_product_without_name_or_brand_gets_a_placeholder_name() -> None:
    body = off_product(name=None, brands=None)
    food = off_client(lambda r: httpx.Response(200, json=body)).get_product("3017624010701")
    assert food is not None
    assert food.name == "Product 3017624010701"
    assert food.brand is None


def test_off_server_error_raises_upstream_error() -> None:
    client = off_client(lambda r: httpx.Response(503, text="Service Unavailable"))
    with pytest.raises(UpstreamError):
        client.get_product("3017624010701")


def test_off_unreadable_body_raises_upstream_error() -> None:
    client = off_client(lambda r: httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(UpstreamError):
        client.get_product("3017624010701")


def test_off_unexpected_json_shape_raises_upstream_error() -> None:
    client = off_client(lambda r: httpx.Response(200, json=["not", "an", "object"]))
    with pytest.raises(UpstreamError):
        client.get_product("3017624010701")


def test_off_network_failure_raises_upstream_error() -> None:
    client = OpenFoodFactsClient(failing_http_client(), user_agent=USER_AGENT)
    with pytest.raises(UpstreamError):
        client.get_product("3017624010701")


# --- USDA FoodData Central ---------------------------------------------------


def test_usda_search_returns_foods() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=usda_search(usda_food()))

    foods = usda_client(handler).search("boiled egg", limit=5)

    assert len(foods) == 1
    food = foods[0]
    assert food.source == "usda"
    assert food.source_ref == "171265"
    assert food.name == "Egg, whole, cooked, hard-boiled"
    assert food.brand is None
    # 155 kcal, not the 649 kJ entry that is also in the response.
    assert (food.kcal_100g, food.protein_100g, food.carbs_100g, food.fat_100g) == (
        155.0,
        12.6,
        1.12,
        10.6,
    )

    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/fdc/v1/foods/search"
    assert request.headers["X-Api-Key"] == "not-a-real-key"
    # The key travels in a header, never in the URL.
    assert "api_key" not in str(request.url)
    assert b'"query":"boiled egg"' in request.content.replace(b": ", b":")


@pytest.mark.parametrize("energy_id", [2047, 2048])
def test_usda_uses_atwater_energy_when_plain_energy_is_absent(energy_id: int) -> None:
    body = usda_search(usda_food(energy_id=energy_id))
    foods = usda_client(lambda r: httpx.Response(200, json=body)).search("egg")
    assert foods[0].kcal_100g == 155.0


def test_usda_skips_foods_with_incomplete_nutrition() -> None:
    body = usda_search(
        usda_food(1, "No energy", kcal=None),
        usda_food(2, "No protein", protein=None),
        usda_food(3, "Complete"),
        {"fdcId": 4, "description": "No nutrients at all"},
        {"description": "No id", "foodNutrients": []},
        "not even an object",
    )
    foods = usda_client(lambda r: httpx.Response(200, json=body)).search("anything")
    assert [food.name for food in foods] == ["Complete"]


def test_usda_reads_the_food_detail_layout_too() -> None:
    """The detail endpoint nests the nutrient and calls the value 'amount'."""
    food = {
        "fdcId": 9,
        "description": "Cheese, cheddar",
        "foodNutrients": [
            {"nutrient": {"id": 1003, "number": "203"}, "amount": 22.9},
            {"nutrient": {"id": 1004, "number": "204"}, "amount": 33.3},
            {"nutrient": {"id": 1005, "number": "205"}, "amount": 3.1},
            {"nutrient": {"number": "208"}, "amount": 403},
        ],
    }
    foods = usda_client(lambda r: httpx.Response(200, json=usda_search(food))).search("cheddar")
    assert foods[0].kcal_100g == 403.0
    assert foods[0].fat_100g == 33.3


def test_usda_respects_the_limit() -> None:
    body = usda_search(*(usda_food(i, f"Food {i}") for i in range(1, 8)))
    foods = usda_client(lambda r: httpx.Response(200, json=body)).search("food", limit=3)
    assert len(foods) == 3


def test_usda_empty_result() -> None:
    client = usda_client(lambda r: httpx.Response(200, json=usda_search()))
    assert client.search("zzzzzz") == []


@pytest.mark.parametrize("status_code", [401, 403, 429, 500])
def test_usda_error_statuses_raise_upstream_error(status_code: int) -> None:
    client = usda_client(lambda r: httpx.Response(status_code, json={"error": "x"}))
    with pytest.raises(UpstreamError):
        client.search("egg")


def test_usda_unreadable_body_raises_upstream_error() -> None:
    client = usda_client(lambda r: httpx.Response(200, text="not json"))
    with pytest.raises(UpstreamError):
        client.search("egg")


def test_usda_network_failure_raises_upstream_error() -> None:
    client = UsdaClient(failing_http_client(), api_key="not-a-real-key")
    with pytest.raises(UpstreamError):
        client.search("egg")
