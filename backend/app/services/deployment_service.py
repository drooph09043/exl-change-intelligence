"""Deployment simulation and approval workflow (CONTRACTS.md §2.8, BUILD_SPEC.md §3).

`simulate` never re-derives risk or the gate decision -- `report.risk` and
`report.gate` already carry the deterministic engines' verdict, and this
service's job is purely operational: run a dry-run checklist against that
verdict, render it as a step-by-step console log an operator would recognise
from a real CI pipeline, and persist the outcome so `approve`/`reject` have
something to act on. A report generated before the gate ran (or from an older
schema) degrades to a conservative "requires approval" verdict rather than
raising, matching the platform's rule that a missing upstream signal should
never turn into a 500.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable, ContextManager, TYPE_CHECKING

from app.core.logging import get_logger
from app.db.repositories import DeploymentRepository
from app.db.session import session_scope, to_iso, utcnow
from app.domain.enums import DeploymentDecision, DeploymentStatus
from app.domain.models import ChangeReport

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

__all__ = ["DeploymentService"]

#: Status a step is reported under. Kept to a small, UI-friendly vocabulary.
_PASSED = "passed"
_WARNING = "warning"
_FAILED = "failed"

#: Verdict -> simulation-log status for the final gate-decision step.
_GATE_STEP_STATUS: dict[str, str] = {
    DeploymentDecision.REJECTED.value: _FAILED,
    DeploymentDecision.REQUIRES_APPROVAL.value: _WARNING,
    DeploymentDecision.APPROVED_WITH_CONDITIONS.value: _WARNING,
    DeploymentDecision.APPROVED.value: _PASSED,
}


class DeploymentService:
    """Dry-run, approve and reject deployments; read back their history."""

    def __init__(
        self, session_factory: Callable[[], ContextManager["Session"]] | None = None
    ) -> None:
        """Initialise the service.

        Args:
            session_factory: A zero-argument callable returning a context
                manager that yields a `Session`, defaulting to
                `app.db.session.session_scope`. Overridable in tests.
        """
        self._session_factory = session_factory or session_scope

    # -- public API --------------------------------------------------------- #

    def simulate(self, report: ChangeReport) -> dict[str, Any]:
        """Dry-run a deployment of `report` and persist the result.

        Args:
            report: A fully analysed change report.

        Returns:
            ``{"deployment_id", "decision", "confidence", "blocking_reasons",
            "conditions", "required_approvers", "simulation_log"}`` per
            CONTRACTS.md §2.8, where each `simulation_log` entry is
            ``{"step", "status", "message", "timestamp"}``.
        """
        started = utcnow()
        log: list[dict[str, Any]] = []

        def _step(offset_seconds: float, step: str, status: str, message: str) -> None:
            log.append(
                {
                    "step": step,
                    "status": status,
                    "message": message,
                    "timestamp": to_iso(started + timedelta(seconds=offset_seconds)),
                }
            )

        _step(
            0.4,
            "Preflight checks",
            _PASSED,
            f"Environment ready; comparing schema {report.from_version} against "
            f"{report.to_version}.",
        )

        breaking = len(report.diff.breaking_changes)
        _step(
            1.2,
            "Schema validation",
            _WARNING if breaking else _PASSED,
            (
                f"{breaking} breaking change(s) detected across "
                f"{len(report.diff.affected_tables)} table(s)."
                if breaking
                else "No breaking changes detected; every change is backwards compatible."
            ),
        )

        tier1_impacted = [
            asset for asset in report.impacted_assets if asset.node.criticality.value == "tier_1"
        ]
        _step(
            2.6,
            "Lineage impact check",
            _WARNING if tier1_impacted else _PASSED,
            f"{len(report.impacted_assets)} downstream asset(s) impacted, "
            f"{len(tier1_impacted)} of them tier-1.",
        )

        contract_hits = [
            asset
            for asset in report.impacted_assets
            if asset.node.asset_type.value == "data_contract"
        ]
        _step(
            4.1,
            "Data contract check",
            _WARNING if contract_hits else _PASSED,
            (
                f"{len(contract_hits)} data contract(s) reference the changed columns; "
                f"owners must acknowledge before the contract phase runs."
                if contract_hits
                else "No data contracts reference the changed columns."
            ),
        )

        risk_score = report.risk.score
        smoke_status = _FAILED if risk_score >= 85 else (_WARNING if risk_score >= 55 else _PASSED)
        _step(
            6.0,
            "Dependency smoke test",
            smoke_status,
            f"Simulated downstream consumer smoke test against a risk score of "
            f"{risk_score:.1f}/100.",
        )

        rollback = report.rollback_plan
        _step(
            7.3,
            "Rollback plan verification",
            _PASSED if rollback and rollback.steps else _WARNING,
            (
                f"Rollback plan has {len(rollback.steps)} step(s); point of no return: "
                f"{rollback.point_of_no_return or 'none identified'}."
                if rollback
                else "No rollback plan is attached to this report."
            ),
        )

        decision, confidence, blocking_reasons, conditions, required_approvers = self._gate_fields(
            report
        )
        decision_value = decision.value if hasattr(decision, "value") else str(decision)
        _step(
            8.5,
            "Deployment gate decision",
            _GATE_STEP_STATUS.get(decision_value, _WARNING),
            "; ".join(blocking_reasons) if blocking_reasons else f"Gate decision: {decision_value}.",
        )

        with self._session_factory() as session:
            record = DeploymentRepository(session).create(
                report_id=report.report_id,
                decision=decision,
                status=self._initial_status(decision_value),
                confidence=confidence,
                simulation_log=log,
            )

        logger.info(
            "deployment_simulated",
            extra={
                "report_id": report.report_id,
                "deployment_id": record["id"],
                "decision": decision_value,
                "confidence": confidence,
            },
        )
        return {
            "deployment_id": record["id"],
            "decision": decision_value,
            "confidence": confidence,
            "blocking_reasons": blocking_reasons,
            "conditions": conditions,
            "required_approvers": required_approvers,
            "simulation_log": log,
        }

    def approve(
        self, deployment_id: str, *, actor: str, comment: str | None = None
    ) -> dict[str, Any]:
        """Record a human approval on a pending deployment.

        Raises:
            NotFoundError: When `deployment_id` is unknown.
        """
        with self._session_factory() as session:
            record = DeploymentRepository(session).approve(
                deployment_id, actor=actor, comment=comment
            )
        logger.info("deployment_approved", extra={"deployment_id": deployment_id, "actor": actor})
        return record

    def reject(self, deployment_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        """Record a human rejection on a pending deployment.

        Raises:
            NotFoundError: When `deployment_id` is unknown.
        """
        with self._session_factory() as session:
            record = DeploymentRepository(session).reject(
                deployment_id, actor=actor, reason=reason
            )
        logger.info("deployment_rejected", extra={"deployment_id": deployment_id, "actor": actor})
        return record

    def history(self) -> list[dict[str, Any]]:
        """Return every deployment decision recorded so far, newest first."""
        with self._session_factory() as session:
            return DeploymentRepository(session).history()

    # -- helpers -------------------------------------------------------------- #

    @staticmethod
    def _gate_fields(
        report: ChangeReport,
    ) -> tuple[DeploymentDecision, float, list[str], list[str], list[str]]:
        """Pull the gate verdict off `report`, degrading gracefully when absent."""
        gate = report.gate
        if gate is None:
            return (
                DeploymentDecision.REQUIRES_APPROVAL,
                50.0,
                ["No deployment gate assessment is attached to this report."],
                [],
                [],
            )
        return (
            gate.decision,
            float(gate.confidence),
            list(gate.blocking_reasons),
            list(gate.conditions),
            list(gate.required_approvers),
        )

    @staticmethod
    def _initial_status(decision_value: str) -> DeploymentStatus:
        """Map a fresh simulation's decision to its starting lifecycle status."""
        if decision_value == DeploymentDecision.REJECTED.value:
            return DeploymentStatus.REJECTED
        if decision_value == DeploymentDecision.APPROVED.value:
            return DeploymentStatus.APPROVED
        return DeploymentStatus.AWAITING_APPROVAL
