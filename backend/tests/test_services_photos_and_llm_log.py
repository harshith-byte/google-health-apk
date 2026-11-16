"""Photo validation and storage, and the cost log."""

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.clients.claude import Usage
from app.services import llm_log, photos
from app.services.photos import InvalidPhotoError, PhotoStorageError
from tests.fakes import JPEG_BYTES, PNG_BYTES, WEBP_BYTES

# --- photos ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"),
    [(JPEG_BYTES, "image/jpeg"), (PNG_BYTES, "image/png"), (WEBP_BYTES, "image/webp")],
)
def test_validate_photo_detects_the_image_type(data: bytes, expected: str) -> None:
    assert photos.validate_photo(data) == expected


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"GIF89a" + b"\x00" * 32,
        b"%PDF-1.7 not an image",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"RIFF\x40\x00\x00\x00WAVEfmt ",  # RIFF container, but audio
        b"\xff\xd8",  # too short to be a JPEG header
    ],
)
def test_validate_photo_rejects_anything_else(data: bytes) -> None:
    with pytest.raises(InvalidPhotoError):
        photos.validate_photo(data)


def test_validate_photo_size_limit_boundary() -> None:
    at_limit = JPEG_BYTES + b"\x00" * (photos.MAX_PHOTO_BYTES - len(JPEG_BYTES))
    assert len(at_limit) == photos.MAX_PHOTO_BYTES
    assert photos.validate_photo(at_limit) == "image/jpeg"

    with pytest.raises(InvalidPhotoError, match="larger than 5 MB"):
        photos.validate_photo(at_limit + b"\x00")


def test_save_photo_writes_the_file_and_creates_the_folder(tmp_path: Path) -> None:
    photo_dir = tmp_path / "nested" / "photos"

    photo_id = photos.save_photo(photo_dir, PNG_BYTES, "image/png")

    assert photo_id.endswith(".png")
    assert (photo_dir / photo_id).read_bytes() == PNG_BYTES
    assert photos.photo_exists(photo_dir, photo_id)


def test_save_photo_gives_every_photo_a_new_id(tmp_path: Path) -> None:
    first = photos.save_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    second = photos.save_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    assert first != second


def test_save_photo_reports_a_disk_failure(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the photo folder should be")
    with pytest.raises(PhotoStorageError):
        photos.save_photo(blocker, JPEG_BYTES, "image/jpeg")


@pytest.mark.parametrize(
    "photo_id",
    [
        "../../etc/passwd",
        "..\\secrets.jpg",
        "/etc/passwd",
        "secret.txt",
        "ABCDEF0123456789abcdef0123456789.jpg",  # uppercase is never generated
        "0123456789abcdef0123456789abcdef.gif",
        "0123456789abcdef0123456789abcdef.jpg/../x",
        "0123456789abcdef0123456789abcdef.jpg\n",
        "",
    ],
)
def test_photo_exists_refuses_ids_it_did_not_generate(tmp_path: Path, photo_id: str) -> None:
    (tmp_path / "secret.txt").write_text("not a photo")
    assert photos.photo_exists(tmp_path, photo_id) is False


def test_photo_exists_is_false_for_a_well_formed_id_with_no_file(tmp_path: Path) -> None:
    assert photos.photo_exists(tmp_path, "0123456789abcdef0123456789abcdef.jpg") is False


# --- cost log --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "usage", "expected"),
    [
        # 2,000 in and 500 out on Haiku: 0.0002 + 0.00025 dollars.
        ("claude-haiku-5-5", Usage(2000, 500), Decimal("0.000450")),
        ("claude-sonnet-5-5", Usage(2000, 500), Decimal("0.009000")),
        ("claude-haiku-5-5", Usage(0, 0), Decimal("0.000000")),
        # Exactly at the long-prompt threshold: still the normal rate.
        ("claude-haiku-5-5", Usage(100_000, 0), Decimal("0.010000")),
        # One token over: the higher rate applies to the whole call.
        # (100,001 x 0.50 + 1,000 x 2.50) / 1,000,000 = 0.0525005, stored to 6 places.
        ("claude-haiku-5-5", Usage(100_001, 1000), Decimal("0.052500")),
        ("claude-sonnet-5-5", Usage(200_000, 0), Decimal("0.400000")),
    ],
)
def test_cost_usd(model: str, usage: Usage, expected: Decimal) -> None:
    assert llm_log.cost_usd(model, usage) == expected


def test_cost_of_an_unknown_model_is_unknown_not_zero() -> None:
    assert llm_log.cost_usd("some-future-model", Usage(1000, 1000)) is None


def test_record_call_stores_tokens_and_cost(session: Session) -> None:
    call = llm_log.record_call(
        session, purpose="recognise", model="claude-haiku-5-5", usage=Usage(2000, 500)
    )
    session.expire_all()
    assert call.id is not None
    assert (call.input_tokens, call.output_tokens) == (2000, 500)
    assert call.cost_usd == Decimal("0.000450")
    assert call.created_at is not None


def test_record_call_stores_null_cost_for_an_unknown_model(session: Session) -> None:
    call = llm_log.record_call(
        session, purpose="recognise", model="some-future-model", usage=Usage(10, 10)
    )
    session.expire_all()
    assert call.cost_usd is None
