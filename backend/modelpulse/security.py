import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from modelpulse.config import get_settings
from modelpulse.errors import Unauthorized

_hasher = PasswordHasher()
# Verified against when the account does not exist, so response time does not reveal
# which emails are registered.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))
API_KEY_PREFIX = "mp_"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(user_id: str, token_version: int) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(UTC)
    ttl = timedelta(minutes=s.access_token_minutes)
    payload = {"sub": user_id, "tv": token_version, "iat": now, "exp": now + ttl}
    return jwt.encode(payload, s.secret_key, algorithm="HS256"), int(ttl.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            get_settings().secret_key,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "tv"]},
        )
    except jwt.PyJWTError as exc:
        raise Unauthorized("Your session is invalid or has expired. Sign in again.") from exc


def create_view_token(run_id: str, minutes: int = 5) -> str:
    """A short-lived token that opens one Evidently report and nothing else."""
    exp = datetime.now(UTC) + timedelta(minutes=minutes)
    return jwt.encode(
        {"run": run_id, "aud": "evidently", "exp": exp}, get_settings().secret_key, "HS256"
    )


def decode_view_token(token: str) -> str:
    try:
        claims = jwt.decode(
            token, get_settings().secret_key, algorithms=["HS256"], audience="evidently"
        )
        return str(claims["run"])
    except (jwt.PyJWTError, KeyError) as exc:
        raise Unauthorized("This link is invalid or has expired.") from exc


def new_api_key() -> tuple[str, str]:
    """Return (plaintext, sha256). High-entropy random keys do not need a slow hash."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, hash_api_key(key)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
