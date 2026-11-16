"""Food endpoints, with the outside databases faked."""

from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_off_client, get_usda_client
from app.clients.open_food_facts import OpenFoodFactsClient
from app.clients.usda import UsdaClient
from app.main import app
from app.models import FoodItem
from tests.fakes import (
    failing_http_client,
    http_client,
    off_not_found,
    off_product,
    usda_food,
    usda_search,
)

NUTELLA = "3017624010701"


class Calls:
    """Counts requests made to a faked service."""

    def __init__(self) -> None:
        self.count = 0


@pytest.fixture
def fake_off() -> Iterator[Callable[[Callable[[httpx.Request], httpx.Response]], Calls]]:
    """Install a fake Open Food Facts that answers with the given handler."""

    def install(handler: Callable[[httpx.Request], httpx.Response]) -> Calls:
        calls = Calls()

        def counting(request: httpx.Request) -> httpx.Response:
            calls.count += 1
            return handler(request)

        client = OpenFoodFactsClient(http_client(counting), user_agent="tests")
        app.dependency_overrides[get_off_client] = lambda: client
        return calls

    yield install


@pytest.fixture
def fake_usda() -> Iterator[Callable[[Callable[[httpx.Request], httpx.Response]], Calls]]:
    """Install a fake USDA that answers with the given handler."""

    def install(handler: Callable[[httpx.Request], httpx.Response]) -> Calls:
        calls = Calls()

        def counting(request: httpx.Request) -> httpx.Response:
            calls.count += 1
            return handler(request)

        client = UsdaClient(http_client(counting), api_key="not-a-real-key")
        app.dependency_overrides[get_usda_client] = lambda: client
        return calls

    yield install


def custom_food(name: str, **overrides: object) -> dict:
    """A valid POST /foods payload."""
    payload: dict = {
        "name": name,
        "kcal_100g": 50,
        "protein_100g": 1,
        "carbs_100g": 10,
        "fat_100g": 0,
    }
    payload.update(overrides)
    return payload


def count_foods(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(FoodItem))


# --- authentication ----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", f"/foods/barcode/{NUTELLA}"), ("GET", "/foods/search?q=egg"), ("POST", "/foods")],
)
def test_food_endpoints_require_the_token(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path).status_code == 401


# --- GET /foods/barcode/{code} -----------------------------------------------


def test_barcode_lookup_returns_and_caches_the_product(
    client: TestClient, auth_headers: dict[str, str], session: Session, fake_off
) -> None:
    calls = fake_off(lambda r: httpx.Response(200, json=off_product()))

    first = client.get(f"/foods/barcode/{NUTELLA}", headers=auth_headers)
    second = client.get(f"/foods/barcode/{NUTELLA}", headers=auth_headers)

    assert first.status_code == 200
    body = first.json()
    assert body["name"] == "Nutella"
    assert body["brand"] == "Ferrero"
    assert body["source"] == "off"
    assert body["source_ref"] == NUTELLA
    assert body["kcal_100g"] == 539.0
    assert body["default_serving_g"] == 15.0
    assert isinstance(body["id"], int)

    # The second lookup is served from the cache: same row, no second request.
    assert second.json() == body
    assert calls.count == 1
    assert count_foods(session) == 1


def test_barcode_not_in_open_food_facts_is_404(
    client: TestClient, auth_headers: dict[str, str], session: Session, fake_off
) -> None:
    fake_off(lambda r: httpx.Response(200, json=off_not_found("00000000")))
    response = client.get("/foods/barcode/00000000", headers=auth_headers)
    assert response.status_code == 404
    assert count_foods(session) == 0


def test_barcode_with_incomplete_nutrition_is_422_and_not_cached(
    client: TestClient, auth_headers: dict[str, str], session: Session, fake_off
) -> None:
    body = off_product(nutriments={"energy-kcal_100g": 539})
    fake_off(lambda r: httpx.Response(200, json=body))

    response = client.get(f"/foods/barcode/{NUTELLA}", headers=auth_headers)

    assert response.status_code == 422
    assert "Nutella" in response.json()["detail"]
    assert count_foods(session) == 0


def test_barcode_lookup_when_open_food_facts_is_down_is_502(
    client: TestClient, auth_headers: dict[str, str], session: Session
) -> None:
    down = OpenFoodFactsClient(failing_http_client(), user_agent="tests")
    app.dependency_overrides[get_off_client] = lambda: down

    response = client.get(f"/foods/barcode/{NUTELLA}", headers=auth_headers)

    assert response.status_code == 502
    assert count_foods(session) == 0


@pytest.mark.parametrize("code", ["1234567", "123456789012345", "30176abc10701", "3017-6240"])
def test_malformed_barcodes_are_rejected_before_any_lookup(
    client: TestClient, auth_headers: dict[str, str], fake_off, code: str
) -> None:
    calls = fake_off(lambda r: httpx.Response(200, json=off_product()))
    response = client.get(f"/foods/barcode/{code}", headers=auth_headers)
    assert response.status_code == 422
    assert calls.count == 0


@pytest.mark.parametrize("code", ["12345678", "12345678901234"])
def test_barcode_length_boundaries_are_accepted(
    client: TestClient, auth_headers: dict[str, str], fake_off, code: str
) -> None:
    fake_off(lambda r: httpx.Response(200, json=off_product(barcode=code)))
    assert client.get(f"/foods/barcode/{code}", headers=auth_headers).status_code == 200


# --- GET /foods/search ---------------------------------------------------------


