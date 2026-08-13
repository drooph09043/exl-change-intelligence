"""Read-side query service over the lineage graph.

Thin, well-typed orchestration on top of the `GraphStore` port: the API layer
and the chat agent talk to this class rather than to a store implementation, so
swapping the in-memory backend for Neo4j changes nothing above this line.
"""

from __future__ import annotations

from typing import Any

from app.adapters.cache.base import CacheStore
from app.adapters.cache.null_store import NullCacheStore
from app.adapters.graph.base import GraphStore
from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.domain.models import LineageGraph, LineageNode

logger = get_logger(__name__)

#: Traversal ceiling. The enterprise graph is shallow (column -> kpi ->
#: dashboard -> roll-up dashboard is the longest realistic chain), so this only
#: guards against pathological cycles introduced by bad metadata.
MAX_TRAVERSAL_DEPTH = 12


class LineageService:
    """Answers lineage questions about the enterprise graph."""

    def __init__(self, store: GraphStore, cache: CacheStore | None = None) -> None:
        """Initialise the service.

        Args:
            store: The graph store to query.
            cache: Read-through cache for the whole-graph read, which is the
                one traversal expensive enough to be worth caching. Defaults
                to a no-op store, so callers that don't care about caching
                (tests, the chat agent) need not supply one.
        """
        self._store = store
        self._cache = cache or NullCacheStore()

    # -- whole-graph reads ---------------------------------------------------- #

    def graph(
        self, *, asset_types: list[str] | None = None, domain: str | None = None
    ) -> LineageGraph:
        """Return the whole graph, optionally filtered.

        Args:
            asset_types: Restrict to these `AssetType` values.
            domain: Restrict to a single business domain.
        """
        key = self._graph_cache_key(asset_types, domain)
        cached = self._cache.get(key)
        if cached is not None:
            return LineageGraph.model_validate_json(cached)

        graph = self._store.get_graph(asset_types=asset_types, domain=domain)
        self._cache.set(key, graph.model_dump_json(), ttl_seconds=get_settings().cache_ttl_seconds)
        return graph

    @staticmethod
    def _graph_cache_key(asset_types: list[str] | None, domain: str | None) -> str:
        types_key = ",".join(sorted(asset_types)) if asset_types else "*"
        return f"lineage:graph:{types_key}:{domain or '*'}"

    def node(self, node_id: str) -> LineageNode:
        """Return one node.

        Raises:
            NotFoundError: When the node does not exist.
        """
        node = self._store.get_node(node_id)
        if node is None:
            raise NotFoundError(
                f"Lineage node '{node_id}' does not exist.",
                detail={"node_id": node_id},
            )
        return node

    def node_detail(self, node_id: str) -> dict[str, Any]:
        """Return a node together with its immediate neighbours.

        Returns:
            `{"node": LineageNode, "upstream": [...], "downstream": [...]}`.

        Raises:
            NotFoundError: When the node does not exist.
        """
        node = self.node(node_id)
        upstream, downstream = self._store.neighbors(node_id)
        return {"node": node, "upstream": upstream, "downstream": downstream}

    # -- traversals ------------------------------------------------------------ #

    def downstream(self, node_id: str, *, depth: int = 5) -> LineageGraph:
        """Return everything reachable *from* a node (what it breaks).

        Raises:
            NotFoundError: When the node does not exist.
        """
        self.node(node_id)  # existence check produces a clean 404
        return self._store.downstream(node_id, max_depth=self._clamp(depth))

    def upstream(self, node_id: str, *, depth: int = 5) -> LineageGraph:
        """Return everything a node depends on (what feeds it).

        Raises:
            NotFoundError: When the node does not exist.
        """
        self.node(node_id)
        return self._store.upstream(node_id, max_depth=self._clamp(depth))

    def path_between(self, source_id: str, target_id: str) -> list[str]:
        """Return node ids along the shortest directed path, or `[]` if none."""
        return self._store.shortest_path(source_id, target_id)

    # -- discovery -------------------------------------------------------------- #

    def search(self, query: str, *, limit: int = 20) -> list[LineageNode]:
        """Free-text search across node names and descriptions.

        Args:
            query: Search term; matching is case-insensitive substring.
            limit: Maximum results to return.
        """
        if not query or not query.strip():
            return []
        matches = self._store.list_nodes(search=query.strip())
        return matches[:limit]

    def list_nodes(
        self,
        *,
        asset_types: list[str] | None = None,
        domain: str | None = None,
        criticality: str | None = None,
        owner: str | None = None,
        search: str | None = None,
    ) -> list[LineageNode]:
        """Return nodes matching every supplied filter."""
        return self._store.list_nodes(
            asset_types=asset_types,
            domain=domain,
            criticality=criticality,
            owner=owner,
            search=search,
        )

    # -- helpers ---------------------------------------------------------------- #

    @staticmethod
    def _clamp(depth: int) -> int:
        """Constrain a caller-supplied depth to a safe range."""
        return max(1, min(int(depth), MAX_TRAVERSAL_DEPTH))
