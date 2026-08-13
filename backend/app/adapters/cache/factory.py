"""Cache store selection and process-wide lifecycle.

Mirrors `app.adapters.graph.factory`: if Redis is configured but unreachable
at startup, the platform falls back to the no-op store and logs loudly rather
than refusing to boot or failing any read that would otherwise be cached.
"""

from __future__ import annotations

import threading

from app.adapters.cache.base import CacheStore
from app.adapters.cache.null_store import NullCacheStore
from app.core.config import settings
from app.core.exceptions import CacheError
from app.core.logging import get_logger

logger = get_logger(__name__)

_store: CacheStore | None = None
_lock = threading.Lock()


def create_cache_store() -> CacheStore:
    """Instantiate (but do not cache) a cache store for the current settings."""
    if not settings.cache_enabled or not settings.redis_url:
        return NullCacheStore()

    try:
        from app.adapters.cache.redis_store import RedisCacheStore

        store: CacheStore = RedisCacheStore(settings.redis_url)
        store.connect()  # type: ignore[attr-defined]
        logger.info("cache_store_ready", extra={"backend": "redis"})
        return store
    except (CacheError, Exception) as exc:  # noqa: BLE001 - never fail boot on this
        logger.warning(
            "redis_unavailable_falling_back_to_null_cache",
            extra={"url": settings.redis_url, "error": str(exc)},
        )
        return NullCacheStore()


def get_cache_store() -> CacheStore:
    """Return the process-wide cache store, creating it on first use."""
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = create_cache_store()
    return _store


def reset_cache_store() -> None:
    """Forget the cached store. Used by tests and settings changes."""
    global _store
    with _lock:
        _store = None
