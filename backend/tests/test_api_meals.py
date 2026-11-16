"""Meal and favourite endpoints."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.main import app
from app.models import FoodItem, Meal, MealItem
from app.services import meals as meal_service
from app.services.meals import ItemRequest

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def oats(session: Session) -> FoodItem:
    food = FoodItem(
        source="off",
        source_ref="4001234567890",
        name="Oat flakes",
        brand="Mill",
        kcal_100g=372,
        protein_100g=13.5,
        carbs_100g=58.7,
        fat_100g=7.0,
    )
    session.add(food)
    session.flush()
    return food


@pytest.fixture
def milk(session: Session) -> FoodItem:
    food = FoodItem(
        source="custom",
        name="Milk 1.5%",
        kcal_100g=47,
        protein_100g=3.4,
        carbs_100g=4.9,
        fat_100g=1.5,
    )
    session.add(food)
    session.flush()
    return food


def meal_payload(*items: tuple[int, float], **overrides: object) -> dict:
    payload: dict = {
        "eaten_at": "2026-11-16T08:30:00+01:00",
        "meal_type": "breakfast",
        "input_method": "barcode",
        "items": [{"food_item_id": food_id, "grams": grams} for food_id, grams in items],
    }
    payload.update(overrides)
    return payload


def use_timezone(name: str) -> None:
    """Make the API treat the given zone as the user's local time zone."""
    settings = get_settings().model_copy(update={"local_timezone": name})
    app.dependency_overrides[get_settings] = lambda: settings


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


# --- authentication ----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/meals"),
        ("GET", "/meals"),
        ("DELETE", "/meals/1"),
        ("GET", "/favourites"),
        ("POST", "/favourites"),
        ("DELETE", "/favourites/1"),
    ],
)
def test_meal_endpoints_require_the_token(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path).status_code == 401


# --- POST /meals ---------------------------------------------------------------


def test_create_meal_computes_nutrition_from_the_food_database(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem, milk: FoodItem
) -> None:
    response = client.post(
        "/meals", json=meal_payload((oats.id, 60), (milk.id, 200)), headers=auth_headers
    )

    assert response.status_code == 201
    body = response.json()
    assert body["meal_type"] == "breakfast"
    assert body["input_method"] == "barcode"
    assert body["note"] is None
    assert datetime.fromisoformat(body["eaten_at"]) == datetime(2026, 11, 16, 7, 30, tzinfo=UTC)

    oat_item, milk_item = body["items"]
    assert oat_item["name"] == "Oat flakes"
    assert oat_item["brand"] == "Mill"
    assert oat_item["grams"] == 60
    # 60 g of a 372 kcal / 13.5 P / 58.7 C / 7.0 F per 100 g food.
    assert oat_item["kcal"] == pytest.approx(223.2)
    assert oat_item["protein_g"] == pytest.approx(8.1)
    assert oat_item["carbs_g"] == pytest.approx(35.22)
    assert oat_item["fat_g"] == pytest.approx(4.2)
    assert oat_item["ai_estimated_grams"] is None
    assert milk_item["kcal"] == pytest.approx(94.0)

    assert body["totals"] == {
        "kcal": pytest.approx(317.2),
        "protein_g": pytest.approx(14.9),
        "carbs_g": pytest.approx(45.02),
        "fat_g": pytest.approx(7.2),
    }


