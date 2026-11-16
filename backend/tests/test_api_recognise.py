"""POST /meals/recognize, with the Claude API and USDA faked."""

import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_claude_client, get_usda_client
from app.clients.claude import ClaudeClient
from app.clients.usda import UsdaClient
from app.config import get_settings
from app.main import app
from app.models import FoodItem, LlmCall, Meal
from app.services import photos
from tests.fakes import (
    JPEG_BYTES,
    PNG_BYTES,
    claude_error,
    claude_text_response,
    claude_tool_response,
    failing_http_client,
    http_client,
    recognised,
    usda_food,
    usda_search,
)

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """Keeps the requests a faked service received."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture
def photo_dir(tmp_path: Path) -> Path:
    """Point the API at a temporary photo folder and a known model name."""
    folder = tmp_path / "photos"
    settings = get_settings().model_copy(
        update={"photo_dir": folder, "recogniser_model": "claude-haiku-5-5"}
    )
    app.dependency_overrides[get_settings] = lambda: settings
    return folder


@pytest.fixture
def fake_claude() -> Iterator[Callable[[Handler], Recorder]]:
    def install(handler: Handler) -> Recorder:
        recorder = Recorder()

        def recording(request: httpx.Request) -> httpx.Response:
            recorder.requests.append(request)
            return handler(request)

        client = ClaudeClient(http_client(recording), api_key="not-a-real-key")
        app.dependency_overrides[get_claude_client] = lambda: client
        return recorder

    yield install


@pytest.fixture
def fake_usda() -> Iterator[Callable[[Handler], Recorder]]:
    def install(handler: Handler) -> Recorder:
        recorder = Recorder()

        def recording(request: httpx.Request) -> httpx.Response:
            recorder.requests.append(request)
            return handler(request)

        client = UsdaClient(http_client(recording), api_key="not-a-real-key")
        app.dependency_overrides[get_usda_client] = lambda: client
        return recorder

    yield install


def usda_by_query(answers: dict[str, list[dict]]) -> Handler:
    """A fake USDA that answers each search term with its own list of foods."""

    def handler(request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        return httpx.Response(200, json=usda_search(*answers.get(query, [])))

    return handler


def claude_says(*items: dict, **kwargs: object) -> Handler:
    return lambda request: httpx.Response(200, json=claude_tool_response(*items, **kwargs))


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


def jpeg_upload() -> dict:
    return {"photo": ("meal.jpg", JPEG_BYTES, "image/jpeg")}


# --- the happy paths -------------------------------------------------------------


def test_text_recognition_returns_a_matched_draft_and_saves_no_meal(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    fake_claude,
    fake_usda,
) -> None:
    claude = fake_claude(
        claude_says(
            recognised("boiled eggs", 100, "high", ["egg, boiled"]),
            recognised("toast", 60, "medium", ["bread, toasted"]),
        )
    )
    fake_usda(
        usda_by_query(
            {
                "egg, boiled": [
                    usda_food(1, "Egg, whole, cooked, hard-boiled"),
                    usda_food(2, "Egg, poached"),
                ],
                "bread, toasted": [
                    usda_food(3, "Bread, white, toasted", kcal=293, protein=9, carbs=54, fat=4)
                ],
            }
        )
    )

    response = client.post(
        "/meals/recognize", data={"text": "2 eggs and toast"}, headers=auth_headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body["photo_id"] is None
    assert body["remote_ok"] is True

    eggs, toast = body["items"]
    assert eggs["name"] == "boiled eggs"
    assert eggs["estimated_grams"] == 100
    assert eggs["confidence"] == "high"
    assert eggs["needs_review"] is False
    assert eggs["match"]["name"] == "Egg, whole, cooked, hard-boiled"
    assert eggs["match"]["kcal_100g"] == 155.0
    assert [food["name"] for food in eggs["alternatives"]] == ["Egg, poached"]
    assert toast["match"]["name"] == "Bread, white, toasted"
    assert toast["alternatives"] == []

    # A draft only: no meal exists until the app calls POST /meals.
    assert count(session, Meal) == 0

    request_body = claude.bodies()[0]
    assert request_body["model"] == "claude-haiku-5-5"
    assert request_body["tool_choice"] == {"type": "tool", "name": "report_food_items"}
    assert request_body["messages"][0]["content"] == [
        {"type": "text", "text": "Description of the meal: 2 eggs and toast"}
    ]


def test_photo_recognition_sends_the_image_and_stores_the_photo(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    claude = fake_claude(claude_says(recognised()))
    fake_usda(usda_by_query({"egg, boiled": [usda_food()]}))

    response = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers)

    assert response.status_code == 200
    photo_id = response.json()["photo_id"]
    assert photo_id.endswith(".jpg")
    # A draft until its meal is saved.
    assert (photo_dir / "drafts" / photo_id).read_bytes() == JPEG_BYTES
    assert not (photo_dir / photo_id).exists()

    image, instruction = claude.bodies()[0]["messages"][0]["content"]
    assert image["type"] == "image"
    assert image["source"]["media_type"] == "image/jpeg"
    assert instruction["type"] == "text"


def test_photo_and_text_together_are_both_sent(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    claude = fake_claude(claude_says(recognised()))
    fake_usda(usda_by_query({}))

    client.post(
        "/meals/recognize",
        files={"photo": ("meal.png", PNG_BYTES, "image/png")},
        data={"text": "  dal with two rotis  "},
        headers=auth_headers,
    )

    image, description = claude.bodies()[0]["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/png"
    assert description["text"] == "Description of the meal: dal with two rotis"


def test_the_image_type_comes_from_the_bytes_not_from_what_the_client_claims(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    claude = fake_claude(claude_says(recognised()))
    fake_usda(usda_by_query({}))

    response = client.post(
        "/meals/recognize",
        files={"photo": ("upload.bin", PNG_BYTES, "application/octet-stream")},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["photo_id"].endswith(".png")
    assert claude.bodies()[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"


def test_a_recognised_photo_can_be_attached_to_the_saved_meal(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    """The full flow: recognise, then save the confirmed draft with its photo."""
    fake_claude(claude_says(recognised("boiled eggs", 100)))
    fake_usda(usda_by_query({"egg, boiled": [usda_food()]}))
    draft = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers).json()
    item = draft["items"][0]

    saved = client.post(
        "/meals",
        json={
            "eaten_at": "2026-11-16T08:30:00+01:00",
            "meal_type": "breakfast",
            "input_method": "photo",
            "photo_id": draft["photo_id"],
            "items": [
                {
                    "food_item_id": item["match"]["id"],
                    "grams": 120,  # the user corrected the estimate
                    "ai_estimated_grams": item["estimated_grams"],
                }
            ],
        },
        headers=auth_headers,
    )

    assert saved.status_code == 201
    body = saved.json()
    assert body["photo_id"] == draft["photo_id"]
    assert body["items"][0]["grams"] == 120
    assert body["items"][0]["ai_estimated_grams"] == 100
    assert body["items"][0]["kcal"] == pytest.approx(186.0)  # 120 g at 155 kcal per 100 g
    # Saving the meal turns the draft photo into a kept one.
    assert (photo_dir / draft["photo_id"]).read_bytes() == JPEG_BYTES
    assert not (photo_dir / "drafts" / draft["photo_id"]).exists()


# --- nutrition never comes from the model ----------------------------------------


def test_calories_sent_by_the_model_are_dropped(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says(recognised(kcal=9999, calories=9999, protein_g=500)))
    fake_usda(usda_by_query({"egg, boiled": [usda_food()]}))

    body = client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers).json()

    item = body["items"][0]
    assert set(item) == {
        "name",
        "estimated_grams",
        "confidence",
        "needs_review",
        "match",
        "alternatives",
    }
    assert "9999" not in json.dumps(body)
    assert item["match"]["kcal_100g"] == 155.0


# --- matching --------------------------------------------------------------------


def test_matching_falls_back_through_the_search_terms(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says(recognised("dal", 250, "medium", ["dal tadka", "lentils, cooked"])))
    lentils = usda_food(7, "Lentils, mature seeds, cooked")
    usda = fake_usda(usda_by_query({"lentils, cooked": [lentils]}))

    body = client.post("/meals/recognize", data={"text": "dal"}, headers=auth_headers).json()

    assert body["items"][0]["match"]["name"] == "Lentils, mature seeds, cooked"
    assert [b["query"] for b in usda.bodies()] == ["dal tadka", "lentils, cooked"]


def test_an_item_with_no_match_is_returned_and_flagged(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says(recognised("mystery stew", 300, "high", ["stew"])))
    usda = fake_usda(usda_by_query({}))

    body = client.post("/meals/recognize", data={"text": "stew"}, headers=auth_headers).json()

    item = body["items"][0]
    assert item["match"] is None
    assert item["alternatives"] == []
    # High model confidence, but with no food to price it the user must act.
    assert item["needs_review"] is True
    # The search terms, then the item's own name, were tried.
    assert [b["query"] for b in usda.bodies()] == ["stew", "mystery stew"]


def test_low_model_confidence_is_flagged_even_with_a_match(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says(recognised(confidence="low")))
    fake_usda(usda_by_query({"egg, boiled": [usda_food()]}))
    body = client.post("/meals/recognize", data={"text": "egg?"}, headers=auth_headers).json()
    assert body["items"][0]["match"] is not None
    assert body["items"][0]["needs_review"] is True


def test_your_own_cached_foods_are_matched_first(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    fake_claude,
    fake_usda,
) -> None:
    session.add(
        FoodItem(
            source="custom",
            name="Dal tadka, home",
            kcal_100g=120,
            protein_100g=6,
            carbs_100g=14,
            fat_100g=4,
        )
    )
    session.flush()
    fake_claude(claude_says(recognised("dal", 250, "medium", ["dal tadka"])))
    fake_usda(usda_by_query({"dal tadka": [usda_food(8, "Dal tadka, restaurant")]}))

    body = client.post("/meals/recognize", data={"text": "dal"}, headers=auth_headers).json()

    assert body["items"][0]["match"]["name"] == "Dal tadka, home"
    assert [f["name"] for f in body["items"][0]["alternatives"]] == ["Dal tadka, restaurant"]


def test_recognition_still_works_from_the_cache_when_usda_is_down(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude
) -> None:
    fake_claude(claude_says(recognised()))
    down = UsdaClient(failing_http_client(), api_key="not-a-real-key")
    app.dependency_overrides[get_usda_client] = lambda: down

    response = client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["remote_ok"] is False
    assert body["items"][0]["match"] is None


# --- odd model output ------------------------------------------------------------


def test_no_food_found_returns_an_empty_draft(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says())
    fake_usda(usda_by_query({}))

    response = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_invalid_items_are_dropped_and_valid_ones_kept(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(
        claude_says(
            recognised("zero grams", 0),
            recognised("negative", -20),
            recognised("a tonne of rice", 5001),
            recognised("", 100),
            recognised("odd confidence", 100, "certain"),
            {"name": "no weight", "confidence": "high", "search_terms": []},
            "not an object",
            recognised("fine", 5000, "high", ["x", "  ", 42, "rice, cooked", "Rice, Cooked"]),
        )
    )
    usda = fake_usda(usda_by_query({}))

    body = client.post("/meals/recognize", data={"text": "lunch"}, headers=auth_headers).json()

    assert [item["name"] for item in body["items"]] == ["fine"]
    assert body["items"][0]["estimated_grams"] == 5000
    # Blank, non-text, one-letter and repeated search terms were discarded.
    assert [b["query"] for b in usda.bodies()] == ["rice, cooked", "fine"]


def test_at_most_twenty_items_are_returned(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude
) -> None:
    app.dependency_overrides[get_usda_client] = lambda: None
    fake_claude(claude_says(*(recognised(f"item {i}", 10, search_terms=[]) for i in range(30))))
    body = client.post("/meals/recognize", data={"text": "buffet"}, headers=auth_headers).json()
    assert len(body["items"]) == 20


# --- cost logging ----------------------------------------------------------------


def test_every_call_is_logged_with_tokens_and_cost(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    fake_claude,
    fake_usda,
) -> None:
    fake_claude(claude_says(recognised(), input_tokens=2000, output_tokens=500))
    fake_usda(usda_by_query({}))

    client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers)

    call = session.scalars(select(LlmCall)).one()
    assert call.purpose == "recognise"
    assert call.model == "claude-haiku-5-5"
    assert (call.input_tokens, call.output_tokens) == (2000, 500)
    assert call.cost_usd == Decimal("0.000450")


def test_spend_is_logged_even_when_the_answer_is_unusable(
    client: TestClient, auth_headers: dict[str, str], session: Session, photo_dir: Path, fake_claude
) -> None:
    fake_claude(lambda r: httpx.Response(200, json=claude_text_response()))

    response = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers)

    assert response.status_code == 502
    call = session.scalars(select(LlmCall)).one()
    assert (call.input_tokens, call.output_tokens) == (900, 15)
    # A failed recognition leaves no photo behind.
    assert not photo_dir.exists() or list(photo_dir.iterdir()) == []


def test_spend_is_logged_even_when_storing_the_photo_fails(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    fake_claude,
    fake_usda,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_claude(claude_says(recognised()))
    fake_usda(usda_by_query({}))

    def disk_full(self: Path, data: bytes) -> int:
        raise OSError("No space left on device")

    monkeypatch.setattr(Path, "write_bytes", disk_full)

    response = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers)

    assert response.status_code == 500
    assert response.json()["detail"] == "The photo could not be stored"
    assert count(session, LlmCall) == 1


def test_nothing_is_logged_when_the_api_was_never_reached(
    client: TestClient, auth_headers: dict[str, str], session: Session, photo_dir: Path
) -> None:
    down = ClaudeClient(failing_http_client(), api_key="not-a-real-key")
    app.dependency_overrides[get_claude_client] = lambda: down

    response = client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers)

    assert response.status_code == 502
    assert count(session, LlmCall) == 0


# --- failures --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status_code", "error_type", "expected"),
    [
        (401, "authentication_error", "rejected the API key"),
        (429, "rate_limit_error", "rate limit"),
        (529, "overloaded_error", "overloaded"),
    ],
)
def test_claude_api_errors_become_502_with_a_plain_reason(
    client: TestClient,
    auth_headers: dict[str, str],
    photo_dir: Path,
    fake_claude,
    status_code: int,
    error_type: str,
    expected: str,
) -> None:
    fake_claude(lambda r: httpx.Response(status_code, json=claude_error(error_type)))
    response = client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers)
    assert response.status_code == 502
    assert expected in response.json()["detail"]


def test_recognition_without_an_api_key_is_503(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path
) -> None:
    app.dependency_overrides[get_claude_client] = lambda: None
    response = client.post("/meals/recognize", data={"text": "an egg"}, headers=auth_headers)
    assert response.status_code == 503
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_recognition_requires_the_token(client: TestClient) -> None:
    assert client.post("/meals/recognize", data={"text": "an egg"}).status_code == 401


# --- invalid input ---------------------------------------------------------------


@pytest.mark.parametrize("data", [None, {"text": ""}, {"text": "   "}])
def test_a_request_with_neither_photo_nor_text_is_rejected(
    client: TestClient,
    auth_headers: dict[str, str],
    photo_dir: Path,
    fake_claude,
    data: dict | None,
) -> None:
    claude = fake_claude(claude_says(recognised()))
    response = client.post("/meals/recognize", data=data, headers=auth_headers)
    assert response.status_code == 422
    assert claude.requests == []


def test_text_length_boundary(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude, fake_usda
) -> None:
    fake_claude(claude_says())
    fake_usda(usda_by_query({}))
    at_limit = client.post("/meals/recognize", data={"text": "x" * 500}, headers=auth_headers)
    over = client.post("/meals/recognize", data={"text": "x" * 501}, headers=auth_headers)
    assert at_limit.status_code == 200
    assert over.status_code == 422


@pytest.mark.parametrize(
    "upload",
    [
        ("empty.jpg", b"", "image/jpeg"),
        ("anim.gif", b"GIF89a" + b"\x00" * 32, "image/gif"),
        ("fake.jpg", b"this is plain text, not a JPEG", "image/jpeg"),
        ("doc.pdf", b"%PDF-1.7", "application/pdf"),
    ],
)
def test_uploads_that_are_not_supported_images_are_rejected_before_any_model_call(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    fake_claude,
    upload: tuple,
) -> None:
    claude = fake_claude(claude_says(recognised()))

    response = client.post("/meals/recognize", files={"photo": upload}, headers=auth_headers)

    assert response.status_code == 422
    assert claude.requests == []
    assert count(session, LlmCall) == 0
    assert not photo_dir.exists()


def test_an_oversized_photo_is_rejected_before_any_model_call(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, fake_claude
) -> None:
    claude = fake_claude(claude_says(recognised()))
    too_big = JPEG_BYTES + b"\x00" * photos.MAX_PHOTO_BYTES

    files = {"photo": ("big.jpg", too_big, "image/jpeg")}
    response = client.post("/meals/recognize", files=files, headers=auth_headers)

    assert response.status_code == 422
    assert "5 MB" in response.json()["detail"]
    assert claude.requests == []


def test_an_upload_that_cannot_be_read_is_reported_before_any_model_call(
    client: TestClient,
    auth_headers: dict[str, str],
    photo_dir: Path,
    fake_claude,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claude = fake_claude(claude_says(recognised()))

    def broken_read(self: object, *args: object) -> bytes:
        raise OSError("Input/output error")

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "read", broken_read)

    response = client.post("/meals/recognize", files=jpeg_upload(), headers=auth_headers)

    assert response.status_code == 400
    assert "could not be read" in response.json()["detail"]
    assert claude.requests == []


# --- photo_id on POST /meals -------------------------------------------------------


@pytest.mark.parametrize(
    "photo_id",
    ["../../etc/passwd", "secret.txt", "0123456789abcdef0123456789abcdef.gif", ""],
)
def test_meal_with_a_malformed_photo_id_is_rejected(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    photo_id: str,
) -> None:
    response = client.post(
        "/meals",
        json={
            "eaten_at": "2026-11-16T08:30:00+01:00",
            "meal_type": "lunch",
            "input_method": "photo",
            "photo_id": photo_id,
            "items": [{"food_item_id": 1, "grams": 100}],
        },
        headers=auth_headers,
    )
    assert response.status_code == 422
    assert count(session, Meal) == 0


def photo_meal(photo_id: str, food_item_id: int) -> dict:
    return {
        "eaten_at": "2026-11-16T08:30:00+01:00",
        "meal_type": "lunch",
        "input_method": "photo",
        "photo_id": photo_id,
        "items": [{"food_item_id": food_item_id, "grams": 100}],
    }


@pytest.fixture
def egg(session: Session) -> FoodItem:
    food = FoodItem(
        source="usda",
        source_ref="171265",
        name="Egg, boiled",
        kcal_100g=155,
        protein_100g=12.6,
        carbs_100g=1.1,
        fat_100g=10.6,
    )
    session.add(food)
    session.flush()
    return food


def test_a_rejected_meal_leaves_its_photo_as_a_draft(
    client: TestClient, auth_headers: dict[str, str], session: Session, photo_dir: Path
) -> None:
    photo_id = photos.save_draft_photo(photo_dir, JPEG_BYTES, "image/jpeg")

    response = client.post("/meals", json=photo_meal(photo_id, 987654), headers=auth_headers)

    assert response.status_code == 422
    assert count(session, Meal) == 0
    assert (photo_dir / "drafts" / photo_id).is_file()
    assert not (photo_dir / photo_id).exists()


def test_a_meal_is_not_saved_when_its_photo_cannot_be_kept(
    client: TestClient,
    auth_headers: dict[str, str],
    session: Session,
    photo_dir: Path,
    egg: FoodItem,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo_id = photos.save_draft_photo(photo_dir, JPEG_BYTES, "image/jpeg")

    def cannot_move(src: object, dst: object) -> None:
        raise OSError("Read-only file system")

    monkeypatch.setattr(os, "replace", cannot_move)

    response = client.post("/meals", json=photo_meal(photo_id, egg.id), headers=auth_headers)

    assert response.status_code == 500
    assert response.json()["detail"] == "The photo could not be stored"
    assert (photo_dir / "drafts" / photo_id).is_file()


def test_a_second_meal_can_reuse_a_photo_that_was_already_kept(
    client: TestClient, auth_headers: dict[str, str], photo_dir: Path, egg: FoodItem
) -> None:
    photo_id = photos.save_draft_photo(photo_dir, JPEG_BYTES, "image/jpeg")

    first = client.post("/meals", json=photo_meal(photo_id, egg.id), headers=auth_headers)
    second = client.post("/meals", json=photo_meal(photo_id, egg.id), headers=auth_headers)

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["photo_id"] == photo_id
    assert (photo_dir / photo_id).is_file()


def test_abandoned_drafts_are_deleted_when_the_server_starts(session: Session) -> None:
    startup_photo_dir = get_settings().photo_dir
    abandoned = photos.save_draft_photo(startup_photo_dir, JPEG_BYTES, "image/jpeg")
    fresh = photos.save_draft_photo(startup_photo_dir, JPEG_BYTES, "image/jpeg")
    kept = photos.save_draft_photo(startup_photo_dir, JPEG_BYTES, "image/jpeg")
    photos.keep_photo(startup_photo_dir, kept)
    two_days_ago = time.time() - 48 * 3600
    for path in (startup_photo_dir / "drafts" / abandoned, startup_photo_dir / kept):
        os.utime(path, (two_days_ago, two_days_ago))

    with TestClient(app):  # entering the context runs the startup code
        pass

    assert not (startup_photo_dir / "drafts" / abandoned).exists()
    assert (startup_photo_dir / "drafts" / fresh).is_file()
    assert (startup_photo_dir / kept).is_file()


def test_meal_with_a_photo_id_that_names_no_stored_photo_is_rejected(
    client: TestClient, auth_headers: dict[str, str], session: Session, photo_dir: Path
) -> None:
    response = client.post(
        "/meals",
        json={
            "eaten_at": "2026-11-16T08:30:00+01:00",
            "meal_type": "lunch",
            "input_method": "photo",
            "photo_id": "0123456789abcdef0123456789abcdef.jpg",
            "items": [{"food_item_id": 1, "grams": 100}],
        },
        headers=auth_headers,
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Unknown photo_id"
    assert count(session, Meal) == 0
