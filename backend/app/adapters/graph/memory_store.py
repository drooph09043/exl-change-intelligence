"""In-process lineage graph backed by NetworkX.

This is the default backend. It exists for three reasons:

1. The demo and CI must run without a Neo4j cluster.
2. Unit tests need a graph store with no I/O.
3. It is a reference implementation -- the Neo4j adapter is validated against
   the same behavioural test-suite as this one.

At enterprise catalog sizes (thousands of assets) an in-memory DiGraph is
comfortably fast; Neo4j earns its place above that, or when the graph must be
shared across processes.
"""

from __future__ import annotations

import threading
from collections import deque

import networkx as nx

from app.adapters.graph.base import GraphStore
from app.core.logging import get_logger
from app.domain.models import LineageEdge, LineageGraph, LineageNode

logger = get_logger(__name__)


class InMemoryGraphStore(GraphStore):
    """Thread-safe NetworkX-backed implementation of `GraphStore`."""

    def __init__(self) -> None:
        self._graph: nx.DiGraph = nx.DiGraph()
        self._nodes: dict[str, LineageNode] = {}
        self._lock = threading.RLock()

    # -- lifecycle ---------------------------------------------------------- #

    def connect(self) -> None:
        logger.info("graph_store_connected", extra={"backend": "memory"})

    def close(self) -> None:
        logger.info("graph_store_closed", extra={"backend": "memory"})

    def health(self) -> dict[str, object]:
        with self._lock:
            return {
                "backend": "memory",
                "healthy": True,
                "nodes": self._graph.number_of_nodes(),
                "edges": self._graph.number_of_edges(),
                "detail": "In-process NetworkX graph",
            }

    # -- writes -------------------------------------------------------------- #

    def clear(self) -> None:
        with self._lock:
            self._graph.clear()
            self._nodes.clear()

    def upsert_nodes(self, nodes: list[LineageNode]) -> int:
        with self._lock:
            for node in nodes:
                self._nodes[node.id] = node
                self._graph.add_node(node.id)
            return len(nodes)

    def upsert_edges(self, edges: list[LineageEdge]) -> int:
        written = 0
        with self._lock:
            for edge in edges:
                # Silently skipping dangling edges would hide catalog bugs, so we
                # warn loudly but keep loading the rest of the graph.
                if edge.source not in self._nodes or edge.target not in self._nodes:
                    logger.warning(
                        "lineage_edge_skipped_dangling",
                        extra={"source": edge.source, "target": edge.target},
                    )
                    continue
                self._graph.add_edge(edge.source, edge.target, edge=edge)
                written += 1
        return written

    # -- reads ---------------------------------------------------------------- #

    def get_node(self, node_id: str) -> LineageNode | None:
        with self._lock:
            return self._nodes.get(node_id)

    def list_nodes(
        self,
        *,
        asset_types: list[str] | None = None,
        domain: str | None = None,
        criticality: str | None = None,
        owner: str | None = None,
        search: str | None = None,
    ) -> list[LineageNode]:
        wanted_types = {t.lower() for t in asset_types} if asset_types else None
        needle = search.lower().strip() if search else None

        with self._lock:
            results = []
            for node in self._nodes.values():
                if wanted_types and node.asset_type.value not in wanted_types:
                    continue
                if domain and (node.domain or "").lower() != domain.lower():
                    continue
                if criticality and node.criticality.value != criticality.lower():
                    continue
                if owner and (node.owner or "").lower() != owner.lower():
                    continue
                if needle and needle not in f"{node.name} {node.id} {node.description or ''}".lower():
                    continue
                results.append(node)
        return sorted(results, key=lambda n: (n.asset_type.value, n.name))

    def get_graph(
        self, *, asset_types: list[str] | None = None, domain: str | None = None
    ) -> LineageGraph:
        nodes = self.list_nodes(asset_types=asset_types, domain=domain)
        keep = {n.id for n in nodes}
        with self._lock:
            edges = [
                data["edge"]
                for source, target, data in self._graph.edges(data=True)
                if source in keep and target in keep
            ]
        return LineageGraph(nodes=nodes, edges=edges)

    def downstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        return self._traverse(node_id, max_depth=max_depth, forward=True)

    def upstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        return self._traverse(node_id, max_depth=max_depth, forward=False)

    def neighbors(self, node_id: str) -> tuple[list[LineageNode], list[LineageNode]]:
        with self._lock:
            if node_id not in self._graph:
                return [], []
            up = [self._nodes[n] for n in self._graph.predecessors(node_id) if n in self._nodes]
            down = [self._nodes[n] for n in self._graph.successors(node_id) if n in self._nodes]
        return sorted(up, key=lambda n: n.name), sorted(down, key=lambda n: n.name)

    def shortest_path(self, source_id: str, target_id: str) -> list[str]:
        with self._lock:
            if source_id not in self._graph or target_id not in self._graph:
                return []
            try:
                return list(nx.shortest_path(self._graph, source_id, target_id))
            except nx.NetworkXNoPath:
                return []

    def impact_paths(
        self, node_ids: list[str], *, max_depth: int = 10
    ) -> dict[str, tuple[int, list[str], list[str]]]:
        """Breadth-first multi-source traversal recording depth, path and origin.

        BFS guarantees the first time a node is reached is via a shortest path,
        so `min_depth` and `path` are correct on first visit. A node reachable
        from several changed columns accumulates every triggering source, which
        is what drives the "this asset is hit by 3 of your changes" signal.
        """
        with self._lock:
            present = [n for n in node_ids if n in self._graph]
            if not present:
                return {}

            # depth, path and the set of sources that reach each node
            reached: dict[str, tuple[int, list[str], list[str]]] = {}
            sources = set(present)

            for source in present:
                queue: deque[tuple[str, int, list[str]]] = deque([(source, 0, [source])])
                seen: set[str] = {source}
                while queue:
                    current, depth, path = queue.popleft()
                    if depth >= max_depth:
                        continue
                    for successor in self._graph.successors(current):
                        if successor in seen:
                            continue
                        seen.add(successor)
                        next_path = [*path, successor]
                        next_depth = depth + 1
                        if successor in reached:
                            existing_depth, existing_path, triggers = reached[successor]
                            if source not in triggers:
                                triggers.append(source)
                            if next_depth < existing_depth:
                                reached[successor] = (next_depth, next_path, triggers)
                        elif successor not in sources:
                            reached[successor] = (next_depth, next_path, [source])
                        queue.append((successor, next_depth, next_path))

        return reached

    # -- internals ------------------------------------------------------------ #

    def _traverse(self, node_id: str, *, max_depth: int, forward: bool) -> LineageGraph:
        with self._lock:
            if node_id not in self._graph:
                return LineageGraph(root_ids=[node_id])

            step = self._graph.successors if forward else self._graph.predecessors
            visited: set[str] = {node_id}
            queue: deque[tuple[str, int]] = deque([(node_id, 0)])
            while queue:
                current, depth = queue.popleft()
                if depth >= max_depth:
                    continue
                for neighbour in step(current):
                    if neighbour not in visited:
                        visited.add(neighbour)
                        queue.append((neighbour, depth + 1))

            nodes = [self._nodes[n] for n in visited if n in self._nodes]
            edges = [
                data["edge"]
                for source, target, data in self._graph.edges(data=True)
                if source in visited and target in visited
            ]
        return LineageGraph(nodes=nodes, edges=edges, root_ids=[node_id])
