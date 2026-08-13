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

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.metrics import REQUEST_COUNT, REQUEST_LATENCY_SECONDS, render_latest, route_label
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


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach standard hardening headers to every response.

    HSTS is safe to send even over a plain-HTTP local dev server: browsers
    only act on it once they've seen it over HTTPS at least once, so it is a
    no-op for `scripts/dev.sh` and load-bearing the moment TLS terminates in
    front of this app in production.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


class MetricsMiddleware(BaseHTTPMiddleware):
    """Record a Prometheus request counter and latency histogram per route.

    Uses the matched route's path template (`/api/assets/{asset_id}`), not
    the raw URL, so per-request identifiers never explode metric cardinality.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - started
        path = route_label(request)
        REQUEST_COUNT.labels(
            method=request.method, path=path, status_code=str(response.status_code)
        ).inc()
        REQUEST_LATENCY_SECONDS.labels(method=request.method, path=path).observe(duration)
        return response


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


def _cache_health() -> ComponentHealth:
    try:
        from app.adapters.cache.factory import get_cache_store

        payload = get_cache_store().health()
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
    settings.check_production_safety()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=_lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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
        cache = _cache_health()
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
            cache=cache,
            checked_at=datetime.now(timezone.utc),
        )

    @app.get(
        "/metrics",
        tags=["health"],
        summary="Prometheus request metrics",
        include_in_schema=False,
    )
    def metrics() -> Response:
        """Expose request count and latency histograms for scraping."""
        body, content_type = render_latest()
        return Response(content=body, media_type=content_type)

    # Bootstrap immediately so the platform is demo-ready even when the ASGI
    # server (or a bare `TestClient`) never drives the lifespan context.
    _run_bootstrap(phase="eager")

    return app


app = create_app()
