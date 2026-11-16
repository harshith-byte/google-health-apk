"""Photo validation and storage, and the cost log."""

import os
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.clients.claude import Usage
from app.services import llm_log, photos
from app.services.photos import InvalidPhotoError, PhotoStorageError
from tests.fakes import JPEG_BYTES, PNG_BYTES, WEBP_BYTES

SOME_ID = "0123456789abcdef0123456789abcdef.jpg"
HOUR = 3600

# --- validation ------------------------------------------------------------------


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


# --- drafts ----------------------------------------------------------------------


def test_a_new_photo_is_stored_as_a_draft(tmp_path: Path) -> None:
    photo_dir = tmp_path / "nested" / "photos"

    photo_id = photos.save_draft_photo(photo_dir, PNG_BYTES, "image/png")

    assert photo_id.endswith(".png")
    assert (photo_dir / "drafts" / photo_id).read_bytes() == PNG_BYTES
    assert not (photo_dir / photo_id).exists()
    assert photos.photo_available(photo_dir, photo_id)


def test_every_photo_gets_a_new_id(tmp_path: Path) -> None:
    first = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    second = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    assert first != second


def test_storing_a_photo_reports_a_disk_failure(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the photo folder should be")
    with pytest.raises(PhotoStorageError):
        photos.save_draft_photo(blocker, JPEG_BYTES, "image/jpeg")


# --- keeping a photo ---------------------------------------------------------------


def test_keeping_a_photo_moves_it_out_of_drafts(tmp_path: Path) -> None:
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")

    photos.keep_photo(tmp_path, photo_id)

    assert (tmp_path / photo_id).read_bytes() == JPEG_BYTES
    assert not (tmp_path / "drafts" / photo_id).exists()
    assert photos.photo_available(tmp_path, photo_id)


def test_keeping_an_already_kept_photo_does_nothing(tmp_path: Path) -> None:
    """A second meal may reuse the photo of an earlier one."""
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    photos.keep_photo(tmp_path, photo_id)

    photos.keep_photo(tmp_path, photo_id)

    assert (tmp_path / photo_id).read_bytes() == JPEG_BYTES


def test_keeping_a_photo_that_is_gone_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(PhotoStorageError, match="no longer on the server"):
        photos.keep_photo(tmp_path, SOME_ID)


def test_keeping_a_photo_reports_a_failed_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")

    def cannot_move(src: object, dst: object) -> None:
        raise OSError("Read-only file system")

    monkeypatch.setattr(os, "replace", cannot_move)

    with pytest.raises(PhotoStorageError):
        photos.keep_photo(tmp_path, photo_id)
    # The draft is untouched and can be kept on a later attempt.
    assert (tmp_path / "drafts" / photo_id).is_file()


BAD_IDS = [
    "../../etc/passwd",
    "..\\secrets.jpg",
    "/etc/passwd",
    "secret.txt",
    "drafts/0123456789abcdef0123456789abcdef.jpg",
    "ABCDEF0123456789abcdef0123456789.jpg",  # uppercase is never generated
    "0123456789abcdef0123456789abcdef.gif",
    "0123456789abcdef0123456789abcdef.jpg/../x",
    "0123456789abcdef0123456789abcdef.jpg\n",
    "",
]


@pytest.mark.parametrize("photo_id", BAD_IDS)
def test_ids_the_server_did_not_generate_are_never_available(
    tmp_path: Path, photo_id: str
) -> None:
    (tmp_path / "secret.txt").write_text("not a photo")
    assert photos.photo_available(tmp_path, photo_id) is False


@pytest.mark.parametrize("photo_id", BAD_IDS)
def test_ids_the_server_did_not_generate_are_never_moved(tmp_path: Path, photo_id: str) -> None:
    (tmp_path / "secret.txt").write_text("not a photo")
    with pytest.raises(PhotoStorageError):
        photos.keep_photo(tmp_path, photo_id)
    assert (tmp_path / "secret.txt").read_text() == "not a photo"


def test_a_well_formed_id_with_no_file_is_not_available(tmp_path: Path) -> None:
    assert photos.photo_available(tmp_path, SOME_ID) is False


# --- cleaning up abandoned drafts ----------------------------------------------------


def age(path: Path, hours: float) -> None:
    """Make a file look as if it was last written the given number of hours ago."""
    stamp = time.time() - hours * HOUR
    os.utime(path, (stamp, stamp))


def test_only_drafts_older_than_the_limit_are_deleted(tmp_path: Path) -> None:
    old = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    recent = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    age(tmp_path / "drafts" / old, hours=25)
    age(tmp_path / "drafts" / recent, hours=23)

    deleted = photos.delete_old_drafts(tmp_path)

    assert deleted == 1
    assert not (tmp_path / "drafts" / old).exists()
    assert (tmp_path / "drafts" / recent).is_file()


def test_the_age_limit_is_exclusive_at_the_boundary(tmp_path: Path) -> None:
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    draft = tmp_path / "drafts" / photo_id
    now = draft.stat().st_mtime + 24 * HOUR

    # Exactly 24 hours old: kept. One second older: deleted.
    assert photos.delete_old_drafts(tmp_path, now=now) == 0
    assert draft.is_file()
    assert photos.delete_old_drafts(tmp_path, now=now + 1) == 1


def test_a_photo_that_belongs_to_a_meal_is_never_deleted_however_old(tmp_path: Path) -> None:
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    photos.keep_photo(tmp_path, photo_id)
    age(tmp_path / photo_id, hours=24 * 400)

    assert photos.delete_old_drafts(tmp_path) == 0
    assert (tmp_path / photo_id).is_file()


def test_other_files_in_the_drafts_folder_are_left_alone(tmp_path: Path) -> None:
    drafts = tmp_path / "drafts"
    (drafts / "subfolder").mkdir(parents=True)
    strangers = [drafts / "notes.txt", drafts / "IMG_0001.jpg", drafts / "subfolder" / SOME_ID]
    for path in strangers:
        path.write_bytes(JPEG_BYTES)
        age(path, hours=1000)
    # A folder whose name looks like a photo id is not a photo.
    (drafts / "fedcba9876543210fedcba9876543210.png").mkdir()

    assert photos.delete_old_drafts(tmp_path) == 0
    assert all(path.is_file() for path in strangers)


def test_a_symlink_in_the_drafts_folder_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "precious.jpg"
    target.write_bytes(JPEG_BYTES)
    age(target, hours=1000)
    drafts = tmp_path / "drafts"
    drafts.mkdir()
    (drafts / SOME_ID).symlink_to(target)

    assert photos.delete_old_drafts(tmp_path) == 0
    assert target.is_file()


def test_cleaning_up_with_no_drafts_folder_does_nothing(tmp_path: Path) -> None:
    assert photos.delete_old_drafts(tmp_path / "never-created") == 0


def test_a_draft_that_cannot_be_deleted_is_skipped_and_the_rest_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    fine = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    for photo_id in (stuck, fine):
        age(tmp_path / "drafts" / photo_id, hours=48)
    real_unlink = Path.unlink

    def unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == stuck:
            raise OSError("Permission denied")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)

    assert photos.delete_old_drafts(tmp_path) == 1
    assert (tmp_path / "drafts" / stuck).is_file()
    assert not (tmp_path / "drafts" / fine).exists()


def test_a_custom_age_limit_is_respected(tmp_path: Path) -> None:
    photo_id = photos.save_draft_photo(tmp_path, JPEG_BYTES, "image/jpeg")
    age(tmp_path / "drafts" / photo_id, hours=2)
    assert photos.delete_old_drafts(tmp_path, max_age=timedelta(hours=3)) == 0
    assert photos.delete_old_drafts(tmp_path, max_age=timedelta(hours=1)) == 1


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
