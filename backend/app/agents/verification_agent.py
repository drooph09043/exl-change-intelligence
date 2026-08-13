"""Verification agent: proves the impact analysis is trustworthy.

Wraps the two-layer Verified Impact Engine (`app.engines.verification_engine`)
-- static shadow-lineage detection plus dynamic executable proof -- and asks
the model to comment on what it found. As with every other agent, the model's
opinion is narrative only: the trust score, shadow dependencies and execution
proofs all come from the deterministic engine, never from the model.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentContext, BaseAgent
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName
from app.domain.models import VerificationReport
from app.engines.verification_engine import VerificationEngine

logger = get_logger(__name__)


def serialise_verification(report: VerificationReport) -> dict[str, Any]:
    """Render a verification report for a prompt context block.

    Only lineage verifications that actually found something are included --
    an asset with zero shadow dependencies and a perfect trust score adds
    nothing for the model to reason about.
    """
    return {
        "overall_trust_score": report.overall_trust_score,
        "shadow_dependency_count": report.shadow_dependency_count,
        "stale_dependency_count": report.stale_dependency_count,
        "confirmed_breakages": report.confirmed_breakages,
        "lineage_verifications": [
            {
                "asset_id": lv.asset_id,
                "asset_name": lv.asset_name,
                "trust_score": lv.trust_score,
                "parsed": lv.parsed,
                "shadow_dependencies": [
                    {"reference": sd.reference, "kind": sd.kind, "detail": sd.detail}
                    for sd in lv.shadow_dependencies
                ],
            }
            for lv in report.lineage_verifications
            if lv.shadow_dependencies or not lv.parsed
        ],
        "execution_proofs": [
            {
                "pipeline_id": ep.pipeline_id,
                "pipeline_name": ep.pipeline_name,
                "breaks": ep.breaks,
                "baseline_status": ep.baseline_status,
                "post_change_status": ep.post_change_status,
                "post_change_error": ep.post_change_error,
                "proof_summary": ep.proof_summary,
            }
            for ep in report.execution_proofs
        ],
    }


class VerificationAgent(BaseAgent):
    """Runs the Verified Impact Engine and narrates the result."""

    name = AgentName.VERIFICATION

    def __init__(self, ctx: AgentContext, engine: VerificationEngine | None = None) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            engine: Verification engine override, primarily for tests.
        """
        super().__init__(ctx)
        self._engine = engine or VerificationEngine(ctx.catalog, ctx.settings.seed_data_dir)

    def run(self, state: PipelineState) -> PipelineState:
        """Populate `state.verification`.

        The engine's output depends only on `(from_version, to_version)` --
        the catalog and seed data are static within a deployment -- so the
        result is cached under that key. This is the one part of the
        pipeline with a real (if small) cost: rebuilding two SQLite sandboxes
        and running every impacted pipeline's SQL against both.

        Args:
            state: Pipeline state carrying `diff` and `impacted`.

        Returns:
            The same state, with the verification report attached.
        """
        with self._step(state) as step:
            if state.diff is None:
                raise ValueError("Verification requires a computed schema diff.")

            cache_key = self._cache_key(state.from_version, state.to_version)
            cached = self.cache.get(cache_key)
            if cached is not None:
                report = VerificationReport.model_validate_json(cached)
            else:
                report = self._engine.verify(state.diff, state.impacted)
                self.cache.set(
                    cache_key, report.model_dump_json(), ttl_seconds=self.settings.cache_ttl_seconds
                )
            state.verification = report

            narrative = self._narrate(report)
            self._record_narrative(state, narrative)

            step.summary = (
                f"Lineage trust score {report.overall_trust_score:.1f}/100 across "
                f"{len(report.lineage_verifications)} verified asset(s); "
                f"{report.shadow_dependency_count} undeclared and "
                f"{report.stale_dependency_count} stale dependency finding(s); "
                f"{report.confirmed_breakages} of {len(report.execution_proofs)} impacted "
                "pipeline(s) confirmed to break in a live sandbox run."
            )
            logger.info(
                "verification_agent_complete",
                extra={
                    "trust_score": report.overall_trust_score,
                    "shadow_dependencies": report.shadow_dependency_count,
                    "confirmed_breakages": report.confirmed_breakages,
                    "cache_hit": cached is not None,
                },
            )
        return state

    @staticmethod
    def _cache_key(from_version: str, to_version: str) -> str:
        return f"verification:{from_version}:{to_version}"

    # -- narrative ---------------------------------------------------------------- #

    def _narrate(self, report: VerificationReport) -> dict[str, Any]:
        """Explain what verification means for trust in the impact assessment."""
        context = serialise_verification(report)
        return self._complete_json(
            system_prompt_for(str(self.name)),
            build_context_block(context),
            fallback=self._fallback(report),
        )

    @staticmethod
    def _fallback(report: VerificationReport) -> dict[str, Any]:
        """Deterministic narrative used when no provider can be reached."""
        shadow_examples = [
            sd
            for lv in report.lineage_verifications
            for sd in lv.shadow_dependencies
            if sd.kind == "undeclared"
        ][:3]
        stale_examples = [
            sd
            for lv in report.lineage_verifications
            for sd in lv.shadow_dependencies
            if sd.kind == "stale"
        ][:2]
        breakages = [ep for ep in report.execution_proofs if ep.breaks]

        summary = (
            f"Independently verified {len(report.lineage_verifications)} asset(s) against their "
            f"real SQL/formulas: overall lineage trust score is "
            f"{report.overall_trust_score:.1f}/100, with "
            f"{report.shadow_dependency_count} undeclared and "
            f"{report.stale_dependency_count} stale dependency finding(s)."
        )
        if breakages:
            summary += (
                f" A live sandbox run confirmed {len(breakages)} of "
                f"{len(report.execution_proofs)} impacted pipeline(s) will actually fail, not "
                "just theoretically."
            )
        elif report.execution_proofs:
            summary += (
                f" All {len(report.execution_proofs)} impacted pipeline(s) ran successfully "
                "against a live sandbox both before and after the change."
            )

        clean = not shadow_examples and not stale_examples and not breakages
        confidence_note = (
            "Nothing above is guesswork: every declared dependency was checked against the code "
            "that actually runs, and every impacted pipeline that could be run was run -- this "
            "raises confidence in the impact assessment beyond what a declarative graph alone "
            "could support."
            if clean
            else "These findings are gaps between what the catalog declares and what the code "
            "actually does or does not survive -- resolve them before treating the impact "
            "assessment as complete."
        )

        return {
            "summary": summary,
            "shadow_dependency_examples": [
                f"{sd.reference} ({sd.kind}): {sd.detail}" for sd in shadow_examples + stale_examples
            ]
            or ["No undeclared or stale dependencies were found."],
            "breakage_examples": [ep.proof_summary for ep in breakages]
            or ["No impacted pipeline reproduced a failure in the sandbox."],
            "confidence_note": confidence_note,
        }
