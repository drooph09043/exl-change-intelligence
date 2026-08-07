"""Construction of the enterprise lineage graph from the metadata catalog.

The catalog describes dependencies the way humans write them -- bare
``table.column`` strings on each asset. This module performs the single
translation into graph node ids (CONTRACTS.md §1.7) and materialises the
directed graph that every downstream capability relies on: impact analysis,
blast-radius scoring, the React Flow visualisation and the chat agent's
retrieval.

Edge direction is always *upstream feeds downstream*, so following outgoing
edges from a changed column answers "what breaks?" in one traversal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.adapters.graph.base import GraphStore
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import AssetType, Criticality
from app.domain.models import LineageEdge, LineageGraph, LineageNode, SchemaVersion

logger = get_logger(__name__)


# -- relationship vocabulary ------------------------------------------------- #

REL_CONTAINS = "CONTAINS"      # table -> its columns
REL_FEEDS = "FEEDS"            # column/table -> a consuming asset
REL_PRODUCES = "PRODUCES"      # pipeline -> a table it writes
REL_SERVES = "SERVES"          # kpi -> the dashboard that renders it
REL_AGGREGATES = "AGGREGATES"  # dashboard -> a roll-up dashboard
REL_GOVERNS = "GOVERNS"        # column -> the data contract covering it


def table_node_id(table: str) -> str:
    """Return the graph node id for a table."""
    return f"table:{table.lower()}"


def column_node_id(table: str, column: str) -> str:
    """Return the graph node id for a column."""
    return f"column:{table.lower()}.{column.lower()}"


def node_id_for_target(target: str) -> str:
    """Return the node id for a bare ``table`` or ``table.column`` reference."""
    cleaned = target.strip().lower()
    if "." in cleaned:
        table, _, column = cleaned.partition(".")
        return column_node_id(table, column)
    return table_node_id(cleaned)


@dataclass
class _BuildStats:
    """Counters describing one build, surfaced in logs and health payloads."""

    unresolved: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)


class GraphBuilder:
    """Turns a `Catalog` into a `LineageGraph`."""

    def __init__(self, catalog: Catalog, *, schema_version: str | None = None) -> None:
        """Initialise the builder.

        Args:
            catalog: The loaded metadata catalog.
            schema_version: Which schema version the graph represents. Defaults
                to the baseline (production) version, because impact analysis
                asks what breaks when we move *off* what is live today.
        """
        self._catalog = catalog
        self._version: SchemaVersion = (
            catalog.version(schema_version) if schema_version else catalog.baseline_version()
        )
        self._nodes: dict[str, LineageNode] = {}
        self._edges: dict[tuple[str, str, str], LineageEdge] = {}
        self._stats = _BuildStats()

    @property
    def schema_version(self) -> str:
        """The schema version this builder is materialising."""
        return self._version.version

    # -- public API ----------------------------------------------------------- #

    def build(self) -> LineageGraph:
        """Materialise the full lineage graph.

        Returns:
            A `LineageGraph` whose `root_ids` are the source tables.
        """
        self._add_schema_nodes()
        self._add_pipelines()
        self._add_dashboards()
        self._add_ml_models()
        self._add_apis()
        self._add_contracts()

        self._report_orphans()

        root_ids = sorted(
            node.id for node in self._nodes.values() if node.asset_type is AssetType.TABLE
        )
        graph = LineageGraph(
            nodes=list(self._nodes.values()),
            edges=list(self._edges.values()),
            root_ids=root_ids,
        )
        logger.info(
            "Built lineage graph for schema %s: %d nodes, %d edges (%d unresolved refs)",
            self._version.version,
            len(graph.nodes),
            len(graph.edges),
            len(self._stats.unresolved),
        )
        return graph

    # -- node/edge primitives -------------------------------------------------- #

    def _add_node(self, node: LineageNode) -> None:
        self._nodes[node.id] = node

    def _add_edge(
        self,
        source: str,
        target: str,
        relationship: str,
        *,
        columns: list[str] | None = None,
        transformation: str | None = None,
    ) -> None:
        """Add an edge, skipping silently when either endpoint is unknown."""
        if source not in self._nodes or target not in self._nodes:
            return
        key = (source, target, relationship)
        existing = self._edges.get(key)
        if existing is None:
            self._edges[key] = LineageEdge(
                source=source,
                target=target,
                relationship=relationship,
                columns=list(columns or []),
                transformation=transformation,
            )
            return
        # Merge column-level provenance when the same pair is declared twice.
        for column in columns or []:
            if column not in existing.columns:
                existing.columns.append(column)

    def _link_dependency(
        self, declared: str, consumer_id: str, *, asset_label: str
    ) -> None:
        """Create the upstream edge for one `depends_on` entry.

        Unresolvable references are recorded and skipped rather than raising --
        a typo in one metadata file must not take down the whole graph.
        """
        node_id = node_id_for_target(declared)
        if node_id not in self._nodes:
            reference = f"{asset_label} -> {declared}"
            self._stats.unresolved.append(reference)
            logger.warning(
                "Unresolved dependency %s: no such table/column in schema %s",
                reference,
                self._version.version,
            )
            return
        column = declared.split(".", 1)[1] if "." in declared else None
        self._add_edge(
            node_id,
            consumer_id,
            REL_FEEDS,
            columns=[column] if column else [],
        )

    # -- graph sections --------------------------------------------------------- #

    def _add_schema_nodes(self) -> None:
        """Add a node for every table and every column, linked by CONTAINS."""
        for table in self._version.tables:
            tid = table_node_id(table.name)
            self._add_node(
                LineageNode(
                    id=tid,
                    name=table.name,
                    asset_type=AssetType.TABLE,
                    criticality=table.criticality,
                    owner=table.owner,
                    domain=table.domain,
                    description=table.description,
                    columns=table.column_names,
                    metadata={
                        "column_count": len(table.columns),
                        "primary_keys": [c.name for c in table.columns if c.primary_key],
                        "pii_columns": [c.name for c in table.columns if c.pii],
                        "schema_version": self._version.version,
                    },
                )
            )
            for column in table.columns:
                cid = column_node_id(table.name, column.name)
                self._add_node(
                    LineageNode(
                        id=cid,
                        name=f"{table.name}.{column.name}",
                        asset_type=AssetType.COLUMN,
                        criticality=table.criticality,
                        owner=table.owner,
                        domain=table.domain,
                        description=column.description,
                        metadata={
                            "table": table.name,
                            "column": column.name,
                            "data_type": column.data_type,
                            "nullable": column.nullable,
                            "primary_key": column.primary_key,
                            "foreign_key": column.foreign_key,
                            "pii": column.pii,
                            "tags": column.tags,
                        },
                    )
                )
                self._add_edge(tid, cid, REL_CONTAINS, columns=[column.name])

        # Foreign keys join tables together at column level.
        for table in self._version.tables:
            for column in table.columns:
                if not column.foreign_key:
                    continue
                target = node_id_for_target(column.foreign_key)
                source = column_node_id(table.name, column.name)
                if target in self._nodes:
                    self._add_edge(
                        target,
                        source,
                        REL_FEEDS,
                        columns=[column.name],
                        transformation="foreign key",
                    )

    def _add_pipelines(self) -> None:
        """Add pipeline nodes, their inputs, and the tables they produce."""
        for pipeline in self._catalog.pipelines:
            self._add_node(
                LineageNode(
                    id=pipeline.id,
                    name=pipeline.name,
                    asset_type=AssetType.PIPELINE,
                    criticality=pipeline.criticality,
                    owner=pipeline.owner,
                    domain="data-engineering",
                    description=pipeline.description,
                    metadata={
                        "orchestrator": pipeline.orchestrator,
                        "schedule": pipeline.schedule,
                        "sla_minutes": pipeline.sla_minutes,
                        "sql": pipeline.sql,
                        "produces": pipeline.produces,
                    },
                )
            )
            for declared in pipeline.depends_on:
                self._link_dependency(declared, pipeline.id, asset_label=pipeline.id)
            for produced in pipeline.produces:
                self._add_edge(
                    pipeline.id,
                    table_node_id(produced),
                    REL_PRODUCES,
                    transformation=pipeline.orchestrator,
                )

    def _add_dashboards(self) -> None:
        """Add dashboards, their KPIs, and dashboard-to-dashboard roll-ups."""
        for dashboard in self._catalog.dashboards:
            self._add_node(
                LineageNode(
                    id=dashboard.id,
                    name=dashboard.name,
                    asset_type=AssetType.DASHBOARD,
                    criticality=dashboard.criticality,
                    owner=dashboard.owner,
                    domain=dashboard.domain,
                    description=dashboard.description,
                    metadata={
                        "tool": dashboard.tool,
                        "refresh_schedule": dashboard.refresh_schedule,
                        "monthly_views": dashboard.monthly_views,
                        "kpi_count": len(dashboard.kpis),
                    },
                )
            )
            for declared in dashboard.depends_on:
                self._link_dependency(declared, dashboard.id, asset_label=dashboard.id)

            for kpi in dashboard.kpis:
                self._add_node(
                    LineageNode(
                        id=kpi.id,
                        name=kpi.name,
                        asset_type=AssetType.KPI,
                        criticality=dashboard.criticality,
                        owner=dashboard.owner,
                        domain=dashboard.domain,
                        description=kpi.description,
                        metadata={
                            "formula": kpi.formula,
                            "dashboard_id": dashboard.id,
                            "dashboard_name": dashboard.name,
                        },
                    )
                )
                for declared in kpi.depends_on:
                    self._link_dependency(declared, kpi.id, asset_label=kpi.id)
                self._add_edge(kpi.id, dashboard.id, REL_SERVES)

        # Executive roll-ups depend on other dashboards.
        for dashboard in self._catalog.dashboards:
            for upstream_id in dashboard.upstream_dashboards:
                self._add_edge(upstream_id, dashboard.id, REL_AGGREGATES)

    def _add_ml_models(self) -> None:
        """Add ML model nodes and link every feature back to its source column."""
        for model in self._catalog.ml_models:
            self._add_node(
                LineageNode(
                    id=model.id,
                    name=model.name,
                    asset_type=AssetType.ML_MODEL,
                    criticality=model.criticality,
                    owner=model.owner,
                    domain="machine-learning",
                    description=model.description,
                    metadata={
                        "framework": model.framework,
                        "version": model.version,
                        "status": model.status,
                        "training_frequency": model.training_frequency,
                        "business_metric": model.business_metric,
                        "feature_count": len(model.features),
                        "features": [
                            {"name": f.name, "source": f.source, "importance": f.importance}
                            for f in model.features
                        ],
                    },
                )
            )
            for declared in model.depends_on:
                self._link_dependency(declared, model.id, asset_label=model.id)
            # Feature sources are dependencies too, and carry importance.
            for feature in model.features:
                node_id = node_id_for_target(feature.source)
                if node_id in self._nodes:
                    self._add_edge(
                        node_id,
                        model.id,
                        REL_FEEDS,
                        transformation=f"feature '{feature.name}' (importance {feature.importance:.2f})",
                    )
                else:
                    self._stats.unresolved.append(f"{model.id} -> {feature.source}")

    def _add_apis(self) -> None:
        """Add API nodes and link every column they serve."""
        for api in self._catalog.apis:
            self._add_node(
                LineageNode(
                    id=api.id,
                    name=api.name,
                    asset_type=AssetType.API,
                    criticality=api.criticality,
                    owner=api.owner,
                    domain="api-platform",
                    description=api.description,
                    metadata={
                        "base_path": api.base_path,
                        "consumers": api.consumers,
                        "monthly_calls": api.monthly_calls,
                        "endpoint_count": len(api.endpoints),
                        "endpoints": [
                            {"method": e.method, "path": e.path, "description": e.description}
                            for e in api.endpoints
                        ],
                    },
                )
            )
            for declared in api.all_dependencies:
                self._link_dependency(declared, api.id, asset_label=api.id)

    def _add_contracts(self) -> None:
        """Add data contract nodes, governed by the columns they guarantee."""
        for contract in self._catalog.contracts:
            self._add_node(
                LineageNode(
                    id=contract.id,
                    name=contract.name,
                    asset_type=AssetType.DATA_CONTRACT,
                    criticality=contract.criticality,
                    owner=contract.owner,
                    domain="data-governance",
                    description=f"Guarantees: {'; '.join(contract.guarantees)}"
                    if contract.guarantees
                    else None,
                    metadata={
                        "consumers": contract.consumers,
                        "guarantees": contract.guarantees,
                        "sla": contract.sla,
                    },
                )
            )
            for declared in contract.depends_on:
                node_id = node_id_for_target(declared)
                if node_id not in self._nodes:
                    self._stats.unresolved.append(f"{contract.id} -> {declared}")
                    continue
                self._add_edge(node_id, contract.id, REL_GOVERNS)

    # -- validation ---------------------------------------------------------- #

    def _report_orphans(self) -> None:
        """Log any non-table node with no upstream edge.

        An orphan means a metadata dependency failed to resolve, which would
        silently under-report impact -- exactly the failure mode this platform
        exists to prevent, so it is surfaced loudly.
        """
        with_incoming = {edge.target for edge in self._edges.values()}
        for node in self._nodes.values():
            if node.asset_type is AssetType.TABLE:
                continue
            if node.id not in with_incoming:
                self._stats.orphans.append(node.id)
        if self._stats.orphans:
            logger.warning(
                "%d lineage node(s) have no upstream dependency: %s",
                len(self._stats.orphans),
                ", ".join(sorted(self._stats.orphans)[:10]),
            )

    @property
    def unresolved_references(self) -> list[str]:
        """Dependency strings that did not match any table or column."""
        return list(self._stats.unresolved)

    @property
    def orphan_nodes(self) -> list[str]:
        """Non-table nodes that ended up with no upstream edge."""
        return list(self._stats.orphans)


def populate_graph_store(
    store: GraphStore, catalog: Catalog, *, schema_version: str | None = None
) -> dict[str, int]:
    """Rebuild the graph store from the catalog.

    Clears the store first so that re-seeding is idempotent.

    Args:
        store: The graph store to write into.
        catalog: The loaded metadata catalog.
        schema_version: Schema version to materialise; defaults to the baseline.

    Returns:
        `{"nodes": n, "edges": m, "unresolved": u, "orphans": o}`.
    """
    builder = GraphBuilder(catalog, schema_version=schema_version)
    graph = builder.build()

    store.connect()
    store.clear()
    node_count = store.upsert_nodes(graph.nodes)
    edge_count = store.upsert_edges(graph.edges)

    return {
        "nodes": node_count,
        "edges": edge_count,
        "unresolved": len(builder.unresolved_references),
        "orphans": len(builder.orphan_nodes),
    }
