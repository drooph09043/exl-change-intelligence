"""Blast-radius analysis: which assets a schema change actually breaks.

The diff engine says *what* changed; this engine says *who cares*. It seeds a
multi-source downstream traversal with the node id of every changed table or
column, then scores each reached asset on how badly it is likely to break and
explains the failure in concrete terms.

Scoring is deliberately deterministic and explainable -- no model in the loop --
because the number drives a deployment gate that must behave identically on
every run.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.graph.base import GraphStore
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import AssetType, BreakingSeverity, ChangeType, RiskLevel
from app.domain.models import ImpactedAsset, LineageNode, SchemaChange, SchemaDiff
from app.services.graph_builder import column_node_id, table_node_id

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _SeededChange:
    """A schema change paired with the identity production currently uses.

    A rename reports the new column name, but consumers are wired to the old
    one. Carrying both lets the engine traverse from the right graph node while
    reporting the name a reader would recognise.
    """

    change: SchemaChange
    production_target: str


# --------------------------------------------------------------------------- #
# Tuning constants
# --------------------------------------------------------------------------- #

#: How much an asset's kind amplifies the consequence of an upstream break.
#: Models and contracts score highest: a silently-retrained model or a violated
#: contract causes damage that is expensive to detect and to undo. KPIs score
#: low because they are individually cheap -- the dashboard hosting them carries
#: the real weight, and it is scored separately.
_ASSET_TYPE_MULTIPLIER: dict[AssetType, float] = {
    AssetType.ML_MODEL: 1.00,
    AssetType.DATA_CONTRACT: 0.98,
    AssetType.API: 0.95,
    AssetType.DASHBOARD: 0.85,
    AssetType.PIPELINE: 0.80,
    AssetType.REPORT: 0.70,
    AssetType.TABLE: 0.65,
    AssetType.KPI: 0.55,
    AssetType.COLUMN: 0.35,
}

#: Intrinsic severity of the change that reaches an asset.
_SEVERITY_FACTOR: dict[BreakingSeverity, float] = {
    BreakingSeverity.BREAKING: 1.00,
    BreakingSeverity.POTENTIALLY_BREAKING: 0.60,
    BreakingSeverity.NON_BREAKING: 0.22,
}

#: Per-hop attenuation. Impact is real but diminishing with distance: a
#: dashboard reading a dropped column fails outright; a roll-up two hops further
#: downstream usually degrades rather than dies.
_DEPTH_DECAY = 0.28

#: Risk-level thresholds applied to an individual asset's impact score.
_ASSET_RISK_THRESHOLDS: tuple[tuple[float, RiskLevel], ...] = (
    (75.0, RiskLevel.CRITICAL),
    (55.0, RiskLevel.HIGH),
    (30.0, RiskLevel.MEDIUM),
)


class ImpactEngine:
    """Computes the set of downstream assets affected by a schema diff."""

    def __init__(self, store: GraphStore, catalog: Catalog) -> None:
        """Initialise the engine.

        Args:
            store: Graph store used for the downstream traversal.
            catalog: Metadata catalog, used to enrich failure explanations.
        """
        self._store = store
        self._catalog = catalog

    # -- public API ----------------------------------------------------------- #

    def analyse(self, diff: SchemaDiff, *, max_depth: int = 10) -> list[ImpactedAsset]:
        """Return every asset impacted by `diff`, most severe first.

        Args:
            diff: The schema changes being evaluated.
            max_depth: Traversal ceiling.

        Returns:
            Impacted assets sorted by descending `impact_score`.
        """
        changes_by_node = self._seed_changes(diff)
        if not changes_by_node:
            return []

        reached = self._store.impact_paths(list(changes_by_node), max_depth=max_depth)
        logger.debug(
            "Impact traversal from %d seed(s) reached %d asset(s)",
            len(changes_by_node),
            len(reached),
        )

        impacted: list[ImpactedAsset] = []
        for node_id, (depth, path, sources) in reached.items():
            node = self._store.get_node(node_id)
            if node is None:  # pragma: no cover - store consistency guard
                continue

            seeded = [sc for src in sources for sc in changes_by_node.get(src, [])]
            if not seeded:
                continue

            changes = [sc.change for sc in seeded]
            score = self._score(node, depth, changes)
            impacted.append(
                ImpactedAsset(
                    node=node,
                    depth=depth,
                    path=path,
                    triggering_changes=sorted({sc.production_target for sc in seeded}),
                    impact_score=score,
                    risk_level=self._risk_level(score),
                    failure_mode=self._failure_mode(node, seeded),
                )
            )

        impacted.sort(key=lambda a: (-a.impact_score, a.depth, a.node.id))
        return impacted

    def analyse_node(self, node_id: str, *, max_depth: int = 10) -> list[ImpactedAsset]:
        """Return everything downstream of one node, scored as a total loss.

        Used by `GET /api/lineage/impact/{node_id}` to answer "what depends on
        this?" without reference to a specific proposed change.
        """
        reached = self._store.impact_paths([node_id], max_depth=max_depth)
        source = self._store.get_node(node_id)
        source_name = source.name if source else node_id

        synthetic = _SeededChange(
            change=SchemaChange(
                change_type=ChangeType.COLUMN_REMOVED,
                severity=BreakingSeverity.BREAKING,
                table=source_name.split(".")[0],
                column=source_name.split(".")[1] if "." in source_name else None,
                detail=f"Hypothetical removal of {source_name}",
            ),
            production_target=source_name,
        )

        impacted: list[ImpactedAsset] = []
        for reached_id, (depth, path, _sources) in reached.items():
            node = self._store.get_node(reached_id)
            if node is None:  # pragma: no cover
                continue
            score = self._score(node, depth, [synthetic.change])
            impacted.append(
                ImpactedAsset(
                    node=node,
                    depth=depth,
                    path=path,
                    triggering_changes=[source_name],
                    impact_score=score,
                    risk_level=self._risk_level(score),
                    failure_mode=self._failure_mode(node, [synthetic]),
                )
            )
        impacted.sort(key=lambda a: (-a.impact_score, a.depth, a.node.id))
        return impacted

    # -- internals ------------------------------------------------------------- #

    def _seed_changes(self, diff: SchemaDiff) -> dict[str, list[_SeededChange]]:
        """Map each changed asset's node id to the changes affecting it.

        Seeds must be expressed in the identity the *production* graph knows.
        A rename reports the new name (`customers.birth_date`), but nothing
        downstream depends on that yet -- consumers are wired to the old name
        (`customers.age`). Resolving to the pre-change identity is what makes
        the blast radius of a rename visible at all.
        """
        column_renames, table_renames = self._rename_maps(diff)
        seeds: dict[str, list[_SeededChange]] = {}
        unresolved: list[str] = []

        for change in diff.changes:
            resolved = self._resolve_seed_node(change, column_renames, table_renames)
            if resolved is None:
                # Purely additive changes (a new column or table) have no
                # existing consumers, so having no seed is the correct answer.
                unresolved.append(change.target)
                continue
            node_id, production_target = resolved
            # A table-level change also implicates everything the table
            # contains; the traversal covers that via CONTAINS edges.
            seeds.setdefault(node_id, []).append(
                _SeededChange(change=change, production_target=production_target)
            )

        if unresolved:
            logger.debug(
                "No production graph node for %d change target(s) (expected for "
                "additive changes): %s",
                len(unresolved),
                ", ".join(unresolved),
            )
        return seeds

    @staticmethod
    def _rename_maps(
        diff: SchemaDiff,
    ) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
        """Build new-name -> old-name lookups for renamed columns and tables."""
        column_renames: dict[tuple[str, str], str] = {}
        table_renames: dict[str, str] = {}
        for change in diff.changes:
            if change.change_type is ChangeType.COLUMN_RENAMED and change.column:
                old_name = str(change.old_value or "").strip()
                if old_name:
                    column_renames[(change.table.lower(), change.column.lower())] = old_name
            elif change.change_type is ChangeType.TABLE_RENAMED:
                old_name = str(change.old_value or "").strip()
                if old_name:
                    table_renames[change.table.lower()] = old_name
        return column_renames, table_renames

    def _resolve_seed_node(
        self,
        change: SchemaChange,
        column_renames: dict[tuple[str, str], str],
        table_renames: dict[str, str],
    ) -> tuple[str, str] | None:
        """Return `(node_id, production_target)` for a change, or None.

        `production_target` is the ``table.column`` name as it exists in
        production today, which is what downstream consumers are actually wired
        to and therefore what the report should name. Tries the pre-change
        identity first, then the literal one.
        """
        table = change.table.lower()
        old_table = table_renames.get(table, table)

        if change.column:
            column = change.column.lower()
            old_column = column_renames.get((table, column), column)
            candidates = [
                (column_node_id(old_table, old_column), f"{old_table}.{old_column}"),
                (column_node_id(table, column), f"{table}.{column}"),
                (column_node_id(old_table, column), f"{old_table}.{column}"),
            ]
        else:
            candidates = [
                (table_node_id(old_table), old_table),
                (table_node_id(table), table),
            ]

        for node_id, production_target in candidates:
            if self._store.get_node(node_id) is not None:
                return node_id, production_target
        return None

    def _score(
        self, node: LineageNode, depth: int, triggering: list[SchemaChange]
    ) -> float:
        """Score one impacted asset from 0-100.

        Combines the asset's business criticality, its kind, how far downstream
        it sits, and the worst severity among the changes that reach it.
        """
        criticality = node.criticality.weight
        type_multiplier = _ASSET_TYPE_MULTIPLIER.get(node.asset_type, 0.5)
        severity = max(_SEVERITY_FACTOR[c.severity] for c in triggering)
        decay = 1.0 / (1.0 + _DEPTH_DECAY * max(0, depth - 1))

        score = 100.0 * criticality * type_multiplier * severity * decay

        # Several independent breaking changes converging on one asset compound
        # its exposure, but with sharply diminishing returns.
        breaking_count = sum(
            1 for c in triggering if c.severity is BreakingSeverity.BREAKING
        )
        if breaking_count > 1:
            score *= 1.0 + min(0.25, 0.08 * (breaking_count - 1))

        return round(min(100.0, score), 1)

    @staticmethod
    def _risk_level(score: float) -> RiskLevel:
        """Bucket an individual asset's impact score."""
        for threshold, level in _ASSET_RISK_THRESHOLDS:
            if score >= threshold:
                return level
        return RiskLevel.LOW

    def _failure_mode(self, node: LineageNode, seeded: list[_SeededChange]) -> str:
        """Explain, concretely, how this asset breaks.

        The text is rendered verbatim in the change report, so it names the real
        asset and the column *as production knows it today* rather than
        describing the category.
        """
        worst_seed = max(seeded, key=lambda sc: _SEVERITY_FACTOR[sc.change.severity])
        worst = worst_seed.change
        target = worst_seed.production_target
        removed_or_renamed = worst.change_type in {
            ChangeType.COLUMN_REMOVED,
            ChangeType.COLUMN_RENAMED,
            ChangeType.TABLE_REMOVED,
            ChangeType.TABLE_RENAMED,
        }

        if node.asset_type is AssetType.DASHBOARD:
            tool = node.metadata.get("tool", "the BI tool")
            views = node.metadata.get("monthly_views")
            audience = f" ~{views:,} monthly views affected." if isinstance(views, int) and views else ""
            if removed_or_renamed:
                return (
                    f"{node.name} queries {target}, which no longer exists after this "
                    f"change. The next scheduled {tool} refresh will fail and the "
                    f"dashboard will serve stale data.{audience}"
                )
            return (
                f"{node.name} reads {target}; the altered definition will change "
                f"reported figures without any visible error.{audience}"
            )

        if node.asset_type is AssetType.ML_MODEL:
            framework = node.metadata.get("framework", "the model")
            if removed_or_renamed:
                return (
                    f"{node.name} trains on {target} as an input feature. The next "
                    f"{framework} training run will fail on the missing feature, and "
                    f"inference will silently degrade if it falls back to a default."
                )
            return (
                f"{node.name} uses {target} as a feature; changing its type or "
                f"nullability shifts the feature distribution and will skew "
                f"predictions until the model is retrained."
            )

        if node.asset_type is AssetType.API:
            calls = node.metadata.get("monthly_calls")
            volume = f" Serving ~{calls:,} calls/month." if isinstance(calls, int) and calls else ""
            consumers = node.metadata.get("consumers") or []
            who = f" Consumers: {', '.join(consumers)}." if consumers else ""
            if removed_or_renamed:
                return (
                    f"{node.name} exposes {target} in its response contract. Removing "
                    f"it is a breaking API change: clients deserialising the field "
                    f"will error.{volume}{who}"
                )
            return (
                f"{node.name} returns {target}; altering it changes the response "
                f"payload and may break strict client deserialisation.{volume}{who}"
            )

        if node.asset_type is AssetType.DATA_CONTRACT:
            guarantees = node.metadata.get("guarantees") or []
            breached = next(
                (g for g in guarantees if worst.column and worst.column in g),
                guarantees[0] if guarantees else None,
            )
            clause = f' Breached guarantee: "{breached}".' if breached else ""
            return (
                f"{node.name} formally guarantees the shape of {target} to its "
                f"registered consumers. This change violates that contract and "
                f"requires governance sign-off before release.{clause}"
            )

        if node.asset_type is AssetType.PIPELINE:
            orchestrator = node.metadata.get("orchestrator", "the scheduler")
            sla = node.metadata.get("sla_minutes")
            sla_text = f" SLA {sla} minutes." if sla else ""
            if removed_or_renamed:
                return (
                    f"{node.name} selects {target} in its transformation SQL. The "
                    f"next {orchestrator} run will fail with a missing-column error, "
                    f"blocking every table it produces.{sla_text}"
                )
            return (
                f"{node.name} reads {target}; the change alters its output values "
                f"and may break downstream type expectations.{sla_text}"
            )

        if node.asset_type is AssetType.KPI:
            dashboard = node.metadata.get("dashboard_name", "its dashboard")
            formula = node.metadata.get("formula")
            formula_text = f" Formula: {formula}." if formula else ""
            return (
                f"KPI '{node.name}' on {dashboard} is computed from {target} and will "
                f"stop resolving after this change.{formula_text}"
            )

        if node.asset_type is AssetType.TABLE:
            return (
                f"Table {node.name} is derived from {target} and will be rebuilt "
                f"incorrectly or fail to build after this change."
            )

        return (
            f"{node.name} depends on {target} and is affected by this change "
            f"({worst.change_type.value.replace('_', ' ')})."
        )