def test_create_meal_ignores_nutrition_values_sent_by_the_caller(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    """Calories and macros come from food_item only, whatever the request claims."""
    payload = meal_payload((oats.id, 100))
    payload["items"][0].update({"kcal": 1, "protein_g": 999, "carbs_g": 0, "fat_g": 0})

    body = client.post("/meals", json=payload, headers=auth_headers).json()

    assert body["items"][0]["kcal"] == pytest.approx(372.0)
    assert body["items"][0]["protein_g"] == pytest.approx(13.5)


def test_create_meal_keeps_the_models_gram_estimate(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    payload = meal_payload((oats.id, 80), input_method="photo", note="  estimated  ")
    payload["items"][0]["ai_estimated_grams"] = 55

    body = client.post("/meals", json=payload, headers=auth_headers).json()

    assert body["input_method"] == "photo"
    assert body["items"][0]["grams"] == 80
    assert body["items"][0]["ai_estimated_grams"] == 55


def test_saved_meal_keeps_its_values_when_the_food_changes_later(
    client: TestClient, auth_headers: dict[str, str], session: Session, oats: FoodItem
) -> None:
    client.post("/meals", json=meal_payload((oats.id, 100)), headers=auth_headers)

    oats.kcal_100g = 999
    session.flush()

    body = client.get("/meals", params={"date": "2026-11-16"}, headers=auth_headers).json()
    assert body["meals"][0]["items"][0]["kcal"] == pytest.approx(372.0)


def test_create_meal_with_an_unknown_food_is_rejected_and_saves_nothing(
    client: TestClient, auth_headers: dict[str, str], session: Session, oats: FoodItem
) -> None:
    response = client.post(
        "/meals", json=meal_payload((oats.id, 60), (987654, 100)), headers=auth_headers
    )

    assert response.status_code == 422
    assert "987654" in response.json()["detail"]
    assert count(session, Meal) == 0
    assert count(session, MealItem) == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"items": []},
        {"meal_type": "brunch"},
        {"input_method": "telepathy"},
        {"eaten_at": "2026-11-16T08:30:00"},  # no UTC offset
        {"eaten_at": "yesterday"},
        {"eaten_at": None},
        {"note": "x" * 1001},
        {"items": [{"food_item_id": 1, "grams": 0}]},
        {"items": [{"food_item_id": 1, "grams": -5}]},
        {"items": [{"food_item_id": 1, "grams": 5001}]},
        {"items": [{"food_item_id": 1}]},
        {"items": [{"grams": 50}]},
        {"items": [{"food_item_id": 1, "grams": 50, "ai_estimated_grams": 0}]},
        {"items": [{"food_item_id": 1, "grams": 1}] * 51},
    ],
)
def test_create_meal_rejects_invalid_payloads(
    client: TestClient, auth_headers: dict[str, str], session: Session, overrides: dict
) -> None:
    response = client.post("/meals", json=meal_payload((1, 50), **overrides), headers=auth_headers)
    assert response.status_code == 422
    assert count(session, Meal) == 0


