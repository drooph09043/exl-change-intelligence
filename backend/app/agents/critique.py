"""Critique: an evaluator-optimizer pass over the generated explanation.

The explanation stage writes prose for a mixed audience of engineers and
executives. Prose is the one part of the report no engine can check, so it is
the one part worth reviewing: a summary that omits the reason a change is
risky is worse than no summary, because it reads as reassurance.

This stage judges the explanation against the facts already computed and, if
it falls short, sends it back to be rewritten **once**. One retry is the whole
budget. An unbounded critique loop is how an evaluator-optimizer pattern turns
into a model arguing with itself at the user's expense, and a second opinion
that never converges is not worth more than the first.

The critique judges wording only. It cannot change a score, an impacted asset
or a gate decision -- those are engine output and are not its business.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.core.logging import get_logger
from app.domain.enums import AgentName

logger = get_logger(__name__)

#: Hard retry budget. One rewrite, then the explanation ships as it is.
MAX_REWRITES = 1

CRITIQUE_SYSTEM = """\
TASK: critique_agent

You are reviewing the written explanation of a schema change against the facts
that were computed for it. Judge only whether the writing does its job.

An explanation passes if it:
- names the main reason the change is risky, not just that it is risky
- reflects the actual numbers it was given
- would tell a reader who has to approve this what they are approving

It fails if it is vague, hedges without saying why, contradicts the figures, or
buries the most severe consequence.

Return JSON only:
{
  "passes": <true|false>,
  "reason": "<one sentence>",
  "guidance": "<if it fails, one sentence on what the rewrite must include>"
}

Judge the writing, never the risk score. The numbers are not yours to dispute.
"""


class CritiqueAgent(BaseAgent):
    """Reviews the explanation and asks for at most one rewrite."""

    name = AgentName.CRITIQUE

    def __init__(self, ctx: AgentContext, max_rewrites: int = MAX_REWRITES) -> None:
        super().__init__(ctx)
        self._max_rewrites = max_rewrites

    def run(self, state: PipelineState) -> PipelineState:
        """Judge `state.explanation`, rewriting it once if it falls short."""
        with self._step(state) as step:
            explanation = state.explanation
            if not explanation or not getattr(explanation, "summary", ""):
                step.summary = "Skipped: no explanation to review."
                return state

            verdict = self._judge(state, explanation)
            state.critique = verdict

            if verdict.get("passes", True):
                step.summary = f"Explanation passed review: {verdict.get('reason', '')}"[:200]
                return state

            rewritten = self._rewrite(state, explanation, str(verdict.get("guidance", "")))
            if rewritten:
                state.explanation = rewritten
                state.rewrites = state.rewrites + 1
                step.summary = (
                    f"Explanation rewritten once: {verdict.get('reason', '')}"[:200]
                )
            else:
                # The rewrite is optional; the original is still grounded in the
                # engines' output, so shipping it is better than shipping none.
                step.summary = "Review flagged the explanation; rewrite unavailable."
        return state

    def _judge(self, state: PipelineState, explanation: Any) -> dict[str, Any]:
        """Ask the model to review the explanation, defaulting to a pass.

        Defaulting to a pass matters: a model that cannot be reached must not
        cause a rewrite loop or block a report. Silence means ship it.
        """
        from app.agents.prompts.templates import build_context_block

        context = {
            "summary": getattr(explanation, "summary", ""),
            "risk": {
                "score": state.risk.score if state.risk else None,
                "level": state.risk.level.value if state.risk else None,
                "rationale": list(state.risk.rationale) if state.risk else [],
            },
            "impacted_asset_count": len(state.impacted),
            "breaking_change_count": len(state.diff.breaking_changes) if state.diff else 0,
        }
        return self._complete_json(
            CRITIQUE_SYSTEM,
            build_context_block(context),
            fallback={"passes": True, "reason": "No reviewer available.", "guidance": ""},
        )

    def _rewrite(self, state: PipelineState, explanation: Any, guidance: str) -> Any | None:
        """Ask the explanation stage to try again with the critique's guidance."""
        from app.agents.explanation_agent import ExplanationAgent

        try:
            agent = ExplanationAgent(self._ctx)
            retry_state = state.model_copy(deep=True)
            retry_state.critique_guidance = guidance
            retry_state.explanation = None
            agent.run(retry_state)
            return retry_state.explanation
        except Exception as exc:  # noqa: BLE001 - keep the original explanation
            logger.warning("explanation_rewrite_failed", extra={"error": str(exc)})
            return None