def test_search_returns_usda_matches_and_caches_them(
    client: TestClient, auth_headers: dict[str, str], session: Session, fake_usda
) -> None:
    fake_usda(
        lambda r: httpx.Response(
            200, json=usda_search(usda_food(1, "Egg, boiled"), usda_food(2, "Egg, fried"))
        )
    )

    response = client.get("/foods/search", params={"q": "egg"}, headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["remote_ok"] is True
    assert [item["name"] for item in body["items"]] == ["Egg, boiled", "Egg, fried"]
    assert all(item["source"] == "usda" for item in body["items"])
    assert count_foods(session) == 2


def test_search_does_not_duplicate_foods_on_repeat(
    client: TestClient, auth_headers: dict[str, str], session: Session, fake_usda
) -> None:
    fake_usda(lambda r: httpx.Response(200, json=usda_search(usda_food(1, "Egg, boiled"))))

    first = client.get("/foods/search", params={"q": "egg"}, headers=auth_headers).json()
    second = client.get("/foods/search", params={"q": "egg"}, headers=auth_headers).json()

    assert len(second["items"]) == 1
    assert second["items"][0]["id"] == first["items"][0]["id"]
    assert count_foods(session) == 1


def test_search_lists_cached_foods_before_new_remote_ones(
    client: TestClient, auth_headers: dict[str, str], fake_usda
) -> None:
    created = client.post(
        "/foods",
        json={
            "name": "Egg curry, home",
            "kcal_100g": 140,
            "protein_100g": 8,
            "carbs_100g": 5,
            "fat_100g": 10,
        },
        headers=auth_headers,
    ).json()
    fake_usda(lambda r: httpx.Response(200, json=usda_search(usda_food(1, "Egg, boiled"))))

    body = client.get("/foods/search", params={"q": "EGG"}, headers=auth_headers).json()

    assert [item["name"] for item in body["items"]] == ["Egg curry, home", "Egg, boiled"]
    assert body["items"][0]["id"] == created["id"]


def test_search_still_returns_cached_foods_when_usda_is_down(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    client.post(
        "/foods",
        json=custom_food("Dal, home", kcal_100g=110),
        headers=auth_headers,
    )
    down = UsdaClient(failing_http_client(), api_key="not-a-real-key")
    app.dependency_overrides[get_usda_client] = lambda: down

    response = client.get("/foods/search", params={"q": "dal"}, headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["remote_ok"] is False
    assert [item["name"] for item in body["items"]] == ["Dal, home"]


def test_search_without_a_usda_key_uses_the_cache_only(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    app.dependency_overrides[get_usda_client] = lambda: None
    body = client.get("/foods/search", params={"q": "egg"}, headers=auth_headers).json()
    assert body == {"items": [], "remote_ok": False}


def test_search_treats_wildcard_characters_literally(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    app.dependency_overrides[get_usda_client] = lambda: None
    for name in ("100% juice", "Plain yoghurt"):
        client.post(
            "/foods",
            json=custom_food(name),
            headers=auth_headers,
        )

    body = client.get("/foods/search", params={"q": "0%"}, headers=auth_headers).json()

    assert [item["name"] for item in body["items"]] == ["100% juice"]


def test_search_respects_the_limit(
    client: TestClient, auth_headers: dict[str, str], fake_usda
) -> None:
    foods = [usda_food(i, f"Rice dish {i}") for i in range(1, 11)]
    fake_usda(lambda r: httpx.Response(200, json=usda_search(*foods)))
    params = {"q": "rice", "limit": 4}
    body = client.get("/foods/search", params=params, headers=auth_headers).json()
    assert len(body["items"]) == 4


@pytest.mark.parametrize(
    "params", [{}, {"q": ""}, {"q": "a"}, {"q": "x" * 101}, {"q": "egg", "limit": 0}]
)
def test_search_rejects_bad_queries(
    client: TestClient, auth_headers: dict[str, str], params: dict
) -> None:
    app.dependency_overrides[get_usda_client] = lambda: None
    assert client.get("/foods/search", params=params, headers=auth_headers).status_code == 422


# --- POST /foods ---------------------------------------------------------------


def test_create_custom_food(client: TestClient, auth_headers: dict[str, str]) -> None:
    response = client.post(
        "/foods",
        json={
            "name": "  Chicken curry, home  ",
            "kcal_100g": 165,
            "protein_100g": 14,
            "carbs_100g": 6,
            "fat_100g": 9.5,
            "default_serving_g": 300,
        },
        headers=auth_headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Chicken curry, home"
    assert body["source"] == "custom"
    assert body["source_ref"] is None
    assert body["brand"] is None
    assert body["default_serving_g"] == 300.0


@pytest.mark.parametrize(
    "bad_values",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 256},
        {"kcal_100g": -1},
        {"kcal_100g": 901},
        {"protein_100g": 100.1},
        {"fat_100g": -0.1},
        {"default_serving_g": 0},
        {"kcal_100g": None},
    ],
)
def test_create_custom_food_rejects_invalid_values(
    client: TestClient, auth_headers: dict[str, str], session: Session, bad_values: dict
) -> None:
    payload = {"name": "Test", "kcal_100g": 100, "protein_100g": 5, "carbs_100g": 10, "fat_100g": 3}
    payload.update(bad_values)
    response = client.post("/foods", json=payload, headers=auth_headers)
    assert response.status_code == 422
    assert count_foods(session) == 0


def test_create_custom_food_requires_every_nutrition_value(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/foods", json={"name": "Half a food", "kcal_100g": 100}, headers=auth_headers
    )
    assert response.status_code == 422
