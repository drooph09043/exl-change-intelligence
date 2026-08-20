"""Impact agent: scores the change and applies the deployment gate.

Both outputs are deterministic. `RiskEngine` produces an explainable 0-100 score
from six weighted factors; `DeploymentGateEngine` turns that score into a go /
no-go decision using thresholds from configuration. The model is asked to review
the score as a senior engineer would, but its opinion is recorded as narrative
only -- it never moves the number that drives the gate.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.lineage_agent import serialise_impacted
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName, AssetType, Criticality
from app.domain.models import ImpactedAsset, RiskAssessment, SchemaDiff
from app.engines.gate import DeploymentGateEngine
from app.engines.risk_engine import RiskEngine

logger = get_logger(__name__)


def serialise_risk(risk: RiskAssessment) -> dict[str, Any]:
    """Render a risk assessment for a prompt context block."""
    return {
        "score": risk.score,
        "level": risk.level.value,
        "confidence": risk.confidence,
        "deployment_confidence": risk.deployment_confidence,
        "rationale": risk.rationale,
        "factors": [
            {
                "name": factor.name,
                "description": factor.description,
                "raw_value": factor.raw_value,
                "normalized": factor.normalized,
                "weight": factor.weight,
                "contribution": factor.contribution,
            }
            for factor in risk.factors
        ],
    }


class ImpactStep(BaseAgent):
    """Deterministic stage: scores risk and applies the deployment gate.

    Named a step, not an agent: it runs in a fixed position and calls an
    engine. It makes no decisions, so calling it an agent would overstate
    what it does. The investigator and the critique are the stages that
    decide, and they are named accordingly.
    """

    name = AgentName.IMPACT

    def __init__(
        self,
        ctx: AgentContext,
        risk_engine: RiskEngine | None = None,
        gate_engine: DeploymentGateEngine | None = None,
    ) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            risk_engine: Risk engine override, primarily for tests.
            gate_engine: Gate engine override, primarily for tests.
        """
        super().__init__(ctx)
        self._risk = risk_engine or RiskEngine(ctx.settings)
        self._gate = gate_engine or DeploymentGateEngine(ctx.settings)

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.risk` and `state.gate`.

        Args:
            state: Pipeline state carrying `diff` and `impacted`.

        Returns:
            The same state, scored and gated.
        """
        with self._step(state) as step:
            if state.diff is None:
                raise ValueError("Risk assessment requires a computed schema diff.")

            risk = self._risk.assess(state.diff, state.impacted, self.catalog)
            gate = self._gate.evaluate(risk, state.diff, state.impacted)
            state.risk = risk
            state.gate = gate

            narrative = self._narrate(state.diff, state.impacted, risk)
            self._record_narrative(state, narrative)

            step.summary = (
                f"Risk {risk.score:.1f}/100 ({risk.level.value}); gate decision "
                f"{gate.decision.value} with {len(gate.required_approvers)} required "
                f"approver(s) and {len(gate.blocking_reasons)} blocking reason(s)."
            )
            logger.info(
                "impact_agent_complete",
                extra={"score": risk.score, "decision": gate.decision.value},
            )
        return state

    # -- narrative ---------------------------------------------------------------- #

    def _narrate(
        self, diff: SchemaDiff, impacted: list[ImpactedAsset], risk: RiskAssessment
    ) -> dict[str, Any]:
        """Review the score, degrading to a deterministic verdict."""
        context: dict[str, Any] = {
            "risk": serialise_risk(risk),
            "breaking_change_count": len(diff.breaking_changes),
            "impacted_asset_count": len(impacted),
            "impacted_assets": [serialise_impacted(a) for a in impacted],
        }
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(impacted, risk),
        )

    @staticmethod
    def _fallback(
        impacted: list[ImpactedAsset], risk: RiskAssessment
    ) -> dict[str, Any]:
        """Deterministic verdict used when no provider can be reached."""
        tier1 = [a for a in impacted if a.node.criticality is Criticality.TIER_1]
        models = [a for a in impacted if a.node.asset_type is AssetType.ML_MODEL]
        apis = [a for a in impacted if a.node.asset_type is AssetType.API]

        summary = (
            f"Scored {risk.score:.0f}/100 ({risk.level.value.upper()}), driven by "
            f"{len(tier1)} tier-1 asset(s) in the blast radius."
        )
        if models and apis:
            summary += (
                " Production ML features and externally-consumed APIs are both in "
                "scope, so failures would surface outside the data platform."
            )

        failure_modes = [
            {
                "asset": asset.node.id,
                "failure": asset.failure_mode
                or f"{asset.node.name} depends on the changed columns.",
                "detection": "Detected when the dependent process next executes.",
            }
            for asset in impacted[:8]
        ]
        return {
            "summary": summary,
            "agrees_with_score": True,
            "suggested_score": risk.score,
            "failure_modes": failure_modes,
            "business_impact": " ".join(risk.rationale),
        }
