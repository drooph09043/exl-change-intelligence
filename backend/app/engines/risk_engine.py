"""Weighted risk scoring for a proposed schema change.

Produces a 0-100 score from six independently-explainable factors. Every factor
reports its raw measurement, its normalised value, its weight and its
contribution, so a reviewer can always answer "why is this an 82?" -- which is
the difference between a gate engineers trust and one they route around.

Weights live in `Settings` (`risk_weight_*`) rather than here so they can be
tuned per environment without a code change.
"""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import AssetType, BreakingSeverity, Criticality, RiskLevel
from app.domain.models import (
    ImpactedAsset,
    RiskAssessment,
    RiskFactor,
    SchemaDiff,
)

logger = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Normalisation reference points
# --------------------------------------------------------------------------- #
#
# Each factor is normalised to 0-1 against a "this is as bad as it realistically
# gets" reference. Saturating rather than scaling to the observed maximum keeps
# scores comparable between one change and the next.

#: Breaking changes at which the breaking-change factor saturates.
_BREAKING_SATURATION = 4

#: Number of impacted assets at which blast radius saturates.
_BLAST_RADIUS_SATURATION = 25

#: Number of impacted tier-1 assets at which the criticality factor saturates.
_TIER1_SATURATION = 6

#: Number of impacted ML models at which that factor saturates.
_ML_MODEL_SATURATION = 2

#: Number of violated data contracts at which that factor saturates.
_CONTRACT_SATURATION = 2

#: Number of affected PII columns at which the PII factor saturates.
_PII_SATURATION = 3

#: Metadata coverage below which the assessment's confidence is reduced: if the
#: catalog knows about very few assets, absence of impact is weak evidence.
_MIN_ASSETS_FOR_FULL_CONFIDENCE = 20


def _saturating(value: float, ceiling: float) -> float:
    """Normalise `value` to 0-1, saturating at `ceiling`."""
    if ceiling <= 0:
        return 0.0
    return min(1.0, max(0.0, value / ceiling))


