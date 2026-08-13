"""Executive dashboard routes (CONTRACTS.md §2.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends

from app.adapters.cache.base import CacheStore
from app.adapters.graph.base import GraphStore
from app.api.deps import (
    DependencyUnavailableError,
    get_cache_store_dep,
    get_catalog_dep,
    get_db,
    get_graph_store_dep,
)
from app.domain.catalog import Catalog
from app.schemas.dashboard import DashboardSummary

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get(
    "/summary",
    response_model=DashboardSummary,
    summary="Aggregate KPIs, risk distribution and 30-day trends",
)
def summary(
    session: "Session" = Depends(get_db),
    catalog: Catalog = Depends(get_catalog_dep),
    store: GraphStore = Depends(get_graph_store_dep),
    cache: CacheStore = Depends(get_cache_store_dep),
) -> DashboardSummary:
    """Return everything the landing page renders in one round trip.

    Args:
        session: Database session used for change/deployment aggregates.
        catalog: Loaded enterprise metadata.
        store: Populated lineage graph, used for the asset census.
        cache: Read-through cache for the assembled payload.

    Returns:
        The dashboard payload described in CONTRACTS.md §2.2.

    Raises:
        DependencyUnavailableError: When the dashboard service has not landed.
    """
    try:
        from app.services.dashboard_service import DashboardService
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The dashboard service is not available.",
            detail={"module": "app.services.dashboard_service"},
        ) from exc

    payload = DashboardService(session, catalog, store, cache).summary()
    return DashboardSummary.model_validate(payload)
