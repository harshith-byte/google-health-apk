"""Validating and storing uploaded food photos."""

import re
import uuid
from pathlib import Path

MAX_PHOTO_BYTES = 5 * 1024 * 1024

EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

# Photo ids are generated here and are the only form accepted back from a
# client, so a request can never name a path outside the photo directory.
PHOTO_ID_PATTERN = r"^[0-9a-f]{32}\.(jpg|png|webp)$"
_PHOTO_ID_RE = re.compile(PHOTO_ID_PATTERN)


class InvalidPhotoError(ValueError):
    """The upload is empty, too large, or not a JPEG, PNG or WebP image."""


class PhotoStorageError(Exception):
    """The photo could not be written to disk."""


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


def save_photo(photo_dir: Path, data: bytes, media_type: str) -> str:
    """Write a validated photo to disk and return its id."""
    photo_id = uuid.uuid4().hex + EXTENSIONS[media_type]
    try:
        photo_dir.mkdir(parents=True, exist_ok=True)
        (photo_dir / photo_id).write_bytes(data)
    except OSError as exc:
        raise PhotoStorageError("The photo could not be stored") from exc
    return photo_id


def photo_exists(photo_dir: Path, photo_id: str) -> bool:
    """True if photo_id has the expected form and names a stored photo."""
    if not _PHOTO_ID_RE.fullmatch(photo_id):
        return False
    try:
        return (photo_dir / photo_id).is_file()
    except OSError:
        return False
