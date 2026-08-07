"""Neo4j-backed lineage graph store.

Traversals are pushed down into Cypher so that blast-radius queries stay fast on
graphs far larger than a single process can hold. The adapter is behaviourally
equivalent to `InMemoryGraphStore` and is validated against the same test-suite.

Graph model
-----------
Every asset is an `(:Asset)` node carrying an `asset_type` label as a secondary
label (`:Table`, `:Dashboard`, ...) so type-scoped queries can use an index.
Dependencies are `[:FEEDS]` relationships pointing from producer to consumer, so
"what breaks if I change X" is a plain outgoing traversal from X.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from app.adapters.graph.base import GraphStore
from app.core.config import settings
from app.core.exceptions import GraphStoreError
from app.core.logging import get_logger
from app.domain.enums import AssetType, Criticality
from app.domain.models import LineageEdge, LineageGraph, LineageNode

logger = get_logger(__name__)

# Cypher is kept in module constants rather than inline so it can be reviewed and
# EXPLAIN-ed independently of the Python that calls it.
_CONSTRAINTS = (
    "CREATE CONSTRAINT asset_id_unique IF NOT EXISTS "
    "FOR (a:Asset) REQUIRE a.id IS UNIQUE",
    "CREATE INDEX asset_type_index IF NOT EXISTS FOR (a:Asset) ON (a.asset_type)",
    "CREATE INDEX asset_domain_index IF NOT EXISTS FOR (a:Asset) ON (a.domain)",
)

_UPSERT_NODES = """
UNWIND $nodes AS node
MERGE (a:Asset {id: node.id})
SET a += {
    name: node.name,
    asset_type: node.asset_type,
    criticality: node.criticality,
    owner: node.owner,
    domain: node.domain,
    description: node.description,
    columns: node.columns,
    metadata_json: node.metadata_json
}
"""

_UPSERT_EDGES = """
UNWIND $edges AS edge
MATCH (source:Asset {id: edge.source})
MATCH (target:Asset {id: edge.target})
MERGE (source)-[r:FEEDS {relationship: edge.relationship}]->(target)
SET r.columns = edge.columns, r.transformation = edge.transformation
"""

_IMPACT_PATHS = """
UNWIND $sources AS sourceId
MATCH (source:Asset {id: sourceId})
MATCH path = (source)-[:FEEDS*1..%(depth)d]->(reached:Asset)
WHERE NOT reached.id IN $sources
WITH reached.id AS reachedId, sourceId, path
ORDER BY length(path) ASC
WITH reachedId,
     collect({depth: length(path), nodes: [n IN nodes(path) | n.id], source: sourceId}) AS hits
RETURN reachedId,
       hits[0].depth AS depth,
       hits[0].nodes AS path,
       [h IN hits | h.source] AS triggers
