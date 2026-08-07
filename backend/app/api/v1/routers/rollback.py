"""Rollback-plan routes (CONTRACTS.md §2.6)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends

from app.adapters.graph.base import GraphStore
from app.api.deps import DependencyUnavailableError, get_catalog_dep, get_db, get_graph_store_dep
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.models import RollbackPlan
from app.engines.diff_engine import SchemaDiffEngine
from app.schemas.report import PlanGenerateRequest

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/rollback", tags=["rollback"])


def _generate(payload: PlanGenerateRequest, catalog: Catalog, store: GraphStore) -> RollbackPlan:
    """Diff, plan the migration and derive its rollback for a version pair."""
    from app.engines.impact_engine import ImpactEngine
    from app.engines.migration_generator import MigrationGenerator
    from app.engines.rollback_generator import RollbackGenerator

    diff = SchemaDiffEngine().diff(
        catalog.version(payload.from_version), catalog.version(payload.to_version)
    )
    impacted = ImpactEngine(store, catalog).analyse(diff)
    migration = MigrationGenerator().generate(diff, impacted, catalog)
    return RollbackGenerator().generate(diff, migration)


@router.post(
    "/generate",
    response_model=RollbackPlan,
    summary="Generate the rollback plan for a version pair",
)
def generate(
    payload: PlanGenerateRequest,
    catalog: Catalog = Depends(get_catalog_dep),
    store: GraphStore = Depends(get_graph_store_dep),
) -> RollbackPlan:
    """Produce the inverse of the migration plan.

    Raises:
        NotFoundError: When either version is absent from the catalog.
        DependencyUnavailableError: When the migration or rollback generator has
            not landed.
    """
    try:
        return _generate(payload, catalog, store)
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The rollback generator is not available.",
            detail={"module": "app.engines.rollback_generator"},
        ) from exc


@router.get(
    "/{report_id}",
    response_model=RollbackPlan,
    summary="Fetch the rollback plan embedded in a persisted change report",
)
def get_rollback_plan(report_id: str, session: "Session" = Depends(get_db)) -> RollbackPlan:
    """Return the rollback plan of a previously analysed report.

    Raises:
        NotFoundError: When the report, or its rollback plan, is missing.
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
    if report.rollback_plan is None:
        raise NotFoundError(f"Change report '{report_id}' has no rollback plan.")
    return report.rollback_plan
