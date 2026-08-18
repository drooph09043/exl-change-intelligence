"""Event bus and the live impact overlay it carries.

The reactive canvas depends on two things being true: an edit fans out to every
connected subscriber, and the event carries the deterministic impact overlay so
the canvas can repaint without a refetch.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.services.events import (
    MAX_QUEUED_EVENTS,
    EventBus,
    PlatformEvent,
    get_event_bus,
    reset_event_bus,
)


def _event(**overrides: object) -> PlatformEvent:
    """Build a minimal event."""
    base: dict[str, object] = {
        "type": "schema.mutated",
        "version": "x-draft",
        "summary": "test",
    }
    base.update(overrides)
    return PlatformEvent(**base)  # type: ignore[arg-type]


class TestEventBus:
    @pytest.mark.asyncio
    async def test_subscriber_receives_a_published_event(self) -> None:
        bus = EventBus()
        stream = bus.subscribe()
        # Attach before publishing: a subscriber only sees events after it joins.
        task = asyncio.ensure_future(stream.__anext__())
        await asyncio.sleep(0)

        bus.publish(_event(summary="hello"))
        received = await asyncio.wait_for(task, timeout=2)

        assert received.summary == "hello"
        await stream.aclose()

    @pytest.mark.asyncio
    async def test_every_subscriber_gets_the_same_event(self) -> None:
        """Two browsers open on the canvas must both repaint."""
        bus = EventBus()
        streams = [bus.subscribe() for _ in range(3)]
        pending = [asyncio.ensure_future(s.__anext__()) for s in streams]
        await asyncio.sleep(0)

        bus.publish(_event(summary="fanout"))
        results = await asyncio.wait_for(asyncio.gather(*pending), timeout=2)

        assert [r.summary for r in results] == ["fanout"] * 3
        for stream in streams:
            await stream.aclose()

    @pytest.mark.asyncio
    async def test_publishing_with_no_subscribers_is_harmless(self) -> None:
        """A write must never depend on somebody listening."""
        assert EventBus().publish(_event()) == 0

    @pytest.mark.asyncio
    async def test_detached_subscriber_stops_receiving(self) -> None:
        bus = EventBus()
        stream = bus.subscribe()
        task = asyncio.ensure_future(stream.__anext__())
        await asyncio.sleep(0)
        bus.publish(_event())
        await asyncio.wait_for(task, timeout=2)

        await stream.aclose()
        assert bus.subscriber_count == 0
        assert bus.publish(_event()) == 0

    @pytest.mark.asyncio
    async def test_a_stalled_subscriber_cannot_grow_without_bound(self) -> None:
        """A backgrounded tab must not leak memory."""
        bus = EventBus()
        stream = bus.subscribe()
        # The generator body -- and therefore registration -- only runs once
        # it is advanced, so start it and let it block on an empty queue.
        pending = asyncio.ensure_future(stream.__anext__())
        await asyncio.sleep(0)
        assert bus.subscriber_count == 1

        for _ in range(MAX_QUEUED_EVENTS + 50):
            bus.publish(_event())
            await asyncio.sleep(0)

        subscriber = next(iter(bus._subscribers))  # noqa: SLF001 - asserting the cap
        assert subscriber.queue.qsize() <= MAX_QUEUED_EVENTS
        assert subscriber.dropped > 0

        await pending
        await stream.aclose()


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client whose catalog mutations are rolled back afterwards."""
    reset_event_bus()
    schema_dir: Path = get_settings().metadata_dir / "schemas"
    backup = {path: path.read_bytes() for path in schema_dir.glob("*.json")}

    with TestClient(app) as test_client:
        yield test_client

    for path in schema_dir.glob("*.json"):
        if path not in backup:
            path.unlink(missing_ok=True)
    for path, payload in backup.items():
        path.write_bytes(payload)

    from app.adapters.graph.factory import get_graph_store
    from app.services.catalog import get_catalog
    from app.services.graph_builder import populate_graph_store

    populate_graph_store(get_graph_store(), get_catalog(refresh=True))
    reset_event_bus()


def _auth(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin123"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


class TestMutationsAnnounceThemselves:
    """The write path must feed the canvas."""

    def _captured(self) -> list[PlatformEvent]:
        """Attach a recording subscriber to the process-wide bus."""
        captured: list[PlatformEvent] = []
        bus = get_event_bus()
        original = bus.publish

        def recording(event: PlatformEvent) -> int:
            captured.append(event)
            return original(event)

        bus.publish = recording  # type: ignore[method-assign]
        return captured

    def test_creating_a_draft_publishes(self, client: TestClient) -> None:
        headers = _auth(client)
        events = self._captured()

        client.post(
            "/api/schema/versions",
            headers=headers,
            json={"from_version": "v2", "version": "evt-draft"},
        )

        assert [e.type for e in events] == ["schema.draft_created"]

    def test_mutation_event_carries_the_impact_overlay(self, client: TestClient) -> None:
        """This payload is what lets the canvas repaint without a refetch."""
        headers = _auth(client)
        client.post(
            "/api/schema/versions",
            headers=headers,
            json={"from_version": "v2", "version": "evt-draft"},
        )
        events = self._captured()

        response = client.delete(
            "/api/schema/versions/evt-draft/tables/customers/columns/email",
            headers=headers,
        )
        assert response.status_code == 200, response.text

        assert len(events) == 1
        event = events[0]
        assert event.type == "schema.mutated"
        assert event.version == "evt-draft"
        assert event.table == "customers"
        assert event.column == "email"
        assert event.baseline == "v1"
        assert event.impacted_count > 0
        assert len(event.impacted_node_ids) == event.impacted_count
        assert event.risk_score is not None and 0 <= event.risk_score <= 100
        assert event.risk_level in {"low", "medium", "high", "critical"}

    def test_a_dry_run_announces_nothing(self, client: TestClient) -> None:
        """A preview has no side effect, so nobody should be told about it."""
        headers = _auth(client)
        client.post(
            "/api/schema/versions",
            headers=headers,
            json={"from_version": "v2", "version": "evt-draft"},
        )
        events = self._captured()

        client.delete(
            "/api/schema/versions/evt-draft/tables/customers/columns/email",
            headers=headers,
            params={"dry_run": True},
        )

        assert events == []

    def test_impact_moves_when_the_draft_changes(self, client: TestClient) -> None:
        """The whole point: editing a column changes what the canvas shows."""
        headers = _auth(client)
        client.post(
            "/api/schema/versions",
            headers=headers,
            json={"from_version": "v2", "version": "evt-draft"},
        )
        events = self._captured()

        client.delete(
            "/api/schema/versions/evt-draft/tables/customers/columns/email",
            headers=headers,
        )
        client.delete(
            "/api/schema/versions/evt-draft/tables/customers/columns/phone",
            headers=headers,
        )

        assert len(events) == 2
        first, second = events
        assert (second.impacted_count, second.risk_score) != (
            first.impacted_count,
            first.risk_score,
        )


class TestEventStreamEndpoint:
    def test_stream_requires_a_token(self, client: TestClient) -> None:
        assert client.get("/api/events").status_code == 422  # missing query param

    def test_stream_rejects_a_bad_token(self, client: TestClient) -> None:
        assert client.get("/api/events", params={"token": "not-a-jwt"}).status_code == 401
