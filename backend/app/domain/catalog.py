"""Catalog domain model: the non-schema half of the enterprise metadata.

`app.domain.models` describes what the *data* looks like (tables, columns,
versions). This module describes what the *business* has built on top of it --
dashboards, KPIs, ML models, APIs, pipelines and data contracts -- because that
is where the cost of a schema change actually lands.

Every asset declares its dependencies as bare ``table.column`` (or bare
``table``) strings, exactly as documented in CONTRACTS.md §1.7. The conversion
to ``column:``/``table:`` graph node ids happens once, in
`app.services.graph_builder`, so the on-disk metadata stays human-editable.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.core.exceptions import NotFoundError
from app.domain.enums import Criticality
from app.domain.models import DomainModel, SchemaVersion, is_draft


def _dependency_matches(declared: str, target: str) -> bool:
    """Return True when a declared dependency covers `target`.

    A dependency is written as ``table`` or ``table.column``. Matching is
    hierarchical in both directions: asking about a whole table matches assets
    that depend on any of its columns, and asking about a column matches assets
    that depend on the whole table (they read the column transitively).

    Args:
        declared: A `depends_on` entry from an asset.
        target: The dependency being looked up.

    Returns:
        True when the declared dependency and the target overlap.
    """
    declared = declared.strip().lower()
    target = target.strip().lower()
    if not declared or not target:
        return False
    return (
        declared == target
        or declared.startswith(f"{target}.")
        or target.startswith(f"{declared}.")
    )


# --------------------------------------------------------------------------- #
# Analytics assets
# --------------------------------------------------------------------------- #


class KPIDefinition(DomainModel):
    """A single business metric rendered on a dashboard."""

    id: str
    name: str
    description: str | None = None
    formula: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class Dashboard(DomainModel):
    """A BI dashboard and the KPIs it publishes."""

    id: str
    name: str
    description: str | None = None
    owner: str | None = None
    domain: str | None = None
    criticality: Criticality = Criticality.TIER_2
    tool: str = "PowerBI"
    refresh_schedule: str | None = None
    monthly_views: int = 0
    kpis: list[KPIDefinition] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    upstream_dashboards: list[str] = Field(
        default_factory=list,
        description="Ids of dashboards this one aggregates (executive roll-ups).",
    )


class ModelFeature(DomainModel):
    """One input feature of an ML model, traced back to its source column."""

    name: str
    source: str
    importance: float = 0.0


class MLModel(DomainModel):
    """A deployed machine-learning model and the columns it is trained on."""

    id: str
    name: str
    description: str | None = None
    owner: str | None = None
    framework: str = "XGBoost"
    version: str = "1.0.0"
    criticality: Criticality = Criticality.TIER_2
    status: str = "production"
    training_frequency: str | None = None
    business_metric: str | None = None
    features: list[ModelFeature] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Service assets
# --------------------------------------------------------------------------- #


class APIEndpoint(DomainModel):
    """A single operation exposed by an API asset."""

    method: str
    path: str
    description: str | None = None
    request_schema: dict[str, Any] = Field(default_factory=dict)
    response_schema: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class APIAsset(DomainModel):
    """A production HTTP API serving data to internal or external consumers."""

    id: str
    name: str
    description: str | None = None
    owner: str | None = None
    base_path: str = "/"
    criticality: Criticality = Criticality.TIER_2
    consumers: list[str] = Field(default_factory=list)
    monthly_calls: int = 0
    endpoints: list[APIEndpoint] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)

    @property
    def all_dependencies(self) -> list[str]:
        """Union of the asset-level and endpoint-level `depends_on` entries."""
        seen: dict[str, None] = dict.fromkeys(self.depends_on)
        for endpoint in self.endpoints:
            seen.update(dict.fromkeys(endpoint.depends_on))
        return list(seen)


class Pipeline(DomainModel):
    """An orchestrated data pipeline: what it reads and what it writes."""

    id: str
    name: str
    description: str | None = None
    owner: str | None = None
    orchestrator: str = "Airflow"
    schedule: str | None = None
    criticality: Criticality = Criticality.TIER_2
    sla_minutes: int = 60
    sql: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    produces: list[str] = Field(
        default_factory=list, description="Names of the tables this pipeline writes."
    )


class DataContract(DomainModel):
    """A governance agreement guaranteeing the shape of a set of columns."""

    id: str
    name: str
    owner: str | None = None
    criticality: Criticality = Criticality.TIER_1
    consumers: list[str] = Field(default_factory=list)
    guarantees: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    sla: str | None = None


# --------------------------------------------------------------------------- #
# Aggregate
# --------------------------------------------------------------------------- #


class Catalog(DomainModel):
    """Everything the platform knows about the enterprise, loaded from disk.

    Instances are treated as immutable once loaded; `app.services.catalog`
    caches a single one per process.
    """

    schema_versions: dict[str, SchemaVersion] = Field(default_factory=dict)
    dashboards: list[Dashboard] = Field(default_factory=list)
    ml_models: list[MLModel] = Field(default_factory=list)
    apis: list[APIAsset] = Field(default_factory=list)
    pipelines: list[Pipeline] = Field(default_factory=list)
    contracts: list[DataContract] = Field(default_factory=list)

    # -- schema versions ---------------------------------------------------- #

    def version(self, name: str) -> SchemaVersion:
        """Return the named schema version.

        Args:
            name: Version identifier, e.g. ``"v1"``.

        Returns:
            The matching `SchemaVersion`.

        Raises:
            NotFoundError: When no version with that name has been loaded.
        """
        found = self.schema_versions.get(name) or self.schema_versions.get(name.lower())
        if found is None:
            raise NotFoundError(
                f"Schema version '{name}' is not in the catalog.",
                detail={"available": self.version_names()},
            )
        return found

    def latest_version(self) -> SchemaVersion:
        """Return the highest-numbered published schema version.

        Drafts are excluded: a draft is a proposal, not a released version.

        Raises:
            NotFoundError: When the catalog holds no schema versions at all.
        """
        names = self.published_version_names() or self.version_names()
        if not names:
            raise NotFoundError("The catalog contains no schema versions.")
        return self.schema_versions[names[-1]]

    def baseline_version(self) -> SchemaVersion:
        """Return the earliest schema version -- what is live in production.

        Later versions are *proposals*; the lineage graph is built against this
        one so that impact analysis can answer "what breaks if we move off it".

        Drafts are excluded outright. They are proposals by definition, and a
        draft whose name sorts before `v1` would otherwise become the baseline
        the entire lineage graph is built from, silently changing every impact
        score in the platform.

        Raises:
            NotFoundError: When the catalog holds no schema versions at all.
        """
        names = self.published_version_names() or self.version_names()
        if not names:
            raise NotFoundError("The catalog contains no schema versions.")
        return self.schema_versions[names[0]]

    def version_names(self) -> list[str]:
        """Return version names in natural order (``v1``, ``v2``, ``v10``)."""

        def sort_key(name: str) -> tuple[int, str]:
            digits = "".join(ch for ch in name if ch.isdigit())
            return (int(digits) if digits else 0, name)

        return sorted(self.schema_versions, key=sort_key)

    def published_version_names(self) -> list[str]:
        """Return published version names in natural order, excluding drafts."""
        return [name for name in self.version_names() if not is_draft(name)]

    # -- cross-asset queries -------------------------------------------------- #

    def owners(self) -> list[str]:
        """Return every distinct owner across schema tables and every asset."""
        owners: set[str] = set()
        for version in self.schema_versions.values():
            owners.update(t.owner for t in version.tables if t.owner)
        for asset in (
            *self.dashboards,
            *self.ml_models,
            *self.apis,
            *self.pipelines,
            *self.contracts,
        ):
            if asset.owner:
                owners.add(asset.owner)
        return sorted(owners)

    def consumers_of(self, target: str) -> list[str]:
        """Return the ids of every asset that declares a dependency on `target`.

        Args:
            target: A ``table.column`` or bare ``table`` reference. Asking about
                a bare table also matches assets that depend on its columns.

        Returns:
            Sorted, de-duplicated asset ids. KPIs are reported under their own
            id alongside the dashboard that hosts them.
        """
        matched: set[str] = set()

        for dashboard in self.dashboards:
            if any(_dependency_matches(d, target) for d in dashboard.depends_on):
                matched.add(dashboard.id)
            for kpi in dashboard.kpis:
                if any(_dependency_matches(d, target) for d in kpi.depends_on):
                    matched.add(kpi.id)
                    matched.add(dashboard.id)

        for model in self.ml_models:
            declared = [*model.depends_on, *(f.source for f in model.features)]
            if any(_dependency_matches(d, target) for d in declared):
                matched.add(model.id)

        for api in self.apis:
            if any(_dependency_matches(d, target) for d in api.all_dependencies):
                matched.add(api.id)

        for pipeline in self.pipelines:
            if any(_dependency_matches(d, target) for d in pipeline.depends_on):
                matched.add(pipeline.id)

        for contract in self.contracts:
            if any(_dependency_matches(d, target) for d in contract.depends_on):
                matched.add(contract.id)

        return sorted(matched)

    def asset_counts(self) -> dict[str, int]:
        """Return the number of loaded assets per type, for health payloads."""
        return {
            "schema_versions": len(self.schema_versions),
            "dashboards": len(self.dashboards),
            "kpis": sum(len(d.kpis) for d in self.dashboards),
            "ml_models": len(self.ml_models),
            "apis": len(self.apis),
            "pipelines": len(self.pipelines),
            "contracts": len(self.contracts),
        }