def test_create_meal_accepts_the_largest_allowed_portion(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    response = client.post("/meals", json=meal_payload((oats.id, 5000)), headers=auth_headers)
    assert response.status_code == 201


# --- GET /meals ----------------------------------------------------------------


def test_list_meals_returns_only_that_day_in_time_order_with_totals(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem, milk: FoodItem
) -> None:
    for eaten_at, items in [
        ("2026-11-16T19:00:00+00:00", [(oats.id, 100)]),
        ("2026-11-16T08:00:00+00:00", [(milk.id, 200)]),
        ("2026-11-15T12:00:00+00:00", [(oats.id, 50)]),
        ("2026-11-17T12:00:00+00:00", [(oats.id, 50)]),
    ]:
        client.post("/meals", json=meal_payload(*items, eaten_at=eaten_at), headers=auth_headers)

    body = client.get("/meals", params={"date": "2026-11-16"}, headers=auth_headers).json()

    assert body["date"] == "2026-11-16"
    assert [meal["items"][0]["name"] for meal in body["meals"]] == ["Milk 1.5%", "Oat flakes"]
    assert body["totals"]["kcal"] == pytest.approx(94.0 + 372.0)


def test_list_meals_for_a_day_without_meals(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    body = client.get("/meals", params={"date": "2026-01-01"}, headers=auth_headers).json()
    assert body == {
        "date": "2026-01-01",
        "meals": [],
        "totals": {"kcal": 0, "protein_g": 0, "carbs_g": 0, "fat_g": 0},
    }


def test_a_late_evening_meal_belongs_to_the_local_day_not_the_utc_day(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    """00:30 in Berlin on 17 Nov is still 16 Nov in UTC."""
    use_timezone("Europe/Berlin")
    client.post(
        "/meals",
        json=meal_payload((oats.id, 50), eaten_at="2026-11-17T00:30:00+01:00"),
        headers=auth_headers,
    )

    on_17th = client.get("/meals", params={"date": "2026-11-17"}, headers=auth_headers).json()
    on_16th = client.get("/meals", params={"date": "2026-11-16"}, headers=auth_headers).json()

    assert len(on_17th["meals"]) == 1
    assert on_16th["meals"] == []


def test_list_meals_defaults_to_today_in_the_local_time_zone(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    use_timezone("Europe/Berlin")
    now = datetime.now(BERLIN)
    client.post(
        "/meals", json=meal_payload((oats.id, 50), eaten_at=now.isoformat()), headers=auth_headers
    )

    body = client.get("/meals", headers=auth_headers).json()

    assert body["date"] == now.date().isoformat()
    assert len(body["meals"]) == 1


@pytest.mark.parametrize("bad_date", ["16.11.2026", "2026-13-01", "today", ""])
def test_list_meals_rejects_a_malformed_date(
    client: TestClient, auth_headers: dict[str, str], bad_date: str
) -> None:
    response = client.get("/meals", params={"date": bad_date}, headers=auth_headers)
    assert response.status_code == 422


def test_days_with_a_clock_change_have_the_right_length(session: Session, oats: FoodItem) -> None:
    """On 25 Oct 2026 Berlin clocks go back, so that day lasts 25 hours."""
    item = [ItemRequest(food_item_id=oats.id, grams=10)]
    for eaten_at in (
        datetime(2026, 10, 25, 0, 0, tzinfo=BERLIN),  # first minute of the day
        datetime(2026, 10, 25, 22, 59, tzinfo=UTC),  # 23:59 local, 25 hours later
        datetime(2026, 10, 25, 23, 0, tzinfo=UTC),  # 00:00 local on the 26th
    ):
        meal_service.create_meal(
            session,
            eaten_at=eaten_at,
            meal_type="snack",
            input_method="manual",
            note=None,
            items=item,
        )

    assert len(meal_service.meals_on_day(session, date(2026, 10, 25), BERLIN)) == 2
    assert len(meal_service.meals_on_day(session, date(2026, 10, 26), BERLIN)) == 1


# --- DELETE /meals/{id} ----------------------------------------------------------


def test_delete_meal_removes_it_and_its_items_but_keeps_the_food(
    client: TestClient, auth_headers: dict[str, str], session: Session, oats: FoodItem
) -> None:
    meal_id = client.post(
        "/meals", json=meal_payload((oats.id, 60)), headers=auth_headers
    ).json()["id"]

    response = client.delete(f"/meals/{meal_id}", headers=auth_headers)

    assert response.status_code == 204
    assert response.content == b""
    assert count(session, Meal) == 0
    assert count(session, MealItem) == 0
    assert count(session, FoodItem) == 1


def test_delete_unknown_meal_is_404(client: TestClient, auth_headers: dict[str, str]) -> None:
    assert client.delete("/meals/424242", headers=auth_headers).status_code == 404


def test_delete_meal_with_a_non_numeric_id_is_rejected(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    assert client.delete("/meals/abc", headers=auth_headers).status_code == 422


# --- favourites ----------------------------------------------------------------


def test_create_and_list_a_favourite(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem, milk: FoodItem
) -> None:
    created = client.post(
        "/favourites",
        json={
            "name": "  Usual breakfast ",
            "items": [
                {"food_item_id": oats.id, "grams": 60},
                {"food_item_id": milk.id, "grams": 200},
            ],
        },
        headers=auth_headers,
    )

    assert created.status_code == 201
    favourite = created.json()
    assert favourite["name"] == "Usual breakfast"
    assert [item["name"] for item in favourite["items"]] == ["Oat flakes", "Milk 1.5%"]
    assert favourite["totals"]["kcal"] == pytest.approx(317.2)

    listed = client.get("/favourites", headers=auth_headers).json()
    assert listed["favourites"] == [favourite]
    assert listed["recent"] == []


def test_a_favourite_uses_the_foods_current_nutrition_values(
    client: TestClient, auth_headers: dict[str, str], session: Session, oats: FoodItem
) -> None:
    client.post(
        "/favourites",
        json={"name": "Oats", "items": [{"food_item_id": oats.id, "grams": 100}]},
        headers=auth_headers,
    )
    oats.kcal_100g = 380
    session.flush()

    listed = client.get("/favourites", headers=auth_headers).json()

    assert listed["favourites"][0]["items"][0]["kcal"] == pytest.approx(380.0)


def test_favourites_are_listed_by_name(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    for name in ("Lunch bowl", "Breakfast", "Snack"):
        client.post(
            "/favourites",
            json={"name": name, "items": [{"food_item_id": oats.id, "grams": 50}]},
            headers=auth_headers,
        )
    listed = client.get("/favourites", headers=auth_headers).json()
    assert [f["name"] for f in listed["favourites"]] == ["Breakfast", "Lunch bowl", "Snack"]


def test_create_favourite_with_an_unknown_food_is_rejected(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/favourites",
        json={"name": "Ghost", "items": [{"food_item_id": 987654, "grams": 50}]},
        headers=auth_headers,
    )
    assert response.status_code == 422
    assert "987654" in response.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "", "items": [{"food_item_id": 1, "grams": 50}]},
        {"name": "   ", "items": [{"food_item_id": 1, "grams": 50}]},
        {"name": "x" * 256, "items": [{"food_item_id": 1, "grams": 50}]},
        {"name": "Empty", "items": []},
        {"name": "Zero", "items": [{"food_item_id": 1, "grams": 0}]},
        {"items": [{"food_item_id": 1, "grams": 50}]},
    ],
)
def test_create_favourite_rejects_invalid_payloads(
    client: TestClient, auth_headers: dict[str, str], payload: dict
) -> None:
    assert client.post("/favourites", json=payload, headers=auth_headers).status_code == 422


def test_delete_favourite(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    favourite_id = client.post(
        "/favourites",
        json={"name": "Oats", "items": [{"food_item_id": oats.id, "grams": 100}]},
        headers=auth_headers,
    ).json()["id"]

    assert client.delete(f"/favourites/{favourite_id}", headers=auth_headers).status_code == 204
    assert client.get("/favourites", headers=auth_headers).json()["favourites"] == []
    assert client.delete(f"/favourites/{favourite_id}", headers=auth_headers).status_code == 404


# --- recent meals ----------------------------------------------------------------


def test_recent_meals_are_newest_first_and_skip_repeats(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem, milk: FoodItem
) -> None:
    for eaten_at, items in [
        ("2026-11-13T08:00:00+00:00", [(oats.id, 60), (milk.id, 200)]),
        ("2026-11-14T08:00:00+00:00", [(milk.id, 200), (oats.id, 60)]),  # same meal, other order
        ("2026-11-15T08:00:00+00:00", [(oats.id, 80), (milk.id, 200)]),  # different amount
        ("2026-11-16T13:00:00+00:00", [(milk.id, 250)]),
    ]:
        client.post("/meals", json=meal_payload(*items, eaten_at=eaten_at), headers=auth_headers)

    recent = client.get("/favourites", headers=auth_headers).json()["recent"]

    assert [meal["eaten_at"][:10] for meal in recent] == ["2026-11-16", "2026-11-15", "2026-11-14"]


def test_recent_limit_is_respected_and_zero_turns_it_off(
    client: TestClient, auth_headers: dict[str, str], oats: FoodItem
) -> None:
    for grams in (10, 20, 30, 40):
        client.post("/meals", json=meal_payload((oats.id, grams)), headers=auth_headers)

    two = client.get("/favourites", params={"recent_limit": 2}, headers=auth_headers).json()
    none = client.get("/favourites", params={"recent_limit": 0}, headers=auth_headers).json()

    assert len(two["recent"]) == 2
    assert none["recent"] == []


@pytest.mark.parametrize("limit", [-1, 31, "many"])
def test_recent_limit_out_of_range_is_rejected(
    client: TestClient, auth_headers: dict[str, str], limit: object
) -> None:
    response = client.get("/favourites", params={"recent_limit": limit}, headers=auth_headers)
    assert response.status_code == 422


def test_settings_copy_keeps_other_values() -> None:
    """Guards the use_timezone helper above against silently dropping settings."""
    settings: Settings = get_settings().model_copy(update={"local_timezone": "Europe/Berlin"})
    assert settings.app_token == get_settings().app_token
    assert str(settings.tz) == "Europe/Berlin"
