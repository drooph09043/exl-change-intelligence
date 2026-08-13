"""Redis-backed cache store.

A thin wrapper over `redis.Redis` -- all TTL and key-shape decisions live in
the callers (`app.services.*`), not here. Connection errors are translated to
`CacheError` so `app.adapters.cache.factory` can decide whether to fall back,
exactly as `app.adapters.graph.neo4j_store` does for `GraphStoreError`.
"""

from __future__ import annotations

import redis

from app.adapters.cache.base import CacheStore
from app.core.exceptions import CacheError
from app.core.logging import get_logger

logger = get_logger(__name__)


class RedisCacheStore(CacheStore):
    """`CacheStore` implementation backed by a real Redis connection."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: redis.Redis = redis.Redis.from_url(
            url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
        )

    def connect(self) -> None:
        """Verify connectivity. Raises `CacheError` when Redis is unreachable."""
        try:
            self._client.ping()
        except redis.RedisError as exc:
            raise CacheError(f"Could not connect to Redis at {self._url}: {exc}") from exc

    def get(self, key: str) -> str | None:
        try:
            return self._client.get(key)
        except redis.RedisError as exc:
            logger.warning("redis_get_failed", extra={"key": key, "error": str(exc)})
            return None

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        try:
            self._client.set(key, value, ex=ttl_seconds)
        except redis.RedisError as exc:
            logger.warning("redis_set_failed", extra={"key": key, "error": str(exc)})

    def delete(self, key: str) -> None:
        try:
            self._client.delete(key)
        except redis.RedisError as exc:
            logger.warning("redis_delete_failed", extra={"key": key, "error": str(exc)})

    def incr(self, key: str, *, ttl_seconds: int) -> int:
        try:
            with self._client.pipeline() as pipe:
                pipe.incr(key)
                # nx=True: only the first increment in a window sets the
                # expiry, so later calls extend nothing and the window is
                # fixed from the first hit rather than sliding on every call.
                pipe.expire(key, ttl_seconds, nx=True)
                count, _ = pipe.execute()
                return int(count)
        except redis.RedisError as exc:
            logger.warning("redis_incr_failed", extra={"key": key, "error": str(exc)})
            return 0

    def health(self) -> dict[str, object]:
        try:
            self._client.ping()
            return {"backend": "redis", "healthy": True, "detail": self._url}
        except redis.RedisError as exc:
            return {"backend": "redis", "healthy": False, "detail": str(exc)}
