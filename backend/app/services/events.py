"""In-process publish/subscribe for platform change events.

The lineage canvas needs to react the moment a schema edit lands, without the
browser polling for it. This module is the server half of that: mutating routes
`publish()` an event, and the SSE route at `GET /api/events` holds one
`subscribe()` generator open per connected browser.

Deliberately in-process and dependency-free -- no Redis, no broker. That is
correct for a single service and keeps the zero-infrastructure quickstart
intact, but it is also the module's ceiling: with more than one Uvicorn worker,
a subscriber attached to worker A never sees an event published by worker B.
The same constraint already forces `GRAPH_BACKEND=neo4j` in deployed
environments; a multi-worker deployment needs a shared broker here too, behind
this same `publish`/`subscribe` pair.

Threading: FastAPI runs sync route handlers in a worker thread, so `publish` is
called off the event loop while subscribers live on it. Each subscriber records
the loop it was created on and events are handed over with
`call_soon_threadsafe`, which is the only safe way to feed an `asyncio.Queue`
from another thread.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Dropped-event ceiling per subscriber. A browser that stops reading (a
#: backgrounded tab, a stalled connection) must not grow the queue without
#: bound; past this the oldest events are discarded and the client resyncs on
#: its next full fetch.
MAX_QUEUED_EVENTS = 256

EventType = Literal[
    "schema.draft_created",
    "schema.mutated",
    "schema.draft_published",
    "schema.draft_discarded",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PlatformEvent(BaseModel):
    """One change worth telling every connected browser about.

    The impact fields are the payload the lineage canvas actually renders. The
    graph itself materialises the *baseline* version, so a schema edit does not
    change its topology -- what changes is which nodes are impacted and what the
    change scores. Carrying that here means the canvas can repaint from the
    event alone, and only needs a full refetch when the user asks for detail.

    Attributes:
        type: What happened.
        version: The schema version the change landed on.
        summary: One-line human description, safe to show in a toast.
        table: Table the change targeted, when applicable.
        column: Column the change targeted, when applicable.
        baseline: Version the impact was computed against.
        impacted_node_ids: Lineage node ids to highlight, most severe first.
        impacted_count: Total impacted assets.
        risk_score: 0-100 deterministic score, or `None` when not computed.
        risk_level: Matching severity band.
        occurred_at: Server time the event was published.
    """

    type: EventType
    version: str
    summary: str
    table: str | None = None
    column: str | None = None
    baseline: str | None = None
    impacted_node_ids: list[str] = Field(default_factory=list)
    impacted_count: int = 0
    risk_score: float | None = None
    risk_level: str | None = None
    occurred_at: datetime = Field(default_factory=_utcnow)


class _Subscriber:
    """One connected client's queue, bound to the loop it was created on."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[PlatformEvent] = asyncio.Queue()
        self.loop = asyncio.get_running_loop()
        self.dropped = 0

    def offer(self, event: PlatformEvent) -> None:
        """Hand an event to this subscriber from any thread."""
        if self.queue.qsize() >= MAX_QUEUED_EVENTS:
            self.dropped += 1
            return
        try:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, event)
        except RuntimeError:
            # The loop is closed: the client went away between our snapshot of
            # the subscriber list and this hand-off. Nothing to do.
            self.dropped += 1


class EventBus:
    """Fan-out of `PlatformEvent`s to every connected subscriber."""

    def __init__(self) -> None:
        self._subscribers: set[_Subscriber] = set()
        self._lock = threading.Lock()

    @property
    def subscriber_count(self) -> int:
        """How many clients are currently attached."""
        with self._lock:
            return len(self._subscribers)

    def publish(self, event: PlatformEvent) -> int:
        """Deliver an event to every subscriber.

        Safe to call from a sync route handler running in a worker thread.

        Args:
            event: The event to fan out.

        Returns:
            The number of subscribers it was offered to.
        """
        with self._lock:
            targets = list(self._subscribers)

        for subscriber in targets:
            subscriber.offer(event)

        logger.info(
            "event_published",
            extra={
                "type": event.type,
                "version": event.version,
                "subscribers": len(targets),
                "impacted": event.impacted_count,
            },
        )
        return len(targets)

    async def subscribe(self) -> AsyncIterator[PlatformEvent]:
        """Yield events until the consumer stops iterating.

        The subscriber is unregistered on exit, including when the client
        disconnects and the generator is closed from underneath us.
        """
        subscriber = _Subscriber()
        with self._lock:
            self._subscribers.add(subscriber)
        logger.info("event_subscriber_attached", extra={"total": self.subscriber_count})

        try:
            while True:
                yield await subscriber.queue.get()
        finally:
            with self._lock:
                self._subscribers.discard(subscriber)
            logger.info(
                "event_subscriber_detached",
                extra={"total": self.subscriber_count, "dropped": subscriber.dropped},
            )


_bus: EventBus | None = None
_bus_lock = threading.Lock()


def get_event_bus() -> EventBus:
    """Return the process-wide event bus, creating it on first use."""
    global _bus
    if _bus is None:
        with _bus_lock:
            if _bus is None:
                _bus = EventBus()
    return _bus


def reset_event_bus() -> None:
    """Forget the cached bus. Used by tests."""
    global _bus
    with _bus_lock:
        _bus = None
