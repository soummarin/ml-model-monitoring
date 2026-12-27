"""Local file storage. Keys are generated here; client filenames never reach the filesystem."""

import hashlib
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from modelpulse.config import get_settings
from modelpulse.errors import Invalid, NotFound, TooLarge

_KEY = re.compile(r"^(datasets|artifacts)/[0-9a-f]{32}\.[a-z]+$")


def _path(key: str) -> Path:
    if not _KEY.match(key):
        raise NotFound("Stored file not found.")
    return get_settings().storage_dir / key


def save(stream: BinaryIO, area: str, suffix: str, max_mb: int) -> tuple[str, str, int]:
    """Stream to disk while hashing. Returns (key, sha256, size)."""
    key = f"{area}/{uuid.uuid4().hex}.{suffix}"
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    try:
        with path.open("wb") as f:
            while chunk := stream.read(1 << 20):
                size += len(chunk)
                if size > max_mb << 20:
                    raise TooLarge(f"The file is larger than the {max_mb} MB limit.")
                digest.update(chunk)
                f.write(chunk)
        if size == 0:
            raise Invalid("The file is empty.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return key, digest.hexdigest(), size


def open_path(key: str) -> Path:
    path = _path(key)
    if not path.is_file():
        raise NotFound("The stored file is missing from storage.")
    return path


def delete(key: str) -> None:
    _path(key).unlink(missing_ok=True)


def safe_display_name(filename: str | None) -> str:
    base = re.split(r"[\\/]", filename or "upload")[-1]
    return re.sub(r"[^\w .()-]", "_", base)[:255] or "upload"
