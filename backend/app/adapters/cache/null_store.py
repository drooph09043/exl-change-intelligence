"""No-op cache: every read is a miss, every write is discarded.

The safe default when Redis is not configured or not reachable. Every
cache-backed read path must treat a miss as "compute it" rather than an
error, so this store is functionally indistinguishable from "caching is
turned off" -- it exists so callers never need an `if cache is not None`
check.
"""

from __future__ import annotations

from app.adapters.cache.base import CacheStore


class NullCacheStore(CacheStore):
    """Always misses; never raises."""

    def get(self, key: str) -> str | None:
        return None

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        return None

    def delete(self, key: str) -> None:
        return None

    def incr(self, key: str, *, ttl_seconds: int) -> int:
        # Always 0 so rate-limit callers' "count > limit" check never trips.
        return 0

    def health(self) -> dict[str, object]:
        return {"backend": "null", "healthy": True, "detail": "caching disabled"}
