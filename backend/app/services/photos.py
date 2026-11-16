"""Validating and storing uploaded food photos.

A photo starts as a draft when it is recognised and becomes permanent when its
meal is saved:

    <photo_dir>/drafts/<id>   recognised, meal not saved yet
    <photo_dir>/<id>          belongs to a saved meal

Clean-up only ever deletes old files inside drafts/. A photo that belongs to a
saved meal is never in that folder, so clean-up cannot remove it whatever state
the database is in.
"""

import os
import re
import time
import uuid
from datetime import timedelta
from pathlib import Path

MAX_PHOTO_BYTES = 5 * 1024 * 1024

EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

# Photo ids are generated here and are the only form accepted back from a
# client, so a request can never name a path outside the photo directory.
PHOTO_ID_PATTERN = r"^[0-9a-f]{32}\.(jpg|png|webp)$"
_PHOTO_ID_RE = re.compile(PHOTO_ID_PATTERN)

DRAFTS_FOLDER = "drafts"
# A draft whose meal was not saved within this time is treated as abandoned.
DRAFT_MAX_AGE = timedelta(hours=24)


class InvalidPhotoError(ValueError):
    """The upload is empty, too large, or not a JPEG, PNG or WebP image."""


class PhotoStorageError(Exception):
    """A photo could not be written or moved on disk."""


def detect_media_type(data: bytes) -> str | None:
    """Identify the image type from its first bytes, ignoring what the client claimed."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_photo(data: bytes) -> str:
    """Return the photo's media type, or raise InvalidPhotoError."""
    if not data:
        raise InvalidPhotoError("The photo is empty")
    if len(data) > MAX_PHOTO_BYTES:
        raise InvalidPhotoError(
            f"The photo is larger than {MAX_PHOTO_BYTES // (1024 * 1024)} MB. "
            "Resize it to about 1024 px before uploading."
        )
    media_type = detect_media_type(data)
    if media_type is None:
        raise InvalidPhotoError("The photo must be a JPEG, PNG or WebP image")
    return media_type


def is_photo_id(photo_id: str) -> bool:
    return _PHOTO_ID_RE.fullmatch(photo_id) is not None


def _draft_path(photo_dir: Path, photo_id: str) -> Path:
    return photo_dir / DRAFTS_FOLDER / photo_id


def save_draft_photo(photo_dir: Path, data: bytes, media_type: str) -> str:
    """Write a validated photo to the drafts folder and return its id."""
    photo_id = uuid.uuid4().hex + EXTENSIONS[media_type]
    path = _draft_path(photo_dir, photo_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    except OSError as exc:
        raise PhotoStorageError("The photo could not be stored") from exc
    return photo_id


def photo_available(photo_dir: Path, photo_id: str) -> bool:
    """True if photo_id names a stored photo, either a draft or one already kept."""
    if not is_photo_id(photo_id):
        return False
    try:
        return _draft_path(photo_dir, photo_id).is_file() or (photo_dir / photo_id).is_file()
    except OSError:
        return False


def keep_photo(photo_dir: Path, photo_id: str) -> None:
    """Move a draft photo out of drafts/ because its meal has been saved.

    Does nothing if the photo was already kept, for example when a second meal
    reuses it. Raises PhotoStorageError if the photo is missing or cannot be moved.
    """
    if not is_photo_id(photo_id):
        raise PhotoStorageError("Not a photo id")
    draft = _draft_path(photo_dir, photo_id)
    kept = photo_dir / photo_id
    try:
        if draft.is_file():
            os.replace(draft, kept)
        elif not kept.is_file():
            raise PhotoStorageError("The photo is no longer on the server")
    except OSError as exc:
        raise PhotoStorageError("The photo could not be stored") from exc


def delete_old_drafts(
    photo_dir: Path, max_age: timedelta = DRAFT_MAX_AGE, now: float | None = None
) -> int:
    """Delete draft photos older than max_age. Returns how many were deleted.

    Only files inside drafts/ whose names are photo ids are touched. A file that
    cannot be inspected or deleted is skipped and left for the next run.
    """
    drafts = photo_dir / DRAFTS_FOLDER
    cutoff = (time.time() if now is None else now) - max_age.total_seconds()
    deleted = 0
    try:
        entries = list(drafts.iterdir())
    except OSError:
        # No drafts folder yet, or it cannot be listed: nothing to clean.
        return 0
    for entry in entries:
        try:
            if (
                is_photo_id(entry.name)
                and entry.is_file()
                and not entry.is_symlink()
                and entry.stat().st_mtime < cutoff
            ):
                entry.unlink()
                deleted += 1
        except OSError:
            continue
    return deleted
