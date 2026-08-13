"""Port definition for the read-through cache.

Every cache-backed read in the platform is written entirely against this
interface, so it runs against Redis in production or a no-op store (tests, a
Redis-less demo) with no changes above this layer -- the same shape as
`app.adapters.graph.base.GraphStore`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class CacheStore(ABC):
    """Get/set/delete access to a process-external key-value cache."""

    @abstractmethod
    def get(self, key: str) -> str | None:
        """Return the raw string stored at `key`, or `None` on a miss."""

    @abstractmethod
    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        """Store `value` at `key`, expiring after `ttl_seconds`."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove `key`. A no-op when it does not exist."""

    @abstractmethod
    def incr(self, key: str, *, ttl_seconds: int) -> int:
        """Atomically increment `key` and return the new count.

        The window starts on the first increment: `ttl_seconds` is only
        applied when `key` has no expiry yet, so repeated calls within the
        window share one deadline rather than resetting it. Used for rate
        limiting -- callers that cannot get an atomic increment (a disabled
        cache) should return `0` so the caller's "count > limit" check never
        trips, degrading to "unlimited" rather than blocking real traffic.
        """

    @abstractmethod
    def health(self) -> dict[str, object]:
        """Return a health payload: `{backend, healthy, detail}`."""
