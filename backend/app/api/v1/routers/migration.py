"""Migration-plan routes (CONTRACTS.md §2.6)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends

from app.adapters.graph.base import GraphStore
from app.api.deps import DependencyUnavailableError, get_catalog_dep, get_db, get_graph_store_dep
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.models import MigrationPlan
from app.engines.diff_engine import SchemaDiffEngine
from app.schemas.report import PlanGenerateRequest

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/migration", tags=["migration"])


def _generate(payload: PlanGenerateRequest, catalog: Catalog, store: GraphStore) -> MigrationPlan:
    """Diff, score impact and generate the migration plan for a version pair."""
    from app.engines.impact_engine import ImpactEngine
    from app.engines.migration_generator import MigrationGenerator

    diff = SchemaDiffEngine().diff(
        catalog.version(payload.from_version), catalog.version(payload.to_version)
    )
    impacted = ImpactEngine(store, catalog).analyse(diff)
    return MigrationGenerator().generate(diff, impacted, catalog)


@router.post(
    "/generate",
    response_model=MigrationPlan,
    summary="Generate a zero-downtime migration plan for a version pair",
)
def generate(
    payload: PlanGenerateRequest,
    catalog: Catalog = Depends(get_catalog_dep),
    store: GraphStore = Depends(get_graph_store_dep),
) -> MigrationPlan:
    """Produce a deterministic expand/migrate/contract plan.

    Raises:
        NotFoundError: When either version is absent from the catalog.
        DependencyUnavailableError: When the migration engine has not landed.
    """
    try:
        return _generate(payload, catalog, store)
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The migration generator is not available.",
            detail={"module": "app.engines.migration_generator"},
        ) from exc


@router.get(
    "/{report_id}",
    response_model=MigrationPlan,
    summary="Fetch the migration plan embedded in a persisted change report",
)
def get_migration_plan(report_id: str, session: "Session" = Depends(get_db)) -> MigrationPlan:
    """Return the migration plan of a previously analysed report.

    Raises:
        NotFoundError: When the report, or its migration plan, is missing.
        DependencyUnavailableError: When the persistence layer has not landed.
    """
    try:
        from app.db.repositories import ChangeReportRepository
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.repositories"},
        ) from exc
    report = ChangeReportRepository(session).get(report_id)
    if report is None:
        raise NotFoundError(
            f"Change report '{report_id}' was not found.", detail={"report_id": report_id}
        )
    if report.migration_plan is None:
        raise NotFoundError(f"Change report '{report_id}' has no migration plan.")
    return report.migration_plan
