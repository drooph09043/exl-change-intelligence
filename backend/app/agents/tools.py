"""Capabilities the conversational agent may invoke.

This is what separates an agent from a workflow. The pipeline agents run in a
fixed order and call engines directly; the conversational agent is handed these
tools and decides for itself which to run, in what order, and when it has
enough to answer. That decision is the agency -- not the tools themselves.

Two rules make it safe to hand a language model a live catalog:

* **Four tools read; one proposes; none write.** `propose_column_change` runs
  the real mutation with `dry_run=True`, so it computes exactly what would
  happen and writes nothing. Applying is a separate, human-initiated call to
  the same endpoint the editor uses. There is no code path by which a model
  causes a write.
* **Every number comes from the engines.** Tools return the output of
  `ImpactEngine`, `RiskEngine` and `DeploymentGateEngine` verbatim. The model
  chooses what to ask and how to phrase the answer; it never computes a score,
  and it cannot alter one it is given.
"""

from __future__ import annotations

from typing import Any, Callable

from app.adapters.llm.base import ToolParameter, ToolSpec
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.adapters.graph.base import GraphStore

logger = get_logger(__name__)

#: Ceiling on rows returned by any single tool call. A model that asks a broad
#: question should get a usable sample, not the whole graph pasted into its
#: context -- that is the pollution this architecture exists to avoid.
MAX_RESULTS = 25


def _node_summary(node: Any) -> dict[str, Any]:
    """Compact node shape. Sent through the egress boundary before it leaves."""
    return {
        "id": node.id,
        "name": node.name,
        "asset_type": node.asset_type.value,
        "criticality": node.criticality.value,
        "domain": node.domain,
    }


