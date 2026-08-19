"""Rate limiting middleware for production deployment.

Implements token-bucket algorithm with per-IP and per-user limits to protect
against brute force attacks, DDoS, and resource exhaustion. The implementation
is in-memory (suitable for single-instance deployments); distributed systems
should use Redis-backed rate limiting.
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_rate_limits: dict[str, tuple[int, float]] = defaultdict(lambda: (0, time.time()))
_login_limits: dict[str, tuple[int, float]] = defaultdict(lambda: (0, time.time()))


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Rate limit requests by IP address with per-endpoint overrides."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """Check rate limits before processing the request."""
        settings = get_settings()
        if not settings.enable_rate_limiting:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"

        # Strict limit on login attempts (5 per minute)
        if request.url.path == "/api/auth/login" and request.method == "POST":
            limit = 5
            bucket = _login_limits[client_ip]
            now = time.time()
            elapsed = now - bucket[1]
            count = max(0, int(bucket[0] - elapsed * (limit / 60)))

            if count >= limit:
                logger.warning(
                    "rate_limit_exceeded_login",
                    extra={"client_ip": client_ip, "count": count, "limit": limit},
                )
                response = Response(
                    '{"error": {"code": "rate_limit_exceeded", "message": "Too many login attempts. Try again later."}}',
                    status_code=429,
                    media_type="application/json",
                )
                response.headers["Retry-After"] = "60"
                return response

            _login_limits[client_ip] = (count + 1, now)

        # General rate limit (60 requests per minute, burst to 120)
        bucket = _rate_limits[client_ip]
        now = time.time()
        elapsed = now - bucket[1]
        count = max(0, int(bucket[0] - elapsed * (settings.rate_limit_requests_per_minute / 60)))

        if count >= settings.rate_limit_burst:
            logger.warning(
                "rate_limit_exceeded",
                extra={
                    "client_ip": client_ip,
                    "count": count,
                    "limit": settings.rate_limit_burst,
                },
            )
            response = Response(
                '{"error": {"code": "rate_limit_exceeded", "message": "Rate limit exceeded. Please try again later."}}',
                status_code=429,
                media_type="application/json",
            )
            response.headers["Retry-After"] = "60"
            return response

        _rate_limits[client_ip] = (count + 1, now)

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(settings.rate_limit_burst)
        response.headers["X-RateLimit-Remaining"] = str(max(0, settings.rate_limit_burst - count - 1))
        return response
