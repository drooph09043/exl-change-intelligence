"""Lineage agent: traverses the graph to find everything the change reaches.

The blast radius comes from `ImpactEngine`, which walks the real lineage graph
built from the metadata catalog. This agent additionally materialises the
subgraph the traversal covered, so the report can render the actual paths rather
than a flat list, and asks the model to characterise the shape of the spread.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName, AssetType
from app.domain.models import ImpactedAsset, LineageEdge, LineageGraph, LineageNode
from app.engines.impact_engine import ImpactEngine
from app.services.lineage_service import LineageService

logger = get_logger(__name__)

#: Traversal ceiling for the blast-radius analysis.
MAX_IMPACT_DEPTH = 10


def serialise_node(node: LineageNode) -> dict[str, Any]:
    """Render a lineage node as the compact mapping the prompts expect."""
    return {
        "id": node.id,
        "name": node.name,
        "asset_type": node.asset_type.value,
        "criticality": node.criticality.value,
        "owner": node.owner,
        "domain": node.domain,
        "description": node.description,
        "columns": node.columns,
    }


def serialise_impacted(asset: ImpactedAsset) -> dict[str, Any]:
    """Render an impacted asset for a prompt context block."""
    return {
        "node": serialise_node(asset.node),
        "depth": asset.depth,
        "path": asset.path,
        "triggering_changes": asset.triggering_changes,
        "impact_score": asset.impact_score,
        "risk_level": asset.risk_level.value,
        "failure_mode": asset.failure_mode,
    }


class LineageStep(BaseAgent):
    """Deterministic stage: traverses lineage and collects impacted assets.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.LINEAGE

    def __init__(
        self,
        ctx: AgentContext,
        engine: ImpactEngine | None = None,
        service: LineageService | None = None,
    ) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            engine: Impact engine override, primarily for tests.
            service: Lineage service override, primarily for tests.
        """
        super().__init__(ctx)
        self._engine = engine or ImpactEngine(ctx.store, ctx.catalog)
        self._service = service or LineageService(ctx.store)

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.impacted` and `state.lineage`.

        Args:
            state: Pipeline state carrying a computed `diff`.

        Returns:
            The same state, with the blast radius attached.
        """
        with self._step(state) as step:
            if state.diff is None:
                raise ValueError("Lineage analysis requires a computed schema diff.")

            impacted = self._engine.analyse(state.diff, max_depth=MAX_IMPACT_DEPTH)
            state.impacted = impacted
            state.lineage = self._subgraph(impacted)

            narrative = self._narrate(impacted)
            self._record_narrative(state, narrative)

            consumers = [
                a for a in impacted if a.node.asset_type is not AssetType.COLUMN
            ]
            max_depth = max((a.depth for a in impacted), default=0)
            step.summary = (
                f"Traversed lineage from {len(state.lineage.root_ids)} changed asset(s): "
                f"{len(impacted)} impacted asset(s) ({len(consumers)} owned consumers) "
                f"across {max_depth} hop(s)."
            )
            logger.info(
                "lineage_agent_complete",
                extra={"impacted": len(impacted), "max_depth": max_depth},
            )
        return state

    # -- subgraph ---------------------------------------------------------------- #

    def _subgraph(self, impacted: list[ImpactedAsset]) -> LineageGraph:
        """Materialise the nodes and edges the traversal actually covered.

        The seeds are recovered from the impacted assets' paths, so the returned
        graph starts at the changed columns rather than at an arbitrary root and
        can be rendered directly as the report's lineage view.
        """
        roots = sorted({asset.path[0] for asset in impacted if asset.path})
        keep: set[str] = set(roots)
        for asset in impacted:
            keep.add(asset.node.id)
            keep.update(asset.path)

        nodes: list[LineageNode] = []
        for node_id in sorted(keep):
            node = self.store.get_node(node_id)
            if node is not None:
                nodes.append(node)

        edges: dict[tuple[str, str], LineageEdge] = {}
        for root in roots:
            reachable = self.store.downstream(root, max_depth=MAX_IMPACT_DEPTH)
            for edge in reachable.edges:
                if edge.source in keep and edge.target in keep:
                    edges[(edge.source, edge.target)] = edge

        return LineageGraph(
            nodes=nodes,
            edges=[edges[key] for key in sorted(edges)],
            root_ids=roots,
        )

    # -- narrative ---------------------------------------------------------------- #

    def _narrate(self, impacted: list[ImpactedAsset]) -> dict[str, Any]:
        """Characterise the blast radius, degrading to deterministic prose."""
        context: dict[str, Any] = {
            "impacted_asset_count": len(impacted),
            "impacted_assets": [serialise_impacted(a) for a in impacted],
        }
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(impacted),
        )

    @staticmethod
    def _fallback(impacted: list[ImpactedAsset]) -> dict[str, Any]:
        """Deterministic description used when no provider can be reached."""
        by_type: dict[str, int] = {}
        domains: set[str] = set()
        for asset in impacted:
            key = asset.node.asset_type.value.replace("_", " ")
            by_type[key] = by_type.get(key, 0) + 1
            if asset.node.domain:
                domains.add(asset.node.domain)

        max_depth = max((a.depth for a in impacted), default=0)
        breakdown = ", ".join(
            f"{count} {kind}{'s' if count != 1 else ''}"
            for kind, count in sorted(by_type.items(), key=lambda kv: -kv[1])
        )
        summary = (
            f"The change propagates to {len(impacted)} downstream asset(s) across "
            f"{max_depth} hop(s) of lineage"
            + (f", comprising {breakdown}." if breakdown else ".")
            + (f" It crosses {len(domains)} business domain(s)." if domains else "")
        )

        paths = [
            " -> ".join(p.replace("column:", "").replace("table:", "") for p in a.path)
            for a in impacted[:5]
            if len(a.path) > 1
        ]
        return {
            "summary": summary,
            "critical_paths": paths or ["No multi-hop propagation paths found."],
            "domains_affected": sorted(domains),
            "blind_spots": [
                "Ad-hoc consumers -- analyst notebooks, spreadsheet extracts and direct "
                "database reads -- are not catalogued and would not appear here.",
            ],
        }
