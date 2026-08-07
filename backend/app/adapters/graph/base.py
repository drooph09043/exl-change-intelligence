"""Port definition for the lineage graph store.

The platform's traversal logic is written entirely against this interface, so
the same code runs against an embedded in-process graph (local demo, unit tests,
CI) or a Neo4j cluster (production) with no changes above this layer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.models import LineageEdge, LineageGraph, LineageNode


class GraphStore(ABC):
    """Read/write access to the enterprise lineage graph."""

    # -- lifecycle ---------------------------------------------------------- #

    @abstractmethod
    def connect(self) -> None:
        """Establish any underlying connection. Idempotent."""

    @abstractmethod
    def close(self) -> None:
        """Release resources. Idempotent."""

    @abstractmethod
    def health(self) -> dict[str, object]:
        """Return a health payload: `{backend, healthy, nodes, edges, detail}`."""

    # -- writes -------------------------------------------------------------- #

    @abstractmethod
    def clear(self) -> None:
        """Remove every node and edge. Used when re-seeding."""

    @abstractmethod
    def upsert_nodes(self, nodes: list[LineageNode]) -> int:
        """Insert or update nodes by id. Returns the number written."""

    @abstractmethod
    def upsert_edges(self, edges: list[LineageEdge]) -> int:
        """Insert or update edges. Returns the number written."""

    # -- reads ---------------------------------------------------------------- #

    @abstractmethod
    def get_node(self, node_id: str) -> LineageNode | None:
        """Fetch a single node, or None when it does not exist."""

    @abstractmethod
    def list_nodes(
        self,
        *,
        asset_types: list[str] | None = None,
        domain: str | None = None,
        criticality: str | None = None,
        owner: str | None = None,
        search: str | None = None,
    ) -> list[LineageNode]:
        """Fetch nodes matching every supplied filter."""

    @abstractmethod
    def get_graph(
        self, *, asset_types: list[str] | None = None, domain: str | None = None
    ) -> LineageGraph:
        """Fetch the whole graph, optionally filtered to a subset of nodes."""

    @abstractmethod
    def downstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        """Return the subgraph reachable by following outgoing edges."""

    @abstractmethod
    def upstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        """Return the subgraph reachable by following incoming edges."""

    @abstractmethod
    def neighbors(self, node_id: str) -> tuple[list[LineageNode], list[LineageNode]]:
        """Return `(direct_upstream, direct_downstream)` for a node."""

    @abstractmethod
    def shortest_path(self, source_id: str, target_id: str) -> list[str]:
        """Return node ids along the shortest directed path, or `[]` if none."""

    @abstractmethod
    def impact_paths(
        self, node_ids: list[str], *, max_depth: int = 10
    ) -> dict[str, tuple[int, list[str], list[str]]]:
        """Multi-source downstream traversal.

        Returns a mapping of `reached_node_id -> (min_depth, shortest_path,
        triggering_source_ids)`. Sources themselves are excluded from the result.
        This single call is what the impact analysis is built on, so backends are
        expected to implement it efficiently rather than by repeated traversal.
        """
