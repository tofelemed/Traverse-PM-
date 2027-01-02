"""FastAPI application (ARC-001 §2.2 web role, §7.3)."""

from __future__ import annotations

import logging
import math
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

import pmp
from pmp.api import (
    admin,
    alerts,
    assets,
    auth,
    backfill,
    calculated,
    cases,
    content,
    diagnostics,
    dq,
    events,
    forecasts,
    history,
    ingest,
    loops,
    maintenance,
    models,
    notifications,
    ops,
    outages,
    packs,
    profiles,
    registry,
    reports,
    results,
    reviews,
    starts,
    templates,
    users,
)
from pmp.api.bodies import BodyLimits
from pmp.api.deps import database_of, resolve_user
from pmp.api.frontend import mount_frontend
from pmp.api.problems import ProblemError, problem_response
from pmp.api.ratelimit import RateLimiter
from pmp.core import (
    AccessDeniedError,
    Database,
    Settings,
    TimeSeriesError,
    log_context,
    series_of,
)
from pmp.notifications import configure_tuning

DOCS_PATH = "/api/v1/docs"
OPENAPI_PATH = "/api/v1/openapi.json"
# The front end is served from this origin only: its scripts, styles (ECharts and React
# set inline styles), canvas images and the API, and it may not be framed.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
# Only with PMP_API_DOCS: FastAPI's page loads Swagger UI from here and starts it inline.
DOCS_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)
logger = logging.getLogger(__name__)
REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DEFAULT_INGEST_RATE = 50.0
DEFAULT_LOGIN_FAILURES = 10


def _database_says(error: DBAPIError) -> str:
    """The database's own one-line reason, without the statement or its values."""
    diag = getattr(error.orig, "diag", None)
    primary = getattr(diag, "message_primary", None)
    return str(primary) if primary else "The database refused the change."


def _protect(request: Request, response: Response, *, secure: bool) -> None:
    """ARC §9.3 / ASVS headers on every response (plan 6.7)."""
    headers = response.headers
    path = request.url.path
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "same-origin")
    headers.setdefault("X-Frame-Options", "DENY")
    if path.startswith("/api/"):  # ASVS 8.2.1: no API data in caches
        headers.setdefault("Cache-Control", "no-store")
    headers.setdefault(
        "Content-Security-Policy",
        DOCS_POLICY if path == DOCS_PATH else CONTENT_SECURITY_POLICY,
    )
    if secure:
        headers.setdefault("Strict-Transport-Security", "max-age=31536000")


def _request_id(request: Request) -> str:
    supplied = request.headers.get(REQUEST_ID_HEADER, "")
    return supplied if _VALID_REQUEST_ID.match(supplied) else uuid.uuid4().hex


PROBLEM_SCHEMA = {
    "type": "object",
    "description": "RFC 9457 problem details (ARC §7.3)",
    "required": ["type", "title", "status", "code"],
    "properties": {
        "type": {"type": "string"},
        "title": {"type": "string"},
        "status": {"type": "integer"},
        "code": {"type": "string", "description": "stable error code, e.g. not_found"},
        "detail": {"type": "string"},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"location": {"type": "string"}, "message": {"type": "string"}},
            },
        },
    },
    "additionalProperties": True,
}
_PROBLEM_REF = {"$ref": "#/components/schemas/Problem"}


