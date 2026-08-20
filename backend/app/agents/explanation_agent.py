"""Explanation agent: the change report in language a non-engineer can act on.

This is the most-read text in the product, so it is composed deterministically
from the diff, the blast radius and the risk assessment -- naming the actual
columns, dashboards, models, APIs and owning teams involved -- rather than left
to whatever a model happens to say. A hosted model, when one is configured,
rewrites that narrative; the offline analyser does not, because the composition
below is strictly more specific than a rule-based paraphrase of the same facts.

`AIExplanation.generated_by` and `.model` record which path produced the text so
the UI can label it honestly instead of implying a model wrote it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from app.agents.base import AgentContext, BaseAgent
from app.agents.impact_agent import serialise_risk
from app.agents.lineage_agent import serialise_impacted
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.agents.schema_agent import serialise_change
from app.core.logging import get_logger
from app.domain.enums import (
    AgentName,
    AssetType,
    BreakingSeverity,
    ChangeType,
    Criticality,
)
from app.domain.models import (
    AIExplanation,
    ImpactedAsset,
    RiskAssessment,
    SchemaChange,
    SchemaDiff,
)

logger = get_logger(__name__)

#: `generated_by` value when the narrative was composed from the engines.
SOURCE_DETERMINISTIC = "deterministic"

#: `generated_by` value when a hosted model rewrote the narrative.
SOURCE_LLM = "llm"

#: Change types whose production identity is the *old* name.
_RENAMES = frozenset({ChangeType.COLUMN_RENAMED, ChangeType.TABLE_RENAMED})

#: Readable singular labels for asset types.
_TYPE_LABEL: dict[AssetType, str] = {
    AssetType.DASHBOARD: "dashboard",
    AssetType.KPI: "KPI",
    AssetType.ML_MODEL: "machine-learning model",
    AssetType.API: "API",
    AssetType.PIPELINE: "data pipeline",
    AssetType.REPORT: "report",
    AssetType.DATA_CONTRACT: "data contract",
    AssetType.TABLE: "table",
    AssetType.COLUMN: "column",
}


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    """Return `"3 dashboards"` / `"1 dashboard"`, count included."""
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


def _join(items: Iterable[str], *, conjunction: str = "and", limit: int = 3) -> str:
    """Return a readable list, truncated with `+N more`."""
    values = [item for item in items if item]
    if not values:
        return ""
    shown, remainder = values[:limit], len(values) - limit
    if len(shown) == 1:
        head = shown[0]
    else:
        head = f"{', '.join(shown[:-1])} {conjunction} {shown[-1]}"
    return f"{head} (+{remainder} more)" if remainder > 0 else head


def production_target(change: SchemaChange) -> str:
    """Return the name production currently knows this change's target by.

    A rename is reported under its *new* name, but every existing consumer is
    wired to the old one, so the report has to name the old one for a reader to
    recognise what is at stake.
    """
    if change.change_type in _RENAMES and change.old_value:
        old = str(change.old_value)
        return f"{change.table}.{old}" if change.column else old
    return change.target


class ExplanationStep(BaseAgent):
    """Deterministic stage: assembles the written explanation.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.EXPLANATION

    def __init__(self, ctx: AgentContext) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
        """
        super().__init__(ctx)

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.explanation`.

        Args:
            state: Pipeline state carrying `diff`, `impacted` and `risk`.

        Returns:
            The same state, with a well-formed explanation attached.
        """
        with self._step(state) as step:
            if state.diff is None or state.risk is None:
                raise ValueError(
                    "Explanation requires a computed schema diff and risk assessment."
                )

            composed = self.compose(state.diff, state.impacted, state.risk, state)
            narrative = composed
            source = SOURCE_DETERMINISTIC
            model: str | None = None

            if self.settings.llm_enabled:
                enriched = self._complete_json(
                    system_prompt_for(str(self.name)),
                    build_context_block(
                        self._context(state.diff, state.impacted, state.risk)
                    ),
                    fallback=composed,
                )
                if self.used_hosted_model:
                    narrative, source, model = enriched, SOURCE_LLM, self._model_label

            self._record_narrative(state, narrative)
            state.explanation = AIExplanation(
                headline=str(narrative["headline"]),
                plain_english=str(narrative["plain_english"]),
                why_risky=[str(item) for item in narrative.get("why_risky", [])],
                recommended_actions=[
                    str(item) for item in narrative.get("recommended_actions", [])
                ],
                business_impact=(
                    str(narrative["business_impact"])
                    if narrative.get("business_impact")
                    else None
                ),
                generated_by=source,
                model=model,
            )
            step.summary = (
                f"Explained the change in plain English ({source}): "
                f"{state.explanation.headline}"
            )
            logger.info("explanation_agent_complete", extra={"source": source})
        return state

    # -- prompt context ------------------------------------------------------------- #

    @staticmethod
    def _context(
        diff: SchemaDiff, impacted: list[ImpactedAsset], risk: RiskAssessment
    ) -> dict[str, Any]:
        """Build the grounded facts block sent to a hosted model."""
        return {
            "from_version": diff.from_version,
            "to_version": diff.to_version,
            "changes": [serialise_change(c) for c in diff.changes],
            "risk": serialise_risk(risk),
            "impacted_asset_count": len(impacted),
            "impacted_assets": [serialise_impacted(a) for a in impacted],
        }

    # -- deterministic composition ---------------------------------------------------- #

    def compose(
        self,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        risk: RiskAssessment,
        state: PipelineState | None = None,
    ) -> dict[str, Any]:
        """Compose the full narrative from engine output alone.

        Args:
            diff: The schema changes.
            impacted: The blast radius, most severe first.
            risk: The scored assessment.
            state: Optional pipeline state, used for gate and migration details.

        Returns:
            A mapping with `headline`, `plain_english`, `why_risky`,
            `recommended_actions` and `business_impact`.
        """
        hero, hero_target = self._hero_change(diff, impacted)
        action = self._action_phrase(hero, hero_target) if hero else "This change"
        consumers = [a for a in impacted if a.node.asset_type is not AssetType.COLUMN]
        by_type = self._by_type(consumers)

        return {
            "headline": self._headline(action, impacted, consumers, risk),
            "plain_english": self._plain_english(
                diff, hero, hero_target, action, impacted, consumers, by_type
            ),
            "why_risky": self._why_risky(diff, impacted, risk),
            "recommended_actions": self._recommended_actions(
                diff, hero_target, by_type, consumers, state
            ),
            "business_impact": self._business_impact(impacted, consumers, risk, state),
        }

    # -- composition parts -------------------------------------------------------------- #

    @staticmethod
    def _by_type(
        consumers: list[ImpactedAsset],
    ) -> dict[AssetType, list[ImpactedAsset]]:
        """Group impacted consumers by asset type, preserving severity order."""
        grouped: dict[AssetType, list[ImpactedAsset]] = {}
        for asset in consumers:
            grouped.setdefault(asset.node.asset_type, []).append(asset)
        return grouped

    @staticmethod
    def _hero_change(
        diff: SchemaDiff, impacted: list[ImpactedAsset]
    ) -> tuple[SchemaChange | None, str]:
        """Pick the change that carries the story, and the name to call it by.

        The chosen change is the one that reaches the most downstream assets;
        ties break towards the more severe change. That is nearly always what a
        reader wants to hear about first.
        """
        if not diff.changes:
            return None, ""

        reach: Counter[str] = Counter()
        for asset in impacted:
            for target in asset.triggering_changes:
                reach[target.lower()] += 1

        severity_rank = {
            BreakingSeverity.BREAKING: 2,
            BreakingSeverity.POTENTIALLY_BREAKING: 1,
            BreakingSeverity.NON_BREAKING: 0,
        }
        scored = [
            (
                reach.get(production_target(change).lower(), 0),
                severity_rank[change.severity],
                change,
            )
            for change in diff.changes
        ]
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        hero = scored[0][2]
        return hero, production_target(hero)

    @staticmethod
    def _action_phrase(change: SchemaChange, target: str) -> str:
        """Describe the change as an action, in words a non-engineer reads."""
        kind = change.change_type
        if kind is ChangeType.COLUMN_RENAMED:
            return f"Renaming the {target} field to {change.table}.{change.column}"
        if kind is ChangeType.COLUMN_REMOVED:
            return f"Removing the {target} field"
        if kind is ChangeType.COLUMN_ADDED:
            return f"Adding the {target} field"
        if kind is ChangeType.TYPE_CHANGED:
            return (
                f"Changing the {target} field from {change.old_value} to "
                f"{change.new_value}"
            )
        if kind is ChangeType.NULLABILITY_CHANGED:
            return f"Making {target} {change.new_value}"
        if kind is ChangeType.TABLE_REMOVED:
            return f"Removing the {target} table"
        if kind is ChangeType.TABLE_RENAMED:
            return f"Renaming the {target} table to {change.table}"
        return f"{kind.value.replace('_', ' ').capitalize()} on {target}"

    def _headline(
        self,
        action: str,
        impacted: list[ImpactedAsset],
        consumers: list[ImpactedAsset],
        risk: RiskAssessment,
    ) -> str:
        """One sentence stating the bottom line."""
        subject = consumers or impacted
        noun = "downstream system" if consumers else "downstream asset"
        return (
            f"{action} would affect {_plural(len(subject), noun)} - "
            f"{risk.level.value.upper()} risk at {risk.score:.0f}/100."
        )

    def _plain_english(
        self,
        diff: SchemaDiff,
        hero: SchemaChange | None,
        hero_target: str,
        action: str,
        impacted: list[ImpactedAsset],
        consumers: list[ImpactedAsset],
        by_type: dict[AssetType, list[ImpactedAsset]],
        ) -> str:
        """Two to five sentences explaining what changes and what it means."""
        sentences: list[str] = []
        breaking = len(diff.breaking_changes)
        sentences.append(
            f"The team is proposing {_plural(len(diff.changes), 'change')} to the "
            f"database between {diff.from_version} and {diff.to_version}"
            + (
                f", {_plural(breaking, 'of which is breaking', 'of which are breaking')}"
                if breaking
                else ""
            )
            + f". The one that matters most is this: {action.lower()}."
        )

        if consumers:
            breakdown = _join(
                [
                    _plural(len(assets), _TYPE_LABEL.get(kind, kind.value))
                    for kind, assets in sorted(
                        by_type.items(), key=lambda kv: -len(kv[1])
                    )
                ],
                limit=5,
            )
            sentences.append(
                f"{hero_target or 'That field'} is not used in one place: "
                f"{_plural(len(consumers), 'system')} read it today, directly or "
                f"through something else that does - {breakdown}."
            )
            named = self._named_examples(by_type)
            if named:
                sentences.append(f"Concretely, that includes {named}.")

        silent = self._silent_failure_sentence(by_type)
        if silent:
            sentences.append(silent)

        owners = sorted({a.node.owner for a in consumers if a.node.owner})
        if owners:
            sentences.append(
                f"{_plural(len(owners), 'team')} own the affected systems - "
                f"{_join(owners, limit=4)} - and each of them has to move before the "
                f"old field can be retired."
            )
        elif not consumers:
            sentences.append(
                "Nothing in the catalog currently depends on the changed fields, so "
                "the change is contained within the database itself."
            )
        return " ".join(sentences)

    @staticmethod
    def _named_examples(by_type: dict[AssetType, list[ImpactedAsset]]) -> str:
        """Name the single most severe asset of each of the loudest types."""
        parts: list[str] = []
        for kind in (
            AssetType.DASHBOARD,
            AssetType.ML_MODEL,
            AssetType.API,
            AssetType.PIPELINE,
            AssetType.DATA_CONTRACT,
        ):
            assets = by_type.get(kind)
            if not assets:
                continue
            worst = assets[0]
            label = _TYPE_LABEL.get(kind, kind.value)
            extra = ""
            views = worst.node.metadata.get("monthly_views")
            calls = worst.node.metadata.get("monthly_calls")
            if isinstance(views, int) and views:
                extra = f" (~{views:,} views a month)"
            elif isinstance(calls, int) and calls:
                extra = f" (~{calls:,} calls a month)"
            parts.append(f"the {worst.node.name} {label}{extra}")
        return _join(parts, limit=4)

    @staticmethod
    def _silent_failure_sentence(
        by_type: dict[AssetType, list[ImpactedAsset]]
    ) -> str | None:
        """Explain how the failures would actually present themselves."""
        clauses: list[str] = []
        if by_type.get(AssetType.DASHBOARD) or by_type.get(AssetType.KPI):
            clauses.append("reports refresh into blanks or stop updating")
        if by_type.get(AssetType.ML_MODEL):
            clauses.append(
                "prediction models keep running but quietly get less accurate, with "
                "no error to alert on"
            )
        if by_type.get(AssetType.API):
            clauses.append("APIs return errors or empty fields to their consumers")
        if by_type.get(AssetType.PIPELINE):
            clauses.append("overnight data jobs fail on their next scheduled run")
        if by_type.get(AssetType.DATA_CONTRACT):
            clauses.append("published data guarantees are breached without notice")
        if not clauses:
            return None
        return (
            "If this ships as-is, most of those failures will not announce "
            f"themselves: {_join(clauses, limit=5)}."
        )

    @staticmethod
    def _why_risky(
        diff: SchemaDiff, impacted: list[ImpactedAsset], risk: RiskAssessment
    ) -> list[str]:
        """Specific, non-overlapping reasons this change carries risk."""
        reasons: list[str] = [line for line in risk.rationale[:4] if line]

        for asset in impacted[:3]:
            if asset.failure_mode and asset.node.criticality is Criticality.TIER_1:
                reasons.append(asset.failure_mode)

        if len(reasons) < 5:
            covered = " ".join(reasons).lower()
            for factor in sorted(
                risk.factors, key=lambda f: -f.contribution
            ):
                if factor.contribution <= 0:
                    continue
                if factor.name.replace("_", " ") in covered:
                    continue
                reasons.append(
                    f"{factor.name.replace('_', ' ').capitalize()} adds "
                    f"{factor.contribution:.1f} points to the score: "
                    f"{factor.description}"
                )
                if len(reasons) >= 5:
                    break

        if not reasons:
            reasons.append(
                f"{_plural(len(diff.changes), 'schema change')} with no catalogued "
                f"consumers; the residual risk is undeclared dependencies."
            )
        return reasons[:6]

    def _recommended_actions(
        self,
        diff: SchemaDiff,
        hero_target: str,
        by_type: dict[AssetType, list[ImpactedAsset]],
        consumers: list[ImpactedAsset],
        state: PipelineState | None,
    ) -> list[str]:
        """Concrete next steps, most important first."""
        window = self.settings.default_deprecation_window_days
        field = hero_target or "the changed field"
        actions: list[str] = []

        if diff.has_breaking_changes:
            actions.append(
                f"Do not ship this as a single release. Add the new field alongside "
                f"{field} and keep both live, so nothing breaks on day one."
            )
            actions.append(
                f"Backfill the new field from {field} and reconcile the two until "
                f"they agree before anything is switched over."
            )

        models = by_type.get(AssetType.ML_MODEL, [])
        if models:
            actions.append(
                f"Retrain and re-validate {_plural(len(models), 'model')} that use "
                f"{field} as a feature - {_join([a.node.name for a in models])} - "
                f"before the old field disappears; their accuracy depends on it."
            )

        apis = by_type.get(AssetType.API, [])
        if apis:
            actions.append(
                f"Version or dual-serve {_plural(len(apis), 'API')} so existing "
                f"clients keep working: {_join([a.node.name for a in apis])}."
            )

        dashboards = by_type.get(AssetType.DASHBOARD, [])
        if dashboards:
            actions.append(
                f"Repoint {_plural(len(dashboards), 'dashboard')} at the new field "
                f"before the old one is retired, starting with "
                f"{_join([a.node.name for a in dashboards])}."
            )

        contracts = by_type.get(AssetType.DATA_CONTRACT, [])
        if contracts:
            actions.append(
                f"Get governance sign-off on {_plural(len(contracts), 'data contract')} "
                f"this change breaches: {_join([a.node.name for a in contracts])}."
            )

        owners = sorted({a.node.owner for a in consumers if a.node.owner})
        if owners:
            approvers = state.gate.required_approvers if state and state.gate else []
            who = _join(approvers or owners, limit=4)
            actions.append(
                f"Notify {_plural(len(approvers or owners), 'owning team')} - {who} - "
                f"and hold the {window}-day deprecation window open for them."
            )

        actions.append(
            f"Remove {field} only once read telemetry shows zero queries against it, "
            f"not on a calendar date."
        )
        return actions[:6]

    @staticmethod
    def _business_impact(
        impacted: list[ImpactedAsset],
        consumers: list[ImpactedAsset],
        risk: RiskAssessment,
        state: PipelineState | None,
    ) -> str:
        """One paragraph on the commercial consequence."""
        tier1 = [a for a in consumers if a.node.criticality is Criticality.TIER_1]
        views = sum(
            int(a.node.metadata.get("monthly_views") or 0)
            for a in consumers
            if a.node.asset_type is AssetType.DASHBOARD
        )
        calls = sum(
            int(a.node.metadata.get("monthly_calls") or 0)
            for a in consumers
            if a.node.asset_type is AssetType.API
        )

        parts: list[str] = []
        if tier1:
            parts.append(
                f"{_plural(len(tier1), 'business-critical (tier-1) system')} sit in "
                f"the blast radius, including {_join([a.node.name for a in tier1])}."
            )
        else:
            parts.append(
                "No tier-1 systems are directly affected, so the commercial exposure "
                "is limited to internal reporting."
            )

        reach: list[str] = []
        if views:
            reach.append(f"roughly {views:,} dashboard views a month")
        if calls:
            reach.append(f"roughly {calls:,} API calls a month")
        if reach:
            parts.append(
                f"Together the affected systems serve {_join(reach, limit=2)}."
            )

        parts.append(
            "The real cost is not the outage but the delay in noticing it: a broken "
            "report is usually found by the person reading it, and a degraded model "
            "shows up in the business metric weeks later."
        )

        if state is not None and state.gate is not None:
            parts.append(
                f"The deployment gate returned "
                f"{state.gate.decision.value.replace('_', ' ')} with "
                f"{risk.deployment_confidence:.0f}% confidence"
                + (
                    f", and requires sign-off from "
                    f"{_join(state.gate.required_approvers, limit=4)}."
                    if state.gate.required_approvers
                    else "."
                )
            )
        parts.append(
            "Delivered through the staged migration described in this report, the "
            "same change carries near-zero customer impact and costs a few days of "
            "coordination instead."
        )
        return " ".join(parts)
