"""Graph store selection and process-wide lifecycle.

Chooses the backend from configuration and degrades gracefully: if Neo4j is
configured but unreachable at startup, the platform falls back to the in-memory
store and logs loudly rather than refusing to boot. A demo that survives a dead
container is worth more than one that is theoretically pure.
"""

from __future__ import annotations

import threading

from app.adapters.graph.base import GraphStore
from app.adapters.graph.memory_store import InMemoryGraphStore
from app.core.config import settings
from app.core.exceptions import GraphStoreError
from app.core.logging import get_logger

logger = get_logger(__name__)

_store: GraphStore | None = None
_lock = threading.Lock()


def create_graph_store(backend: str | None = None) -> GraphStore:
    """Instantiate (but do not cache) a graph store for the given backend."""
    selected = (backend or settings.graph_backend).lower()

    if selected == "neo4j":
        from app.adapters.graph.neo4j_store import Neo4jGraphStore

        store: GraphStore = Neo4jGraphStore()
        try:
            store.connect()
            return store
        except GraphStoreError as exc:
            logger.error(
                "neo4j_unavailable_falling_back_to_memory",
                extra={"uri": settings.neo4j_uri, "error": str(exc)},
            )
            selected = "memory"

    store = InMemoryGraphStore()
    store.connect()
    return store


def get_graph_store() -> GraphStore:
    """Return the process-wide graph store, creating it on first use."""
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = create_graph_store()
    return _store


def reset_graph_store() -> None:
    """Close and forget the cached store. Used by tests and re-seeding."""
    global _store
    with _lock:
        if _store is not None:
            _store.close()
        _store = None
