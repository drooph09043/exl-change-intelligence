"""Rollback agent: derives the reversal plan from the migration plan.

`RollbackGenerator` inverts the migration steps deterministically and identifies
the point of no return. The model contributes the operational triggers -- the
observable conditions that should cause someone to pull the lever -- and the
gaps a schema-level rollback cannot close.

The generator is owned by a parallel workstream, so its import is guarded.
"""

from __future__ import annotations

import time
from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName, ChangeType, RiskLevel
from app.domain.models import MigrationPlan, RollbackPlan, SchemaDiff

try:  # pragma: no cover - availability depends on a parallel workstream
    from app.engines.rollback_generator import RollbackGenerator
except ImportError:  # pragma: no cover
    RollbackGenerator = None  # type: ignore[assignment, misc]

logger = get_logger(__name__)

#: Change types that destroy data and therefore bound reversibility.
_DESTRUCTIVE = frozenset(
    {
        ChangeType.COLUMN_REMOVED,
        ChangeType.COLUMN_RENAMED,
        ChangeType.TABLE_REMOVED,
        ChangeType.TABLE_RENAMED,
    }
)

#: Marker used in the trace when the generator module is not yet available.
GENERATOR_UNAVAILABLE = (
    "Rollback generator is not available in this build; no plan was produced."
)

#: Marker used when there is no migration plan to invert.
NO_MIGRATION_PLAN = (
    "No migration plan was produced, so there is nothing to invert."
)


class RollbackStep(BaseAgent):
    """Deterministic stage: builds the rollback plan.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.ROLLBACK

    def __init__(self, ctx: AgentContext, generator: Any | None = None) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            generator: Generator override, primarily for tests. Defaults to
                `RollbackGenerator` when that module is importable.
        """
        super().__init__(ctx)
        if generator is not None:
            self._generator = generator
        elif RollbackGenerator is not None:
            self._generator = RollbackGenerator(ctx.settings)
        else:
            self._generator = None

    @property
    def available(self) -> bool:
        """Whether a rollback generator is wired in."""
        return self._generator is not None

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.rollback`, or record a skipped step.

        Args:
            state: Pipeline state carrying `diff` and, ideally, `migration`.

        Returns:
            The same state, with a rollback plan when one could be generated.
        """
        skip_reason: str | None = None
        if not self.available:
            skip_reason = GENERATOR_UNAVAILABLE
        elif state.migration is None:
            skip_reason = NO_MIGRATION_PLAN

        if skip_reason is not None:
            logger.warning("rollback_skipped", extra={"reason": skip_reason})
            state.trace.append(
                self._trace(skip_reason, started=time.perf_counter(), status="skipped")
            )
            return state

        with self._step(state) as step:
            if state.diff is None:
                raise ValueError("Rollback planning requires a computed schema diff.")
            assert state.migration is not None  # guarded above

            plan = self._generator.generate(state.diff, state.migration)
            narrative = self._narrate(state.diff, plan)
            self._record_narrative(state, narrative)
            state.rollback = self._enrich(plan, narrative)

            step.summary = (
                f"Rollback plan: {len(plan.steps)} step(s), "
                f"{plan.data_loss_risk.value} data-loss risk, point of no return at "
                f"'{plan.point_of_no_return or 'none identified'}'."
            )
            logger.info("rollback_agent_complete", extra={"steps": len(plan.steps)})
        return state

    # -- enrichment ------------------------------------------------------------------ #

    @staticmethod
    def _enrich(plan: RollbackPlan, narrative: dict[str, Any]) -> RollbackPlan:
        """Fold narrative prose into the plan without altering its steps."""
        review = str(narrative.get("summary") or "").strip()
        if review and review not in plan.summary:
            plan.summary = f"{plan.summary}\n\n{review}".strip()

        for trigger in narrative.get("triggers") or []:
            text = str(trigger).strip()
            if text and text not in plan.triggers:
                plan.triggers.append(text)

        if not plan.point_of_no_return:
            candidate = str(narrative.get("point_of_no_return") or "").strip()
            plan.point_of_no_return = candidate or None
        return plan

    # -- narrative -------------------------------------------------------------------- #

    def _narrate(self, diff: SchemaDiff, plan: RollbackPlan) -> dict[str, Any]:
        """Assess reversibility, degrading to deterministic prose."""
        destructive = [c for c in diff.changes if c.change_type in _DESTRUCTIVE]
        context: dict[str, Any] = {
            "has_destructive_changes": bool(destructive),
            "destructive_targets": sorted({c.target for c in destructive}),
            "rollback_plan": {
                "strategy": plan.strategy,
                "summary": plan.summary,
                "data_loss_risk": plan.data_loss_risk.value,
                "point_of_no_return": plan.point_of_no_return,
                "triggers": plan.triggers,
                "steps": [
                    {"order": s.order, "title": s.title} for s in plan.steps
                ],
            },
        }
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(plan, bool(destructive)),
        )

    @staticmethod
    def _fallback(plan: RollbackPlan, destructive: bool) -> dict[str, Any]:
        """Deterministic assessment used when no provider can be reached."""
        summary = (
            "Every step before the contract phase is fully reversible because the "
            "original columns remain in place and populated; reversal is a matter of "
            "pointing consumers back at them."
        )
        summary += (
            " Once the contract phase drops the old columns, rollback depends on "
            "backup restoration rather than schema manipulation."
            if destructive
            else " No destructive operations are present, so the change is reversible "
            "throughout."
        )
        return {
            "summary": summary,
            "data_loss_risk": (
                plan.data_loss_risk.value
                if plan.data_loss_risk
                else RiskLevel.MEDIUM.value
            ),
            "point_of_no_return": plan.point_of_no_return
            or "Execution of the contract phase, which drops the superseded columns.",
            "triggers": [
                "Error rate on any affected API exceeds 1% for 5 consecutive minutes.",
                "Any tier-1 pipeline fails two consecutive scheduled runs.",
                "A tier-1 dashboard reports null or zero for a previously populated KPI.",
                "Row counts in the backfilled column diverge from the source by more "
                "than 0.01%.",
            ],
            "gaps": [
                "Rows written by consumers during the incident window may exist only "
                "in the new column; rolling back the schema does not roll back data.",
                "Downstream systems that already cached or exported the new shape will "
                "not be reverted by this plan.",
            ],
        }
