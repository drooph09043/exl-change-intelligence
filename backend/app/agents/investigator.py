"""Investigator: the pipeline's one genuinely agentic step.

Every other stage in the change-analysis pipeline runs a deterministic engine
in a fixed order. This one runs only when a change scores above
`deep_analysis_threshold`, and when it runs it is handed tools and left to
decide what to look at.

It exists because the risk score is a weighted sum of six factors, and a
weighted sum cannot notice that two of the impacted assets are the same team's
only revenue dashboard, or that a "low" factor is low only because the catalog
is incomplete. The score says *how much*; this pass asks *what the score is
missing*.

What it may not do is change the score. It returns narrative and a list of
assets it thinks are under-weighted; `RiskAssessment` is untouched. That
separation is the platform's central claim -- the model chooses what to
investigate, the engines own every number -- and it is enforced here by the
agent simply having no way to write one.
"""

from __future__ import annotations

import json
from typing import Any

from app.adapters.llm.base import LLMMessage
from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.tools import TOOL_SPECS, ChatTools
from app.core.logging import get_logger
from app.domain.enums import AgentName

logger = get_logger(__name__)

#: Stopping condition. The investigator is exploring, not converging on a
#: single answer, so it needs a hard ceiling rather than a natural end.
MAX_INVESTIGATION_STEPS = 6

INVESTIGATOR_SYSTEM = """\
TASK: investigator

You are reviewing a proposed database schema change that has already been
scored as high risk by deterministic engines. The score, the impacted assets
and the breaking changes are given to you as facts.

Your job is not to re-score it. It is to find what a weighted score cannot see:

- An impacted asset whose real-world importance is understated by its tier.
- A failure that would surface outside the data platform, where nobody is
  watching for it.
- A dependency that looks fine because the catalog is incomplete rather than
  because it is safe.
- An ordering problem: something that breaks during the migration itself
  rather than after it.

Use the tools to look at specific assets. Investigate the ones most likely to
be under-weighted, not simply the first few listed.

Rules:
- Never state a risk score, or say the score should be higher or lower. You
  are adding what the score misses, not adjusting it.
- Ground every claim in a tool result. If you did not look it up, do not say it.
- If the analysis genuinely has no gaps, say so plainly. A fabricated concern
  is worse than none.

Finish with at most five short bullets. No preamble.
"""


class InvestigatorAgent(BaseAgent):
    """Model-driven investigation of a high-risk change."""

    name = AgentName.INVESTIGATOR

    def __init__(self, ctx: AgentContext, max_steps: int = MAX_INVESTIGATION_STEPS) -> None:
        super().__init__(ctx)
        self._max_steps = max_steps

    def run(self, state: PipelineState) -> PipelineState:
        """Investigate, and record the findings on the state.

        Args:
            state: Pipeline state, already carrying `risk` and `impacted`.

        Returns:
            The same state with `investigation` populated. A failure leaves it
            empty and degrades that section of the report rather than the run.
        """
        with self._step(state) as step:
            if state.risk is None:
                step.summary = "Skipped: nothing scored to investigate."
                return state

            if not self._ctx.llm.supports_tools:
                # Without tools there is no investigation to run -- only a
                # second opinion on facts already in the report, which the
                # explanation stage already gives. Say so rather than
                # manufacturing a pass that did not happen.
                state.investigation = (
                    "Deep investigation was skipped: the configured language "
                    "provider cannot call tools, so no independent lookups were "
                    "possible. The deterministic analysis above is unaffected."
                )
                step.summary = "Skipped: provider does not support tools."
                return state

            findings, calls = self._investigate(state)
            state.investigation = findings
            step.summary = (
                f"Investigated {calls} asset lookup(s) beyond the scored analysis."
                if calls
                else "Investigation returned no additional findings."
            )
        return state

    def _investigate(self, state: PipelineState) -> tuple[str, int]:
        """Run the bounded tool loop and return its findings."""
        tools = ChatTools(self.catalog, self._ctx.store)
        context = {
            "risk_score": state.risk.score if state.risk else None,
            "risk_level": state.risk.level.value if state.risk else None,
            "breaking_change_count": len(state.diff.breaking_changes) if state.diff else 0,
            "impacted_assets": [
                {
                    "id": a.node.id,
                    "name": a.node.name,
                    "asset_type": a.node.asset_type.value,
                    "criticality": a.node.criticality.value,
                    "depth": a.depth,
                }
                for a in state.impacted[:20]
            ],
        }

        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=INVESTIGATOR_SYSTEM),
            LLMMessage(
                role="user",
                content=(
                    "Here is the scored analysis. Investigate what it misses.\n\n"
                    + json.dumps(context, indent=2, default=str)
                ),
            ),
        ]

        calls = 0
        for _ in range(self._max_steps):
            try:
                response = self._ctx.llm.complete(messages, tools=TOOL_SPECS)
            except Exception as exc:  # noqa: BLE001 - degrade this section only
                logger.warning("investigation_failed", extra={"error": str(exc)})
                return "", calls

            if not response.tool_calls:
                return (response.content or "").strip(), calls

            messages.append(
                LLMMessage(
                    role="assistant",
                    content=response.content or "",
                    tool_calls=response.tool_calls,
                )
            )
            for call in response.tool_calls:
                # The investigator reads; it must not propose changes from
                # inside the pipeline, where no human is present to approve one.
                if call.name == "propose_column_change":
                    result: dict[str, Any] = {
                        "error": "Not available during automated analysis."
                    }
                else:
                    result = tools.dispatch(call.name, call.arguments)
                    calls += 1
                messages.append(
                    LLMMessage(
                        role="tool",
                        content=json.dumps(result, default=str)[:6000],
                        tool_call_id=call.id,
                        name=call.name,
                    )
                )

        logger.info("investigation_exhausted", extra={"steps": self._max_steps})
        return "", calls
