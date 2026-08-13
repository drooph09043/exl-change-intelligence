"""Prometheus request metrics.

A thin wrapper around `prometheus_client` so `app/main.py` only has to import
two names. Metrics are process-local, in-memory counters -- there is nothing
to configure and nothing that can fail at import time, consistent with the
platform's "never block startup" posture.
"""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests received.",
    ["method", "path", "status_code"],
)

REQUEST_LATENCY_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds.",
    ["method", "path"],
)


def route_label(request) -> str:  # type: ignore[no-untyped-def]
    """The route's path template (`/api/assets/{asset_id}`), not the raw URL.

    Falls back to the raw path when no route matched (e.g. a 404), which is
    bounded in practice -- there are only so many typo'd paths a real client
    sends before giving up.
    """
    route = request.scope.get("route")
    return getattr(route, "path", None) or request.url.path


def render_latest() -> tuple[bytes, str]:
    """Return the current metrics snapshot and its content type."""
    return generate_latest(), CONTENT_TYPE_LATEST
