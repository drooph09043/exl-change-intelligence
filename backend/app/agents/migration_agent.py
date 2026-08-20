"""Migration agent: wraps the deterministic expand/migrate/contract generator.

Every SQL statement, batch size and duration in the plan is produced by
`MigrationGenerator` from the diff and the catalog. The model contributes
operational judgement -- sequencing hazards, coordination steps -- which is
appended as prose to the plan's summary and validation checklist. No generated
SQL is ever model-authored.

The generator is owned by a parallel workstream, so its import is guarded: if it
has not landed yet, the agent records a skipped step and the rest of the report
is produced normally.
"""

from __future__ import annotations

import time
from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName
from app.domain.models import ImpactedAsset, MigrationPlan

try:  # pragma: no cover - availability depends on a parallel workstream
    from app.engines.migration_generator import MigrationGenerator
except ImportError:  # pragma: no cover
    MigrationGenerator = None  # type: ignore[assignment, misc]

logger = get_logger(__name__)

#: Marker used in the trace when the generator module is not yet available.
GENERATOR_UNAVAILABLE = (
    "Migration generator is not available in this build; no plan was produced."
)


class MigrationStep(BaseAgent):
    """Deterministic stage: builds the expand/contract migration plan.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.MIGRATION

    def __init__(self, ctx: AgentContext, generator: Any | None = None) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            generator: Generator override, primarily for tests. Defaults to
                `MigrationGenerator` when that module is importable.
        """
        super().__init__(ctx)
        if generator is not None:
            self._generator = generator
        elif MigrationGenerator is not None:
            self._generator = MigrationGenerator(ctx.settings)
        else:
            self._generator = None

    @property
    def available(self) -> bool:
        """Whether a migration generator is wired in."""
        return self._generator is not None

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.migration`, or record a skipped step.

        Args:
            state: Pipeline state carrying `diff` and `impacted`.

        Returns:
            The same state, with a migration plan when one could be generated.
        """
        if not self.available:
            logger.warning("migration_generator_unavailable")
            state.trace.append(
                self._trace(
                    GENERATOR_UNAVAILABLE,
                    started=time.perf_counter(),
                    status="skipped",
                )
            )
            return state

        with self._step(state) as step:
            if state.diff is None:
                raise ValueError("Migration planning requires a computed schema diff.")

            plan = self._generator.generate(state.diff, state.impacted, self.catalog)
            narrative = self._narrate(plan, state.impacted)
            self._record_narrative(state, narrative)
            state.migration = self._enrich(plan, narrative)

            step.summary = (
                f"Generated a {plan.strategy} plan: {len(plan.steps)} step(s), "
                f"{plan.estimated_duration_minutes} min, "
                f"{plan.deprecation_window_days}-day deprecation window, "
                f"{len(plan.notifications)} owner notification(s)."
            )
            logger.info("migration_agent_complete", extra={"steps": len(plan.steps)})
        return state

    # -- enrichment ---------------------------------------------------------------- #

    @staticmethod
    def _enrich(plan: MigrationPlan, narrative: dict[str, Any]) -> MigrationPlan:
        """Fold narrative prose into the plan without touching its mechanics."""
        review = str(narrative.get("summary") or "").strip()
        if review and review not in plan.summary:
            plan.summary = f"{plan.summary}\n\n{review}".strip()

        extra: list[str] = []
        for risk in narrative.get("sequencing_risks") or []:
            extra.append(f"Sequencing: {risk}")
        for step in narrative.get("additional_steps") or []:
            extra.append(f"Recommended: {step}")
        for note in narrative.get("coordination") or []:
            extra.append(f"Coordination: {note}")
        for item in extra:
            if item not in plan.validation_checklist:
                plan.validation_checklist.append(item)
        return plan

    # -- narrative ------------------------------------------------------------------ #

    def _narrate(
        self, plan: MigrationPlan, impacted: list[ImpactedAsset]
    ) -> dict[str, Any]:
        """Review the plan, degrading to deterministic prose."""
        owners = sorted({a.node.owner for a in impacted if a.node.owner})
        context: dict[str, Any] = {
            "affected_owners": owners,
            "impacted_asset_count": len(impacted),
            "migration_plan": {
                "strategy": plan.strategy,
                "summary": plan.summary,
                "deprecation_window_days": plan.deprecation_window_days,
                "estimated_duration_minutes": plan.estimated_duration_minutes,
                "requires_downtime": plan.requires_downtime,
                "steps": [
                    {
                        "order": s.order,
                        "title": s.title,
                        "phase": s.phase,
                        "reversible": s.reversible,
                        "estimated_duration_minutes": s.estimated_duration_minutes,
                    }
                    for s in plan.steps
                ],
            },
        }
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(plan, owners),
        )

    @staticmethod
    def _fallback(plan: MigrationPlan, owners: list[str]) -> dict[str, Any]:
        """Deterministic review used when no provider can be reached."""
        contract_steps = [s for s in plan.steps if s.phase == "contract"]
        risks = [
            "Dual-write logic must ship to the application before the backfill "
            "starts, otherwise rows written during the backfill window land with "
            "the new column empty.",
        ]
        if contract_steps:
            risks.insert(
                0,
                f"Step {contract_steps[0].order} ({contract_steps[0].title}) is the "
                f"irreversible one and must be gated on telemetry showing zero reads "
                f"of the old column, not on a calendar date.",
            )
        return {
            "summary": (
                f"The plan uses the {plan.strategy} pattern across {len(plan.steps)} "
                f"step(s), keeping the old and new shapes live simultaneously so no "
                f"consumer has to change at the same instant the database does."
            ),
            "sequencing_risks": risks,
            "additional_steps": [
                "Snapshot the affected tables immediately before the contract phase so "
                "recovery does not depend on the rollback script.",
            ],
            "coordination": [
                f"{owner} owns assets in the blast radius and must confirm cutover "
                f"before the contract phase."
                for owner in owners[:6]
            ]
            or ["No downstream owners identified in the catalog."],
            "confidence": 0.88,
        }
