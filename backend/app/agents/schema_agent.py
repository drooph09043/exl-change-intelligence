"""Schema agent: computes the structural diff between two schema versions.

The diff itself is produced by `SchemaDiffEngine` and is fully deterministic --
the same two versions always yield the same changes, with the same rename
inferences. The language model is used only to describe the change set; it never
adds, removes or re-classifies a change.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName, BreakingSeverity, ChangeType
from app.domain.models import SchemaChange, SchemaDiff
from app.engines.diff_engine import SchemaDiffEngine

logger = get_logger(__name__)


def serialise_change(change: SchemaChange) -> dict[str, Any]:
    """Render one schema change as the flat mapping the prompts expect."""
    return {
        "change_type": change.change_type.value,
        "severity": change.severity.value,
        "table": change.table,
        "column": change.column,
        "old_value": change.old_value,
        "new_value": change.new_value,
        "detail": change.detail,
        "rename_confidence": change.rename_confidence,
    }


class SchemaStep(BaseAgent):
    """Deterministic stage: computes the schema diff.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.SCHEMA

    def __init__(self, ctx: AgentContext, engine: SchemaDiffEngine | None = None) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            engine: Diff engine override, primarily for tests.
        """
        super().__init__(ctx)
        self._engine = engine or SchemaDiffEngine()

    def run(self, state: PipelineState) -> PipelineState:
        """Compute `state.diff` and record a narrative describing it.

        Args:
            state: Pipeline state carrying `from_version` and `to_version`.

        Returns:
            The same state, with `diff` populated.
        """
        with self._step(state) as step:
            old = self.catalog.version(state.from_version)
            new = self.catalog.version(state.to_version)
            diff = self._engine.diff(old, new)
            state.diff = diff

            narrative = self._narrate(diff)
            self._record_narrative(state, narrative)

            breaking = len(diff.breaking_changes)
            step.summary = (
                f"Diffed {state.from_version} -> {state.to_version}: "
                f"{len(diff.changes)} change(s) across "
                f"{len(diff.affected_tables)} table(s), {breaking} breaking."
            )
            logger.info("schema_agent_complete", extra={"changes": len(diff.changes)})
        return state

    # -- narrative -------------------------------------------------------------- #

    def _narrate(self, diff: SchemaDiff) -> dict[str, Any]:
        """Describe the change set, degrading to a deterministic summary."""
        context: dict[str, Any] = {
            "from_version": diff.from_version,
            "to_version": diff.to_version,
            "change_count": len(diff.changes),
            "affected_tables": diff.affected_tables,
            "summary_counts": diff.summary_counts(),
            "changes": [serialise_change(c) for c in diff.changes],
        }
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(diff),
        )

    @staticmethod
    def _fallback(diff: SchemaDiff) -> dict[str, Any]:
        """Deterministic description used when no provider can be reached."""
        breaking = diff.breaking_changes
        potential = [
            c for c in diff.changes if c.severity is BreakingSeverity.POTENTIALLY_BREAKING
        ]
        renames = [
            c
            for c in diff.changes
            if c.change_type in {ChangeType.COLUMN_RENAMED, ChangeType.TABLE_RENAMED}
        ]

        summary = (
            f"{diff.from_version} to {diff.to_version} carries {len(diff.changes)} "
            f"schema change(s) across {len(diff.affected_tables)} table(s), of which "
            f"{len(breaking)} are breaking and {len(potential)} are conditionally "
            f"breaking."
        )
        if renames:
            summary += (
                f" {len(renames)} of them are renames, so the data survives and the "
                f"change can ship without downtime if consumers are cut over first."
            )

        highlights = [
            f"{c.change_type.value.replace('_', ' ')} on {c.target}: {c.detail}"
            for c in (breaking + potential)[:5]
        ] or ["No breaking changes detected in this version bump."]

        dangers = [
            f"{c.target} was inferred as a rename rather than declared as one "
            f"(confidence {c.rename_confidence:.0%}); confirm intent with the owning "
            f"team before executing a data-copying migration."
            for c in renames
            if c.rename_confidence is not None
        ]
        confidences = [
            c.rename_confidence for c in diff.changes if c.rename_confidence is not None
        ]
        return {
            "summary": summary,
            "highlights": highlights,
            "hidden_dangers": dangers or ["No non-obvious hazards identified."],
            "confidence": round(sum(confidences) / len(confidences), 2)
            if confidences
            else 0.95,
        }
