"""The deployment gate: turning a risk score into a go / no-go decision.

Kept deliberately separate from `RiskEngine` because scoring and policy change
for different reasons. The score is a measurement; the gate is an organisational
choice about how much risk is acceptable and who has to agree to it.
"""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.domain.enums import AssetType, Criticality, DeploymentDecision, RiskLevel
from app.domain.models import DeploymentGate, ImpactedAsset, RiskAssessment, SchemaDiff

logger = get_logger(__name__)

#: Owners of these asset types must approve when their asset is tier-1.
_APPROVAL_REQUIRED_TYPES = frozenset(
    {
        AssetType.ML_MODEL,
        AssetType.DATA_CONTRACT,
        AssetType.API,
        AssetType.DASHBOARD,
        AssetType.PIPELINE,
    }
)


class DeploymentGateEngine:
    """Decides whether a change may deploy, and on what conditions."""

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialise the gate.

        Args:
            settings: Settings override, primarily for tests.
        """
        self._settings = settings or get_settings()

    def evaluate(
        self,
        risk: RiskAssessment,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
    ) -> DeploymentGate:
        """Return the deployment verdict for a scored change.

        Args:
            risk: The risk assessment.
            diff: The schema changes.
            impacted: Downstream assets affected.

        Returns:
            A `DeploymentGate` carrying the decision and its justification.
        """
        decision = self._decide(risk, diff)
        blocking = self._blocking_reasons(risk, diff, impacted, decision)
        conditions = self._conditions(diff, impacted, decision)
        approvers = self._approvers(impacted)

        gate = DeploymentGate(
            decision=decision,
            confidence=risk.deployment_confidence,
            blocking_reasons=blocking,
            conditions=conditions,
            required_approvers=approvers,
        )
        logger.info(
            "Deployment gate: %s (score=%.1f, confidence=%.1f, %d approver(s))",
            decision.value,
            risk.score,
            gate.confidence,
            len(approvers),
        )
        return gate

    # -- decision ------------------------------------------------------------- #

    def _decide(self, risk: RiskAssessment, diff: SchemaDiff) -> DeploymentDecision:
        """Apply the threshold policy."""
        if risk.score >= self._settings.risk_reject_threshold:
            return DeploymentDecision.REJECTED
        if risk.score >= self._settings.risk_approval_threshold:
            return DeploymentDecision.REQUIRES_APPROVAL
        if diff.has_breaking_changes:
            # Low aggregate score but a genuinely breaking change: safe to ship
            # only via the migration plan's expand/contract sequence.
            return DeploymentDecision.APPROVED_WITH_CONDITIONS
        return DeploymentDecision.APPROVED

    # -- justification --------------------------------------------------------- #

    def _blocking_reasons(
        self,
        risk: RiskAssessment,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        decision: DeploymentDecision,
    ) -> list[str]:
        """Reasons the change cannot proceed as-is."""
        if decision in {DeploymentDecision.APPROVED, DeploymentDecision.APPROVED_WITH_CONDITIONS}:
            return []

        reasons: list[str] = [
            f"Risk score {risk.score:.0f}/100 meets or exceeds the "
            f"{'rejection' if decision is DeploymentDecision.REJECTED else 'manual approval'} "
            f"threshold of "
            f"{self._settings.risk_reject_threshold if decision is DeploymentDecision.REJECTED else self._settings.risk_approval_threshold:.0f}."
        ]

        contracts = [a for a in impacted if a.node.asset_type is AssetType.DATA_CONTRACT]
        if contracts:
            reasons.append(
                f"{len(contracts)} data contract(s) would be violated: "
                f"{', '.join(sorted(a.node.name for a in contracts))}. Governance "
                "sign-off is mandatory."
            )

        models = [
            a
            for a in impacted
            if a.node.asset_type is AssetType.ML_MODEL
            and a.node.metadata.get("status") == "production"
        ]
        if models:
            reasons.append(
                f"{len(models)} production ML model(s) consume the changed columns: "
                f"{', '.join(sorted(a.node.name for a in models))}. Retraining must be "
                "scheduled before the old column is removed."
            )

        for change in diff.breaking_changes[:3]:
            reasons.append(
                f"Breaking change on {change.target}: {change.detail}"
            )

        return reasons

    def _conditions(
        self,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        decision: DeploymentDecision,
    ) -> list[str]:
        """Conditions that make the change safe to release."""
        if decision is DeploymentDecision.REJECTED:
            return [
                "Re-submit once the blocking issues above are resolved, or split the "
                "change so the breaking portion ships separately behind the "
                "expand/contract migration.",
            ]

        conditions: list[str] = []
        if diff.has_breaking_changes:
            conditions.append(
                "Deploy via the generated expand/migrate/contract migration plan; do "
                "not drop the old column in the same release."
            )
            conditions.append(
                f"Observe the {self._settings.default_deprecation_window_days}-day "
                "deprecation window before running the contract phase."
            )

        dashboards = [a for a in impacted if a.node.asset_type is AssetType.DASHBOARD]
        if dashboards:
            conditions.append(
                f"Update {len(dashboards)} dashboard(s) to the new column before the "
                "old one is retired: "
                f"{', '.join(sorted(a.node.name for a in dashboards)[:4])}."
            )

        apis = [a for a in impacted if a.node.asset_type is AssetType.API]
        if apis:
            conditions.append(
                f"Version or dual-serve {len(apis)} API(s) so existing clients keep "
                f"working: {', '.join(sorted(a.node.name for a in apis))}."
            )

        models = [a for a in impacted if a.node.asset_type is AssetType.ML_MODEL]
        if models:
            conditions.append(
                f"Retrain and validate {len(models)} ML model(s) against the new "
                f"feature definition: {', '.join(sorted(a.node.name for a in models))}."
            )

        conditions.append(
            "Confirm the rollback plan has been rehearsed and the point of no return "
            "is understood by the on-call engineer."
        )
        return conditions

    @staticmethod
    def _approvers(impacted: list[ImpactedAsset]) -> list[str]:
        """Distinct owners of tier-1 impacted assets that need sign-off."""
        approvers = {
            asset.node.owner
            for asset in impacted
            if asset.node.owner
            and asset.node.criticality is Criticality.TIER_1
            and asset.node.asset_type in _APPROVAL_REQUIRED_TYPES
        }
        return sorted(approvers)