class RiskEngine:
    """Scores a schema change on its likelihood of causing production harm."""

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialise the engine.

        Args:
            settings: Settings override, primarily for tests.
        """
        self._settings = settings or get_settings()

    # -- public API ----------------------------------------------------------- #

    def assess(
        self,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        catalog: Catalog,
    ) -> RiskAssessment:
        """Score a proposed change.

        Args:
            diff: The schema changes.
            impacted: Output of the impact engine.
            catalog: Metadata catalog, used for PII lookup and confidence.

        Returns:
            A fully-populated `RiskAssessment`.
        """
        factors = [
            self._breaking_changes_factor(diff),
            self._blast_radius_factor(impacted),
            self._criticality_factor(impacted),
            self._ml_model_factor(impacted),
            self._data_contract_factor(impacted),
            self._pii_factor(diff, catalog),
        ]

        score = round(min(100.0, sum(f.contribution for f in factors)), 1)
        level = RiskLevel.from_score(score)
        confidence = self._confidence(catalog, impacted)

        assessment = RiskAssessment(
            score=score,
            level=level,
            factors=factors,
            confidence=confidence,
            rationale=self._rationale(diff, impacted, factors, score, level),
        )
        logger.info(
            "Risk assessed: score=%.1f level=%s confidence=%.2f (%d impacted assets)",
            score,
            level.value,
            confidence,
            len(impacted),
        )
        return assessment

    # -- factors ---------------------------------------------------------------- #

    def _breaking_changes_factor(self, diff: SchemaDiff) -> RiskFactor:
        """Score the intrinsic severity of the changes themselves."""
        breaking = len(diff.breaking_changes)
        potential = sum(
            1
            for c in diff.changes
            if c.severity is BreakingSeverity.POTENTIALLY_BREAKING
        )
        # A potentially-breaking change counts for half a breaking one.
        weighted = breaking + 0.5 * potential
        return RiskFactor(
            name="breaking_changes",
            description=(
                f"{breaking} breaking and {potential} potentially-breaking change(s) "
                f"out of {len(diff.changes)} total."
            ),
            raw_value=float(breaking),
            normalized=_saturating(weighted, _BREAKING_SATURATION),
            weight=self._settings.risk_weight_breaking_changes,
        )

    def _blast_radius_factor(self, impacted: list[ImpactedAsset]) -> RiskFactor:
        """Score how widely the change propagates."""
        # Columns are intermediate plumbing, not things a team owns and operates.
        consumers = [
            a for a in impacted if a.node.asset_type is not AssetType.COLUMN
        ]
        return RiskFactor(
            name="blast_radius",
            description=(
                f"{len(consumers)} downstream asset(s) depend on the changed "
                f"columns across {len({a.node.asset_type for a in consumers})} asset type(s)."
            ),
            raw_value=float(len(consumers)),
            normalized=_saturating(len(consumers), _BLAST_RADIUS_SATURATION),
            weight=self._settings.risk_weight_asset_blast_radius,
        )

    def _criticality_factor(self, impacted: list[ImpactedAsset]) -> RiskFactor:
        """Score the business tier of what is affected."""
        tier1 = [a for a in impacted if a.node.criticality is Criticality.TIER_1]
        names = ", ".join(sorted({a.node.name for a in tier1})[:3])
        suffix = f" (e.g. {names})" if names else ""
        return RiskFactor(
            name="criticality",
            description=(
                f"{len(tier1)} tier-1 (revenue or regulatory impacting) asset(s) "
                f"affected{suffix}."
            ),
            raw_value=float(len(tier1)),
            normalized=_saturating(len(tier1), _TIER1_SATURATION),
            weight=self._settings.risk_weight_criticality,
        )

    def _ml_model_factor(self, impacted: list[ImpactedAsset]) -> RiskFactor:
        """Score ML exposure, which fails silently and is slow to detect."""
        models = [a for a in impacted if a.node.asset_type is AssetType.ML_MODEL]
        production = [a for a in models if a.node.metadata.get("status") == "production"]
        names = ", ".join(sorted(a.node.name for a in models))
        return RiskFactor(
            name="ml_models",
            description=(
                f"{len(models)} ML model(s) affected, {len(production)} in production"
                + (f": {names}." if names else ".")
            ),
            raw_value=float(len(models)),
            # Production models weigh full; staging/retired ones count half.
            normalized=_saturating(
                len(production) + 0.5 * (len(models) - len(production)),
                _ML_MODEL_SATURATION,
            ),
            weight=self._settings.risk_weight_ml_models,
        )

    def _data_contract_factor(self, impacted: list[ImpactedAsset]) -> RiskFactor:
        """Score formal contract violations, which carry governance cost."""
        contracts = [
            a for a in impacted if a.node.asset_type is AssetType.DATA_CONTRACT
        ]
        names = ", ".join(sorted(a.node.name for a in contracts))
        return RiskFactor(
            name="data_contracts",
            description=(
                f"{len(contracts)} data contract(s) violated"
                + (f": {names}." if names else ".")
            ),
            raw_value=float(len(contracts)),
            normalized=_saturating(len(contracts), _CONTRACT_SATURATION),
            weight=self._settings.risk_weight_data_contracts,
        )

    def _pii_factor(self, diff: SchemaDiff, catalog: Catalog) -> RiskFactor:
        """Score whether personal data is involved, which adds legal exposure."""
        pii_columns: set[str] = set()
        try:
            baseline = catalog.baseline_version()
        except Exception:  # pragma: no cover - empty catalog guard
            baseline = None

        if baseline is not None:
            for change in diff.changes:
                table = baseline.table(change.table)
                if table is None or not change.column:
                    continue
                # Renames report the new name; check the old one too.
                for candidate in filter(None, {change.column, str(change.old_value or "")}):
                    column = table.column(candidate)
                    if column is not None and column.pii:
                        pii_columns.add(f"{table.name}.{column.name}")

        names = ", ".join(sorted(pii_columns))
        return RiskFactor(
            name="pii_exposure",
            description=(
                f"{len(pii_columns)} column(s) carrying personal data affected"
                + (f": {names}." if names else ".")
            ),
            raw_value=float(len(pii_columns)),
            normalized=_saturating(len(pii_columns), _PII_SATURATION),
            weight=self._settings.risk_weight_pii,
        )

    # -- confidence & narrative ------------------------------------------------- #

    @staticmethod
    def _confidence(catalog: Catalog, impacted: list[ImpactedAsset]) -> float:
        """How much to trust this assessment, given metadata coverage.

        Impact analysis can only see dependencies that were declared. A thin
        catalog means a low blast radius is weak evidence of safety, so the
        assessment says so rather than projecting false certainty.
        """
        counts = catalog.asset_counts()
        known_assets = (
            counts["dashboards"]
            + counts["ml_models"]
            + counts["apis"]
            + counts["pipelines"]
            + counts["contracts"]
        )
        coverage = _saturating(known_assets, _MIN_ASSETS_FOR_FULL_CONFIDENCE)
        # Never report below 0.5: the schema diff itself is always certain.
        return round(0.5 + 0.5 * coverage, 2)

    @staticmethod
    def _rationale(
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        factors: list[RiskFactor],
        score: float,
        level: RiskLevel,
    ) -> list[str]:
        """Compose the human explanation shown at the top of the report."""
        lines: list[str] = [
            f"Overall risk scores {score:.0f}/100 ({level.value.upper()}), driven "
            f"primarily by {', '.join(f.name.replace('_', ' ') for f in sorted(factors, key=lambda f: -f.contribution)[:2])}."
        ]

        breaking = diff.breaking_changes
        if breaking:
            targets = ", ".join(sorted({c.target for c in breaking})[:3])
            lines.append(
                f"{len(breaking)} change(s) are breaking by construction, affecting "
                f"{targets}. Existing consumers will fail rather than degrade."
            )
        else:
            lines.append(
                "No strictly breaking changes were detected; the risk here comes "
                "from behavioural change rather than outright failure."
            )

        by_type: dict[AssetType, int] = {}
        for asset in impacted:
            if asset.node.asset_type is AssetType.COLUMN:
                continue
            by_type[asset.node.asset_type] = by_type.get(asset.node.asset_type, 0) + 1
        if by_type:
            breakdown = ", ".join(
                f"{count} {atype.value.replace('_', ' ')}{'s' if count != 1 else ''}"
                for atype, count in sorted(by_type.items(), key=lambda kv: -kv[1])
            )
            lines.append(f"Blast radius spans {breakdown}.")

        critical_assets = [a for a in impacted if a.risk_level is RiskLevel.CRITICAL]
        if critical_assets:
            worst = ", ".join(a.node.name for a in critical_assets[:3])
            lines.append(
                f"{len(critical_assets)} asset(s) are individually critical, including "
                f"{worst}. These need owner sign-off before release."
            )

        models = [a for a in impacted if a.node.asset_type is AssetType.ML_MODEL]
        if models:
            lines.append(
                f"{len(models)} ML model(s) consume the changed columns as features. "
                "Model failures surface as quiet accuracy loss rather than errors, so "
                "they are weighted heavily here."
            )

        return lines
