from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from modelpulse.api.deps import Admin, Db, Viewer, client_ip
from modelpulse.config import get_settings
from modelpulse.errors import Conflict, Forbidden, NotFound, Unauthorized
from modelpulse.logs import get_logger
from modelpulse.models import ApiKey, Role, User
from modelpulse.ratelimit import get_limiter
from modelpulse.schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    PasswordChange,
    Token,
    UserCreate,
    UserOut,
    UserUpdate,
)
from modelpulse.security import create_access_token, hash_password, new_api_key, verify_password

router = APIRouter(tags=["auth"])
log = get_logger(__name__)


@router.post("/auth/login")
def login(request: Request, form: Annotated[OAuth2PasswordRequestForm, Depends()], db: Db) -> Token:
    email = form.username.strip().lower()
    limit = get_settings().login_attempts_per_minute
    get_limiter().hit(f"login-ip:{client_ip(request)}", limit * 3)
    get_limiter().hit(f"login-email:{email}", limit)
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(form.password, user.password_hash if user else None) or not (
        user and user.is_active
    ):
        log.warning("login_failed", ip=client_ip(request))
        raise Unauthorized("Email or password is incorrect.")
    token, ttl = create_access_token(user.id, user.token_version)
    return Token(access_token=token, expires_in=ttl)


@router.get("/auth/me", response_model=UserOut)
def me(p: Viewer) -> User:
    if p.user is None:
        raise Forbidden("API keys have no user profile.")
    return p.user


@router.post("/auth/password")
def change_password(p: Viewer, data: PasswordChange, db: Db) -> Token:
    """Changes the password, signs out every other session and returns a new token."""
    if p.user is None:
        raise Forbidden("API keys have no password.")
    if not verify_password(data.current_password, p.user.password_hash):
        raise Forbidden("The current password is incorrect.")
    p.user.password_hash = hash_password(data.new_password)
    p.user.token_version += 1
    token, ttl = create_access_token(p.user.id, p.user.token_version)
    return Token(access_token=token, expires_in=ttl)


@router.get("/users", response_model=list[UserOut])
def list_users(_: Admin, db: Db) -> list[User]:
    return list(db.scalars(select(User).order_by(User.created_at)))


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(_: Admin, data: UserCreate, db: Db) -> User:
    email = data.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise Conflict("A user with this email already exists.")
    user = User(email=email, password_hash=hash_password(data.password), role=data.role)
    db.add(user)
    db.flush()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(_: Admin, user_id: str, data: UserUpdate, db: Db) -> User:
    # Locking the admins serialises concurrent demotions, so one admin always remains.
    admins = db.scalars(
        select(User).where(User.role == Role.admin, User.is_active).with_for_update()
    ).all()
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found.")
    demoted = (data.role is not None and data.role != Role.admin) or data.is_active is False
    if demoted and [a.id for a in admins] == [user.id]:
        raise Conflict("This is the last active admin.")
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
        user.token_version += 1
    db.flush()
    return user


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_keys(_: Admin, db: Db) -> list[ApiKey]:
    return list(db.scalars(select(ApiKey).order_by(ApiKey.created_at.desc())))


@router.post("/api-keys", status_code=201)
def create_key(p: Admin, data: ApiKeyCreate, db: Db) -> ApiKeyCreated:
    """The key is returned once and only its hash is stored."""
    plain, digest = new_api_key()
    key = ApiKey(
        name=data.name, role=data.role, prefix=plain[:10], key_hash=digest, created_by=p.user_id
    )
    db.add(key)
    db.flush()
    db.refresh(key)
    return ApiKeyCreated(**ApiKeyOut.model_validate(key).model_dump(), key=plain)


@router.delete("/api-keys/{key_id}", response_model=ApiKeyOut)
def revoke_key(_: Admin, key_id: str, db: Db) -> ApiKey:
    key = db.get(ApiKey, key_id)
    if key is None:
        raise NotFound("API key not found.")
    key.revoked_at = key.revoked_at or datetime.now(UTC)
    return key