def _openapi(app: FastAPI) -> dict[str, Any]:
    """The generated document, corrected to say what the API does: schema errors are 400
    problem details (not FastAPI's 422), and every operation can answer with a problem."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title, version=app.version, routes=app.routes, description=app.description
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    components["Problem"] = PROBLEM_SCHEMA
    for name in ("HTTPValidationError", "ValidationError"):
        components.pop(name, None)
    problem = {"application/problem+json": {"schema": _PROBLEM_REF}}
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            responses = operation.setdefault("responses", {})
            if responses.pop("422", None) is not None:
                responses["400"] = {"description": "Invalid request", "content": problem}
            responses["default"] = {"description": "Error (problem details)", "content": problem}
    app.openapi_schema = schema
    return schema


def create_app_from_env() -> FastAPI:
    """The app for one of several web processes (uvicorn's factory, PMP_WEB_WORKERS > 1)."""
    from pmp.core import configure_logging, get_settings

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    return create_app(settings=settings)


def create_app(*, settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    """Build the app. Settings and database are created on first use if not given."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        hub = getattr(app.state, "event_hub", None)
        if hub is not None:
            hub.stop()

    app = FastAPI(
        lifespan=lifespan,
        title="Predictive Maintenance Platform",
        version=pmp.__version__,
        openapi_url=None,  # both are routes below, with their own rules on who may read them
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.database = database
    if settings is not None:
        configure_tuning(settings.notify_per_alert_minutes, settings.plant_timezone)
    # One limiter per process: with several web processes each takes its share.
    app.state.ingest_rate_limiter = RateLimiter(
        settings.ingest_rate_limit / settings.web_workers if settings else DEFAULT_INGEST_RATE
    )

    per_process = math.ceil(
        (settings.login_failures_per_minute if settings else DEFAULT_LOGIN_FAILURES)
        / (settings.web_workers if settings else 1)
    )
    app.state.sign_in_limiter = RateLimiter(per_process / 60, burst=per_process)

    # Added first, so innermost: a refusal also gets the request id and the headers below.
    app.add_middleware(BodyLimits)

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.state.request_id = _request_id(request)
        with log_context(request_id=request_id):
            response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    secure = settings.session_cookie_secure if settings else True

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        _protect(request, response, secure=secure)
        return response

    @app.exception_handler(ProblemError)
    async def handle_problem(_request: Request, error: ProblemError) -> Response:
        return problem_response(error)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request: Request, error: RequestValidationError) -> Response:
        # The spec uses 400 for schema errors (ARC §7.1.1), not FastAPI's default 422.
        errors = [
            {"location": ".".join(str(p) for p in e["loc"]), "message": e["msg"]}
            for e in error.errors()
        ]
        return problem_response(
            ProblemError(
                400, "invalid_request", "Request does not match the schema", errors=errors[:50]
            )
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(_request: Request, error: StarletteHTTPException) -> Response:
        """404, 405 and the like as problem+json too (ARC §7.3)."""
        codes = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large"}
        title = str(error.detail) if error.detail else "HTTP error"
        return problem_response(
            ProblemError(
                error.status_code,
                codes.get(error.status_code, "http_error"),
                title,
                headers=dict(error.headers or {}),
            )
        )

    @app.exception_handler(DataError)
    async def handle_bad_value(_request: Request, error: DataError) -> Response:
        """A value the database cannot store (too long, out of range, not a number): the
        request is at fault, not the server. Without a statement it was not the database that
        refused: a stored value could not be read."""
        if error.statement is None:
            logger.error("A stored value cannot be read: %s", error.orig)
            return problem_response(
                ProblemError(500, "unreadable_value", "A stored value cannot be read")
            )
        return problem_response(
            ProblemError(400, "invalid_value", "A value cannot be stored", _database_says(error))
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity(_request: Request, error: IntegrityError) -> Response:
        """A database rule refused the change: a duplicate, a record still in use, or a value
        outside the allowed ones."""
        state = getattr(error.orig, "sqlstate", None)
        status, code, title = {
            "23505": (409, "exists", "It exists already"),
            "23503": (409, "in_use", "Other records depend on it"),
        }.get(state or "", (400, "invalid_value", "The database refused the value"))
        return problem_response(ProblemError(status, code, title, _database_says(error)))

    @app.exception_handler(TimeSeriesError)
    async def handle_store(_request: Request, error: TimeSeriesError) -> Response:
        """A gateway keeps the batch and sends it again on 503 (ICD §3)."""
        logger.error("Time-series store: %s", error)
        return problem_response(
            ProblemError(503, "storage_unavailable", "The time-series store is not available")
        )

    @app.exception_handler(PoolTimeout)
    async def handle_busy(request: Request, error: PoolTimeout) -> Response:
        logger.warning("No database connection was free for %s", request.url.path)
        return problem_response(
            ProblemError(
                503, "busy", "The server is busy", "Try again in a moment.",
                headers={"Retry-After": "5"},
            )
        )  # fmt: skip

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, error: Exception) -> Response:
        """Runs outside the middlewares above, so it adds what they would have."""
        request_id = getattr(request.state, "request_id", "")
        with log_context(request_id=request_id):
            logger.exception("Unhandled error", exc_info=error)
        response = problem_response(
            ProblemError(500, "internal_error", "Internal error", "See the server log.")
        )
        response.headers[REQUEST_ID_HEADER] = request_id
        _protect(request, response, secure=secure)
        return response

    @app.exception_handler(AccessDeniedError)
    async def handle_denied(_request: Request, error: AccessDeniedError) -> Response:
        return problem_response(ProblemError(403, "forbidden", "Not allowed", str(error)))

    @app.get("/healthz", tags=["operations"], summary="Liveness check")
    def healthz() -> dict[str, str]:
        """Returns OK while the process is serving requests. Does not touch the database."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["operations"], summary="Readiness check (storage reachable)")
    def readyz(request: Request) -> dict[str, str]:
        try:
            with database_of(request).session() as session:
                session.execute(text("SELECT 1"))
                series_of(session).query("show version")
        except Exception:
            raise ProblemError(503, "not_ready", "Storage unreachable") from None
        return {"status": "ready"}

    app.openapi = lambda: _openapi(app)  # type: ignore[method-assign]
    docs = settings is not None and settings.api_docs

    @app.get(OPENAPI_PATH, include_in_schema=False)
    def api_description(request: Request) -> JSONResponse:
        """For the signed-in, except beside the interactive page, which reads it first."""
        if not docs:
            resolve_user(request)
        return JSONResponse(app.openapi())

    if docs:

        @app.get(DOCS_PATH, include_in_schema=False)
        def interactive_description() -> Response:
            return get_swagger_ui_html(openapi_url=OPENAPI_PATH, title=app.title)

    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(assets.router)
    app.include_router(calculated.router)
    app.include_router(loops.router)
    app.include_router(maintenance.router)
    app.include_router(outages.router)
    app.include_router(models.router)
    app.include_router(models.versions)
    app.include_router(starts.router)
    app.include_router(diagnostics.router)
    app.include_router(content.router)
    app.include_router(forecasts.router)
    app.include_router(cases.router)
    app.include_router(notifications.router)
    app.include_router(templates.router)
    app.include_router(alerts.router)
    app.include_router(registry.router)
    app.include_router(dq.router)
    app.include_router(users.router)
    app.include_router(events.router)
    app.include_router(ingest.router)
    app.include_router(results.router)
    app.include_router(ops.router)
    app.include_router(backfill.router)
    app.include_router(history.router)
    app.include_router(reviews.router)
    app.include_router(profiles.router)
    app.include_router(packs.router)
    app.include_router(reports.router)
    # Last, so the API and operations endpoints always win over the app's catch-all route.
    if settings is not None and settings.frontend_dir is not None:
        if mount_frontend(app, settings.frontend_dir):
            logger.info("Serving the front end from %s", settings.frontend_dir)
        else:
            logger.warning("No front-end build in %s; serving the API only", settings.frontend_dir)
    return app
