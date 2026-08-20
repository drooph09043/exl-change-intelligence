"""ASGI application entry point.

Wires logging, CORS, the versioned API router, the unauthenticated health
probe, structured error handling and a request-id/timing middleware around the
FastAPI instance. `bootstrap_platform()` runs both eagerly (so the platform is
ready the instant the module is imported -- e.g. under a bare `TestClient(app)`
that never triggers ASGI lifespan events) and again from the lifespan context
(the path a real server such as uvicorn uses); the second call is a cheap no-op
once the first has succeeded. Either way, a bootstrap failure is logged and
never prevents the application from serving requests.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.rate_limit import RateLimitMiddleware
from app.schemas.common import ComponentHealth, HealthResponse

logger = get_logger(__name__)


def _run_bootstrap(*, phase: str) -> None:
    """Run `bootstrap_platform`, logging but never raising on failure.

    Args:
        phase: ``"eager"`` or ``"lifespan"``, recorded in the log line so the
            two call sites are distinguishable when diagnosing a slow or
            degraded startup.
    """
    try:
        from app.services.bootstrap import bootstrap_platform

        report = bootstrap_platform()
        logger.info(
            "platform_bootstrap_complete",
            extra={
                "phase": phase,
                "bootstrapped": report.get("bootstrapped"),
                "degraded": report.get("degraded"),
                "skipped": report.get("skipped", False),
                "duration_ms": report.get("duration_ms"),
            },
        )
    except Exception:  # noqa: BLE001 - startup must never crash the app
        logger.exception("platform_bootstrap_failed", extra={"phase": phase})


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Bootstrap on startup; release the graph store connection on shutdown."""
    _run_bootstrap(phase="lifespan")
    yield
    try:
        from app.adapters.graph.factory import get_graph_store

        get_graph_store().close()
    except Exception as exc:  # noqa: BLE001 - shutdown must not raise
        logger.warning("graph_store_close_failed", extra={"error": str(exc)})


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach a correlation id to every request and log how long it took."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-Ms"] = str(duration_ms)
        logger.info(
            "request_completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response


def _component_health(payload: dict[str, Any], *, healthy: bool, detail: str | None) -> ComponentHealth:
    """Project a `{...}.health()` payload onto the `ComponentHealth` DTO."""
    extra = {k: v for k, v in payload.items() if k not in {"healthy", "detail", "status"}}
    return ComponentHealth(healthy=healthy, detail=detail, **extra)


def _database_health() -> ComponentHealth:
    try:
        from app.db.session import db_health

        payload = db_health()
        return _component_health(
            payload, healthy=payload.get("status") == "ok", detail=payload.get("detail")
        )
    except Exception as exc:  # noqa: BLE001 - health must never 500
        return ComponentHealth(healthy=False, detail=str(exc))


def _graph_health() -> ComponentHealth:
    try:
        from app.adapters.graph.factory import get_graph_store

        payload = get_graph_store().health()
        return _component_health(
            payload, healthy=bool(payload.get("healthy", False)), detail=payload.get("detail")
        )
    except Exception as exc:  # noqa: BLE001 - health must never 500
        return ComponentHealth(healthy=False, detail=str(exc))


def _llm_health() -> ComponentHealth:
    try:
        from app.adapters.llm.factory import get_llm_provider

        payload = get_llm_provider().health()
        return _component_health(
            payload, healthy=bool(payload.get("healthy", False)), detail=payload.get("detail")
        )
    except Exception as exc:  # noqa: BLE001 - health must never 500
        return ComponentHealth(healthy=False, detail=str(exc))


def create_app() -> FastAPI:
    """Build and fully wire the FastAPI application.

    Returns:
        A ready-to-serve `FastAPI` instance. Nothing here can raise on a
        partially-built environment: missing subsystems degrade individual
        routes to a `503`, not a failed import.
    """
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=_lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(RateLimitMiddleware)

    # Explicit rather than "*": the API is credentialed, and a wildcard method
    # and header list paired with `allow_credentials` is broader than anything
    # this frontend needs. These are the verbs and headers it actually sends.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        max_age=600,
    )

    # Rejects requests whose Host header does not match the deployment, which
    # is what stops a DNS-rebinding or host-header attack reaching the app. Only
    # in deployed environments: locking it down locally would break access via
    # 127.0.0.1, a LAN address or a container hostname, all of which are normal
    # during development.
    if settings.environment in {"staging", "production"}:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=settings.allowed_hosts or ["*"],
        )

    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["health"],
        summary="Unauthenticated liveness and readiness probe",
    )
    def health() -> HealthResponse:
        """Report the health of the app plus its database, graph and LLM."""
        database = _database_health()
        graph = _graph_health()
        llm = _llm_health()
        overall_ok = database.healthy and graph.healthy and llm.healthy
        return HealthResponse(
            status="ok" if overall_ok else "degraded",
            app={
                "name": settings.app_name,
                "version": settings.app_version,
                "environment": settings.environment,
            },
            database=database,
            graph=graph,
            llm=llm,
            checked_at=datetime.now(timezone.utc),
        )

    # Bootstrap immediately so the platform is demo-ready even when the ASGI
    # server (or a bare `TestClient`) never drives the lifespan context.
    _run_bootstrap(phase="eager")

    return app


app = create_app()
