from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelpulse.db import get_session
from modelpulse.errors import Forbidden, Unauthorized
from modelpulse.models import ApiKey, Role, User
from modelpulse.security import decode_access_token, hash_api_key

Db = Annotated[Session, Depends(get_session)]
_bearer = OAuth2PasswordBearer("/api/v1/auth/login", auto_error=False)
_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class Principal:
    role: Role
    label: str
    user: User | None = None

    @property
    def user_id(self) -> str | None:
        return self.user.id if self.user else None


def current_principal(
    db: Db,
    token: Annotated[str | None, Depends(_bearer)],
    api_key: Annotated[str | None, Depends(_key_header)],
) -> Principal:
    if api_key:
        key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(api_key)))
        if key is None or key.revoked_at is not None:
            raise Unauthorized("The API key is invalid or revoked.")
        now = datetime.now(UTC)
        if key.last_used_at is None or now - key.last_used_at > timedelta(minutes=1):
            key.last_used_at = now
        return Principal(key.role, f"key:{key.name}")
    if token:
        claims = decode_access_token(token)
        user = db.get(User, claims["sub"])
        if user is None or not user.is_active or user.token_version != claims["tv"]:
            raise Unauthorized("Your session is no longer valid. Sign in again.")
        return Principal(user.role, user.email, user)
    raise Unauthorized("Sign in or send an X-API-Key header.")


def require(*roles: Role) -> Callable[[Principal], Principal]:
    def check(p: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if p.role not in roles:
            raise Forbidden(f"The '{p.role.value}' role cannot do this.")
        return p

    return check


Viewer = Annotated[Principal, Depends(require(Role.viewer, Role.engineer, Role.admin))]
Engineer = Annotated[Principal, Depends(require(Role.engineer, Role.admin))]
Admin = Annotated[Principal, Depends(require(Role.admin))]
Ingestor = Annotated[Principal, Depends(require(Role.ingest, Role.engineer, Role.admin))]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