class ChatTools:
    """The tool implementations, bound to one request's catalog and graph."""

    def __init__(self, catalog: Catalog, store: GraphStore) -> None:
        self._catalog = catalog
        self._store = store

    # -- read-only ------------------------------------------------------------ #

    def search_assets(self, query: str, asset_type: str | None = None) -> dict[str, Any]:
        """Find assets by name."""
        matches = self._store.list_nodes(
            search=query, asset_types=[asset_type] if asset_type else None
        )
        return {
            "query": query,
            "total": len(matches),
            "assets": [_node_summary(n) for n in matches[:MAX_RESULTS]],
        }

    def query_lineage(self, asset_id: str, direction: str = "downstream") -> dict[str, Any]:
        """Walk the graph from one asset."""
        node = self._store.get_node(asset_id)
        if node is None:
            return {"error": f"No asset with id '{asset_id}'.", "asset_id": asset_id}

        graph = (
            self._store.upstream(asset_id)
            if direction == "upstream"
            else self._store.downstream(asset_id)
        )
        return {
            "asset": _node_summary(node),
            "direction": direction,
            "total": len(graph.nodes),
            "related": [_node_summary(n) for n in graph.nodes[:MAX_RESULTS]],
        }

    def analyse_node_impact(self, asset_id: str) -> dict[str, Any]:
        """What breaks if this asset changes, scored as a total loss."""
        from app.engines.impact_engine import ImpactEngine

        node = self._store.get_node(asset_id)
        if node is None:
            return {"error": f"No asset with id '{asset_id}'.", "asset_id": asset_id}

        impacted = ImpactEngine(self._store, self._catalog).analyse_node(asset_id)
        return {
            "asset": _node_summary(node),
            "impacted_count": len(impacted),
            "impacted": [
                {
                    **_node_summary(a.node),
                    "depth": a.depth,
                    "failure_mode": a.failure_mode,
                }
                for a in impacted[:MAX_RESULTS]
            ],
        }

    def run_change_report(self, from_version: str, to_version: str) -> dict[str, Any]:
        """Score a whole version-to-version change through the real engines."""
        from app.engines.diff_engine import SchemaDiffEngine
        from app.engines.gate import DeploymentGateEngine
        from app.engines.impact_engine import ImpactEngine
        from app.engines.risk_engine import RiskEngine

        try:
            old = self._catalog.version(from_version)
            new = self._catalog.version(to_version)
        except Exception as exc:  # noqa: BLE001 - surfaced to the model as text
            return {"error": str(exc), "available": self._catalog.version_names()}

        diff = SchemaDiffEngine().diff(old, new)
        impacted = ImpactEngine(self._store, self._catalog).analyse(diff)
        risk = RiskEngine().assess(diff, impacted, self._catalog)
        gate = DeploymentGateEngine().evaluate(risk, diff, impacted)
        return {
            "from_version": from_version,
            "to_version": to_version,
            "breaking_changes": len(diff.breaking_changes),
            "impacted_count": len(impacted),
            "risk_score": risk.score,
            "risk_level": risk.level.value,
            "gate_decision": gate.decision.value,
            "required_approvers": len(gate.required_approvers),
            "top_impacted": [_node_summary(a.node) for a in impacted[:10]],
        }

    # -- proposal only -------------------------------------------------------- #

    def propose_column_change(
        self,
        version: str,
        table: str,
        column: str,
        action: str,
        new_name: str | None = None,
        data_type: str | None = None,
    ) -> dict[str, Any]:
        """Compute a column change without performing it.

        Runs the real `CatalogWriter` operation with `dry_run=True`, so the
        blast radius is computed by the same code that would apply it. Nothing
        is written. The return is a proposal the UI renders for a human to
        approve, and applying it is a separate request that human makes.
        """
        from app.domain.models import ColumnDefinition
        from app.services.catalog_writer import CatalogWriter, is_draft

        if not is_draft(version):
            return {
                "error": (
                    f"'{version}' is a published version and cannot be edited. "
                    f"Branch a draft from it first."
                ),
                "version": version,
            }

        writer = CatalogWriter()
        try:
            if action == "add":
                mutation = writer.add_column(
                    version,
                    table,
                    ColumnDefinition(name=column, data_type=data_type or "TEXT"),
                    dry_run=True,
                )
            elif action == "drop":
                mutation = writer.drop_column(version, table, column, dry_run=True)
            elif action == "rename":
                if not new_name:
                    return {"error": "A rename needs new_name."}
                mutation = writer.update_column(
                    version, table, column, {"name": new_name}, dry_run=True
                )
            else:
                return {"error": f"Unknown action '{action}'.", "allowed": ["add", "drop", "rename"]}
        except Exception as exc:  # noqa: BLE001 - surfaced to the model as text
            return {"error": str(exc)}

        impact = self._impact_of(mutation.schema_version, version)
        return {
            "proposal": True,
            "written": False,
            "summary": mutation.summary,
            "version": version,
            "table": table,
            "column": mutation.column,
            "action": action,
            **impact,
            "note": (
                "Nothing has been written. Present this to the user for approval; "
                "only they can apply it."
            ),
        }

    def _impact_of(self, proposed: Any, version: str) -> dict[str, Any]:
        """Score a proposed version against what it was branched from."""
        from app.engines.diff_engine import SchemaDiffEngine
        from app.engines.impact_engine import ImpactEngine
        from app.engines.risk_engine import RiskEngine

        try:
            parent = proposed.parent_version or self._catalog.baseline_version().version
            diff = SchemaDiffEngine().diff(self._catalog.version(parent), proposed)
            impacted = ImpactEngine(self._store, self._catalog).analyse(diff)
            risk = RiskEngine().assess(diff, impacted, self._catalog)
            return {
                "compared_against": parent,
                "impacted_count": len(impacted),
                "risk_score": risk.score,
                "risk_level": risk.level.value,
                "impacted": [_node_summary(a.node) for a in impacted[:10]],
            }
        except Exception as exc:  # noqa: BLE001 - the proposal still stands
            logger.warning("proposal_impact_failed", extra={"error": str(exc)})
            return {"impacted_count": 0, "risk_score": None}

    # -- dispatch ------------------------------------------------------------- #

    def dispatch(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Run a tool by name.

        A model can hallucinate a tool name or an argument, so both are checked
        here and reported back as data. Returning the error to the model lets
        it correct itself on the next turn, which is more useful than raising.
        """
        handler: Callable[..., dict[str, Any]] | None = {
            "search_assets": self.search_assets,
            "query_lineage": self.query_lineage,
            "analyse_node_impact": self.analyse_node_impact,
            "run_change_report": self.run_change_report,
            "propose_column_change": self.propose_column_change,
        }.get(name)

        if handler is None:
            return {"error": f"Unknown tool '{name}'.", "available": [s.name for s in TOOL_SPECS]}

        try:
            return handler(**arguments)
        except TypeError as exc:
            return {"error": f"Bad arguments for '{name}': {exc}"}
        except Exception as exc:  # noqa: BLE001 - never kill the conversation
            logger.warning("tool_failed", extra={"tool": name, "error": str(exc)})
            return {"error": f"'{name}' failed: {exc}"}


#: What the model is told it can do. Descriptions are the whole interface -- a
#: vague one produces a model that picks the wrong tool.
TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="search_assets",
        description=(
            "Find data assets by name: tables, columns, dashboards, KPIs, ML "
            "models, APIs, pipelines, contracts. Use this first when the user "
            "names something and you need its id."
        ),
        parameters=[
            ToolParameter(name="query", type="string", description="Name or partial name."),
            ToolParameter(
                name="asset_type",
                type="string",
                description="Optional filter.",
                required=False,
                enum=[
                    "table", "column", "dashboard", "kpi",
                    "ml_model", "api", "pipeline", "data_contract", "report",
                ],
            ),
        ],
    ),
    ToolSpec(
        name="query_lineage",
        description=(
            "Walk the dependency graph from one asset. 'downstream' answers "
            "what depends on it; 'upstream' answers what it depends on."
        ),
        parameters=[
            ToolParameter(name="asset_id", type="string", description="Asset id from search_assets."),
            ToolParameter(
                name="direction",
                type="string",
                description="Which way to walk.",
                required=False,
                enum=["downstream", "upstream"],
            ),
        ],
    ),
    ToolSpec(
        name="analyse_node_impact",
        description=(
            "The full blast radius if one asset breaks or is removed, with a "
            "failure sentence per affected asset. Use for 'what breaks if I "
            "drop X'."
        ),
        parameters=[
            ToolParameter(name="asset_id", type="string", description="Asset id from search_assets."),
        ],
    ),
    ToolSpec(
        name="run_change_report",
        description=(
            "Score a whole schema version against another: breaking changes, "
            "impacted assets, 0-100 risk score, and the deploy decision. Use "
            "for 'is v2 safe to ship'."
        ),
        parameters=[
            ToolParameter(name="from_version", type="string", description="Baseline, e.g. v1."),
            ToolParameter(name="to_version", type="string", description="Proposed, e.g. v2."),
        ],
    ),
    ToolSpec(
        name="propose_column_change",
        description=(
            "Work out what a column change would do, WITHOUT making it. Returns "
            "the blast radius and risk score for the user to approve or reject. "
            "This never writes anything -- only the user can apply a change. Use "
            "when they ask to add, drop or rename a column."
        ),
        parameters=[
            ToolParameter(
                name="version", type="string",
                description="Draft version to edit; must end in -draft.",
            ),
            ToolParameter(name="table", type="string", description="Table name."),
            ToolParameter(name="column", type="string", description="Column to change, or add."),
            ToolParameter(
                name="action", type="string",
                description="What to do.", enum=["add", "drop", "rename"],
            ),
            ToolParameter(
                name="new_name", type="string",
                description="New column name, for a rename.", required=False,
            ),
            ToolParameter(
                name="data_type", type="string",
                description="Type for an added column, e.g. TEXT.", required=False,
            ),
        ],
    ),
]
