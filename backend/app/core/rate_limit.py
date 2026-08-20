"""Per-client request throttling.

`POST /api/change-report/analyze` runs the whole pipeline, and on the deep
route that includes a bounded tool loop against a hosted model. One caller in a
retry loop can therefore cost real money and saturate the process. `POST
/api/chat` has the same shape. Neither had any ceiling.

A token bucket per client per route: requests are allowed while tokens remain,
tokens refill at a steady rate, and a burst is permitted up to the bucket size.
That fits the traffic better than a fixed window, which lets a caller send a
full window's worth at the boundary and the same again a moment later.

Deliberately in-process and dependency-free, like the event bus. The same
ceiling applies: with more than one worker each holds its own buckets, so the
effective limit multiplies by the worker count. A deployment that needs an
exact global limit needs a shared store behind this same interface -- which is
why the limit is configuration rather than a constant.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Routes worth protecting, mapped to requests-per-minute. Only the expensive
#: ones: throttling reads would degrade the UI for no benefit, since they are
#: cheap and the browser makes many of them per page.
DEFAULT_LIMITS: dict[str, int] = {
    "/api/change-report/analyze": 10,
    "/api/chat": 20,
}

#: Buckets for clients that have gone quiet are dropped after this long, so a
#: long-running process does not accumulate one entry per IP it has ever seen.
IDLE_EVICTION_SECONDS = 900.0


@dataclass
class _Bucket:
    """One client's allowance for one route."""

    tokens: float
    updated: float = field(default_factory=time.monotonic)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Token-bucket throttle on the expensive routes."""

    def __init__(self, app: object, limits: dict[str, int] | None = None) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._limits = dict(limits if limits is not None else DEFAULT_LIMITS)
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """Allow the request, or answer 429 with a Retry-After."""
        limit = self._limits.get(request.url.path)
        if limit is None or request.method == "OPTIONS":
            return await call_next(request)

        allowed, retry_after = self._take(self._client(request), request.url.path, limit)
        if not allowed:
            logger.warning(
                "rate_limited",
                extra={"path": request.url.path, "client": self._client(request)},
            )
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": (
                            f"Too many requests to {request.url.path}. "
                            f"This endpoint allows {limit} per minute."
                        ),
                        "detail": {"retry_after_seconds": retry_after},
                    }
                },
            )
        return await call_next(request)

    @staticmethod
    def _client(request: Request) -> str:
        """Identify the caller, honouring a single forwarded hop."""
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _take(self, client: str, path: str, limit: int) -> tuple[bool, int]:
        """Consume one token, refilling first.

        Returns:
            `(allowed, retry_after_seconds)`.
        """
        now = time.monotonic()
        per_second = limit / 60.0
        key = (client, path)

        with self._lock:
            self._sweep(now)
            bucket = self._buckets.get(key)
            if bucket is None:
                # A new client starts full, so a first request is never
                # throttled and a burst is allowed up to the limit.
                bucket = _Bucket(tokens=float(limit))
                self._buckets[key] = bucket

            elapsed = now - bucket.updated
            bucket.tokens = min(float(limit), bucket.tokens + elapsed * per_second)
            bucket.updated = now

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0

            missing = 1.0 - bucket.tokens
            return False, max(1, int(missing / per_second) + 1)

    def _sweep(self, now: float) -> None:
        """Drop buckets nobody has used recently. Caller holds the lock."""
        if now - self._last_sweep < IDLE_EVICTION_SECONDS:
            return
        self._last_sweep = now
        stale = [
            key
            for key, bucket in self._buckets.items()
            if now - bucket.updated > IDLE_EVICTION_SECONDS
        ]
        for key in stale:
            del self._buckets[key]
        if stale:
            logger.info("rate_limit_buckets_evicted", extra={"count": len(stale)})