"""


def _node_to_params(node: LineageNode) -> dict[str, Any]:
    """Flatten a domain node into Neo4j-storable primitives.

    Neo4j property values must be primitives or arrays of primitives, so the
    free-form `metadata` dict is serialised to JSON on the way in and parsed back
    on the way out.
    """
    return {
        "id": node.id,
        "name": node.name,
        "asset_type": node.asset_type.value,
        "criticality": node.criticality.value,
        "owner": node.owner,
        "domain": node.domain,
        "description": node.description,
        "columns": node.columns,
        "metadata_json": json.dumps(node.metadata) if node.metadata else None,
    }


def _record_to_node(data: dict[str, Any]) -> LineageNode:
    raw_metadata = data.get("metadata_json")
    return LineageNode(
        id=data["id"],
        name=data["name"],
        asset_type=AssetType(data["asset_type"]),
        criticality=Criticality(data.get("criticality") or Criticality.TIER_2.value),
        owner=data.get("owner"),
        domain=data.get("domain"),
        description=data.get("description"),
        columns=list(data.get("columns") or []),
        metadata=json.loads(raw_metadata) if raw_metadata else {},
    )


class Neo4jGraphStore(GraphStore):
    """`GraphStore` implementation talking to a Neo4j server over Bolt."""

    def __init__(
        self,
        uri: str | None = None,
        user: str | None = None,
        password: str | None = None,
        database: str | None = None,
    ) -> None:
        self._uri = uri or settings.neo4j_uri
        self._user = user or settings.neo4j_user
        self._password = password or settings.neo4j_password
        self._database = database or settings.neo4j_database
        self._driver: Any = None
        self._lock = threading.RLock()

    # -- lifecycle ---------------------------------------------------------- #

    def connect(self) -> None:
        with self._lock:
            if self._driver is not None:
                return
            try:
                from neo4j import GraphDatabase
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise GraphStoreError(
                    "The neo4j driver is not installed; install it or set "
                    "GRAPH_BACKEND=memory."
                ) from exc

            try:
                self._driver = GraphDatabase.driver(
                    self._uri, auth=(self._user, self._password)
                )
                self._driver.verify_connectivity()
                with self._session() as session:
                    for statement in _CONSTRAINTS:
                        session.run(statement)
            except Exception as exc:
                self._driver = None
                raise GraphStoreError(
                    f"Could not connect to Neo4j at {self._uri}: {exc}"
                ) from exc
            logger.info("graph_store_connected", extra={"backend": "neo4j", "uri": self._uri})

    def close(self) -> None:
        with self._lock:
            if self._driver is not None:
                self._driver.close()
                self._driver = None

    def health(self) -> dict[str, object]:
        try:
            with self._session() as session:
                counts = session.run(
                    "MATCH (a:Asset) WITH count(a) AS nodes "
                    "OPTIONAL MATCH ()-[r:FEEDS]->() "
                    "RETURN nodes, count(r) AS edges"
                ).single()
            return {
                "backend": "neo4j",
                "healthy": True,
                "nodes": counts["nodes"] if counts else 0,
                "edges": counts["edges"] if counts else 0,
                "detail": self._uri,
            }
        except Exception as exc:
            return {
                "backend": "neo4j",
                "healthy": False,
                "nodes": 0,
                "edges": 0,
                "detail": str(exc),
            }

    # -- writes -------------------------------------------------------------- #

    def clear(self) -> None:
        with self._session() as session:
            session.run("MATCH (a:Asset) DETACH DELETE a")

    def upsert_nodes(self, nodes: list[LineageNode]) -> int:
        if not nodes:
            return 0
        payload = [_node_to_params(n) for n in nodes]
        with self._session() as session:
            session.run(_UPSERT_NODES, nodes=payload)
            # Secondary labels cannot be parameterised, so they are applied in a
            # small number of type-scoped statements rather than one per node.
            for asset_type in {n.asset_type.value for n in nodes}:
                label = "".join(part.capitalize() for part in asset_type.split("_"))
                session.run(
                    f"MATCH (a:Asset) WHERE a.asset_type = $t SET a:{label}", t=asset_type
                )
        return len(nodes)

    def upsert_edges(self, edges: list[LineageEdge]) -> int:
        if not edges:
            return 0
        payload = [
            {
                "source": e.source,
                "target": e.target,
                "relationship": e.relationship,
                "columns": e.columns,
                "transformation": e.transformation,
            }
            for e in edges
        ]
        with self._session() as session:
            session.run(_UPSERT_EDGES, edges=payload)
        return len(edges)

    # -- reads ---------------------------------------------------------------- #

    def get_node(self, node_id: str) -> LineageNode | None:
        with self._session() as session:
            record = session.run(
                "MATCH (a:Asset {id: $id}) RETURN a", id=node_id
            ).single()
        return _record_to_node(dict(record["a"])) if record else None

    def list_nodes(
        self,
        *,
        asset_types: list[str] | None = None,
        domain: str | None = None,
        criticality: str | None = None,
        owner: str | None = None,
        search: str | None = None,
    ) -> list[LineageNode]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if asset_types:
            clauses.append("a.asset_type IN $asset_types")
            params["asset_types"] = [t.lower() for t in asset_types]
        if domain:
            clauses.append("toLower(a.domain) = toLower($domain)")
            params["domain"] = domain
        if criticality:
            clauses.append("a.criticality = $criticality")
            params["criticality"] = criticality.lower()
        if owner:
            clauses.append("toLower(a.owner) = toLower($owner)")
            params["owner"] = owner
        if search:
            clauses.append(
                "(toLower(a.name) CONTAINS toLower($search) "
                "OR toLower(a.id) CONTAINS toLower($search) "
                "OR toLower(coalesce(a.description, '')) CONTAINS toLower($search))"
            )
            params["search"] = search

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"MATCH (a:Asset) {where} RETURN a ORDER BY a.asset_type, a.name"
        with self._session() as session:
            return [_record_to_node(dict(r["a"])) for r in session.run(query, **params)]

    def get_graph(
        self, *, asset_types: list[str] | None = None, domain: str | None = None
    ) -> LineageGraph:
        nodes = self.list_nodes(asset_types=asset_types, domain=domain)
        keep = [n.id for n in nodes]
        with self._session() as session:
            records = session.run(
                "MATCH (s:Asset)-[r:FEEDS]->(t:Asset) "
                "WHERE s.id IN $keep AND t.id IN $keep "
                "RETURN s.id AS source, t.id AS target, r",
                keep=keep,
            )
            edges = [self._record_to_edge(r) for r in records]
        return LineageGraph(nodes=nodes, edges=edges)

    def downstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        return self._traverse(node_id, max_depth=max_depth, forward=True)

    def upstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph:
        return self._traverse(node_id, max_depth=max_depth, forward=False)

    def neighbors(self, node_id: str) -> tuple[list[LineageNode], list[LineageNode]]:
        with self._session() as session:
            up = [
                _record_to_node(dict(r["n"]))
                for r in session.run(
                    "MATCH (n:Asset)-[:FEEDS]->(:Asset {id: $id}) RETURN n ORDER BY n.name",
                    id=node_id,
                )
            ]
            down = [
                _record_to_node(dict(r["n"]))
                for r in session.run(
                    "MATCH (:Asset {id: $id})-[:FEEDS]->(n:Asset) RETURN n ORDER BY n.name",
                    id=node_id,
                )
            ]
        return up, down

    def shortest_path(self, source_id: str, target_id: str) -> list[str]:
        with self._session() as session:
            record = session.run(
                "MATCH (s:Asset {id: $source}), (t:Asset {id: $target}) "
                "MATCH p = shortestPath((s)-[:FEEDS*]->(t)) "
                "RETURN [n IN nodes(p) | n.id] AS ids",
                source=source_id,
                target=target_id,
            ).single()
        return list(record["ids"]) if record else []

    def impact_paths(
        self, node_ids: list[str], *, max_depth: int = 10
    ) -> dict[str, tuple[int, list[str], list[str]]]:
        if not node_ids:
            return {}
        # `max_depth` is interpolated because Cypher does not allow a parameter in
        # a variable-length pattern bound; it is coerced to int first so the value
        # can never carry anything but digits.
        query = _IMPACT_PATHS % {"depth": max(1, int(max_depth))}
        with self._session() as session:
            records = session.run(query, sources=list(node_ids))
            return {
                r["reachedId"]: (r["depth"], list(r["path"]), list(dict.fromkeys(r["triggers"])))
                for r in records
            }

    # -- internals ------------------------------------------------------------ #

    def _session(self) -> Any:
        if self._driver is None:
            self.connect()
        assert self._driver is not None  # narrowed by connect()
        return self._driver.session(database=self._database)

    @staticmethod
    def _record_to_edge(record: Any) -> LineageEdge:
        rel = record["r"]
        return LineageEdge(
            source=record["source"],
            target=record["target"],
            relationship=rel.get("relationship", "FEEDS"),
            columns=list(rel.get("columns") or []),
            transformation=rel.get("transformation"),
        )

    def _traverse(self, node_id: str, *, max_depth: int, forward: bool) -> LineageGraph:
        depth = max(1, int(max_depth))
        pattern = (
            f"(root)-[:FEEDS*0..{depth}]->(n)" if forward else f"(n)-[:FEEDS*0..{depth}]->(root)"
        )
        with self._session() as session:
            node_records = session.run(
                f"MATCH (root:Asset {{id: $id}}) MATCH {pattern} RETURN DISTINCT n", id=node_id
            )
            nodes = [_record_to_node(dict(r["n"])) for r in node_records]
            keep = [n.id for n in nodes]
            edge_records = session.run(
                "MATCH (s:Asset)-[r:FEEDS]->(t:Asset) "
                "WHERE s.id IN $keep AND t.id IN $keep "
                "RETURN s.id AS source, t.id AS target, r",
                keep=keep,
            )
            edges = [self._record_to_edge(r) for r in edge_records]
        return LineageGraph(nodes=nodes, edges=edges, root_ids=[node_id])
