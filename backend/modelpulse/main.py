"""FastAPI application."""

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException

from modelpulse import __version__
from modelpulse.api import auth, monitoring, predictions, registry
from modelpulse.api.deps import client_ip
from modelpulse.config import get_settings
from modelpulse.db import get_engine
from modelpulse.errors import AppError, RateLimited, TooLarge
from modelpulse.logs import configure_logging, get_logger
from modelpulse.ratelimit import get_limiter
from modelpulse.services.ingestion import record_failure

log = get_logger("modelpulse.http")


def _error(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": jsonable_encoder(details)}}
    return JSONResponse(body, status_code=status)


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    app = FastAPI(
        title="ModelPulse",
        version=__version__,
        description="ML model monitoring, observability and evaluation.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid.uuid4().hex[:16]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        body_limit = (max(s.max_upload_mb, s.max_artifact_mb) + 1) << 20
        length = request.headers.get("content-length", "")
        try:
            if request.url.path.startswith("/api/v1"):
                get_limiter().hit(f"ip:{client_ip(request)}", s.requests_per_minute)
            if length.isdigit() and int(length) > body_limit:
                raise TooLarge("The request body is too large.")
            response = await call_next(request)
        except (RateLimited, TooLarge) as exc:
            response = _error(exc.status, exc.code, exc.message, exc.details)
        except Exception:
            log.exception("unhandled_error", path=request.url.path)
            response = _error(
                500,
                "internal",
                f"Something failed on the server. Quote request {request_id} when reporting it.",
            )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Cache-Control", "no-store")
        log.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

    # Added last so it is outermost and error responses carry CORS headers too.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
        expose_headers=["X-Request-ID"],
    )

    @app.exception_handler(AppError)
    def app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(HTTPException)
    def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return _error(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Inputs are left out of the response because they can hold passwords or user data.
        problems = [
            {"field": ".".join(str(p) for p in e["loc"][1:]), "error": e["msg"]}
            for e in exc.errors()[:20]
        ]
        first = problems[0]
        message = f"{first['field']}: {first['error']}" if first["field"] else first["error"]
        parts = request.url.path.split("/")
        if len(parts) > 5 and parts[3] == "versions" and parts[5] == "predictions":
            _record_rejected(parts[4], message, problems)
        return _error(422, "invalid", message, problems)

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/health/ready", tags=["health"])
    def ready() -> JSONResponse:
        try:
            with get_engine().connect() as c:
                revision = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception as exc:
            log.warning("not_ready", error=str(exc))
            return JSONResponse({"status": "unavailable", "database": "error"}, status_code=503)
        return JSONResponse({"status": "ok", "database": "ok", "schema_revision": revision})

    for module in (auth, registry, predictions, monitoring):
        app.include_router(module.router, prefix="/api/v1")
    return app


def _record_rejected(version_id: str, message: str, problems: list[dict[str, Any]]) -> None:
    """Malformed prediction events count as ingestion failures when the version exists."""
    from modelpulse.db import session_factory
    from modelpulse.models import ModelVersion

    with session_factory()() as db:
        known = db.get(ModelVersion, version_id) is not None
    if known:
        record_failure("api", message, version_id, {"errors": problems})
