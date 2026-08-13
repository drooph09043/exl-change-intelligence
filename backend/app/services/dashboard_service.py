"""Executive dashboard aggregation (CONTRACTS.md §2.2, BUILD_SPEC.md §5).

Two different kinds of number appear side by side in the response this
service builds, and they are computed very differently on purpose:

* The scalar KPIs and `recent_changes` are read straight out of the database
  through `ChangeReportRepository` / `DeploymentRepository` -- they reflect
  whatever has actually happened in this process's lifetime, which is close
  to nothing on a freshly cloned demo.
* `trends` are five 30-day chart series that a landing page needs to look
  alive even on day one. They are generated from `random.Random(_TREND_SEED)`
  -- **never** the module-level `random` functions, which share the
  interpreter-wide global state -- so the exact same 30 points come back on
  every call within a given day, on every restart, in every process. Reusing
  the global RNG here would make the chart redraw with different noise on
  every page refresh, which reads as broken rather than "live".
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.adapters.cache.base import CacheStore
from app.adapters.cache.null_store import NullCacheStore
from app.adapters.graph.base import GraphStore
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.repositories import ChangeReportRepository, DeploymentRepository
from app.db.session import utcnow
from app.domain.catalog import Catalog

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

__all__ = ["DashboardService"]

#: Fixed seed for the trend generator. Never reuse the global `random` module
#: for this -- see the module docstring.
_TREND_SEED = 481_516
_TREND_DAYS = 30
_RECENT_CHANGES_LIMIT = 8
_CACHE_KEY = "dashboard:summary:v1"


class DashboardService:
    """Assemble the single payload the landing page renders."""

    def __init__(
        self,
        session: "Session",
        catalog: Catalog,
        store: GraphStore,
        cache: CacheStore | None = None,
    ) -> None:
        """Bind the service to one request's dependencies.

        Args:
            session: Open database session used for change/deployment
                aggregates.
            catalog: Loaded enterprise metadata (unused directly today, kept
                for parity with the pinned constructor signature and future
                catalog-derived KPIs).
            store: Populated lineage graph, used for the asset census.
            cache: Read-through cache for the assembled payload. Defaults to
                a no-op store.
        """
        self._session = session
        self._catalog = catalog
        self._store = store
        self._cache = cache or NullCacheStore()

    # -- public API --------------------------------------------------------- #

    def summary(self) -> dict[str, Any]:
        """Return the dashboard payload, exactly the keys in CONTRACTS.md §2.2.

        Cached whole: every field is either a 30-day-in-the-past DB aggregate
        or a deterministic-per-day synthetic trend, so a short TTL only ever
        serves a slightly stale, never a wrong, number.
        """
        cached = self._cache.get(_CACHE_KEY)
        if cached is not None:
            return json.loads(cached)

        payload = self._build_summary()
        self._cache.set(
            _CACHE_KEY, json.dumps(payload, default=str), ttl_seconds=get_settings().cache_ttl_seconds
        )
        return payload

    def _build_summary(self) -> dict[str, Any]:
        """Compute the dashboard payload from the database and graph store."""
        change_repo = ChangeReportRepository(self._session)
        deploy_repo = DeploymentRepository(self._session)

        assets_by_type = self._assets_by_type()
        assets_monitored = sum(assets_by_type.values())

        successful, failed = deploy_repo.outcome_counts(days=30)
        total_deployments = successful + failed
        average_risk = change_repo.average_risk_score(days=30)

        trust_score = round(max(0.0, min(100.0, 100.0 - (average_risk or 0.0))), 1)
        deployment_confidence = (
            round((successful / total_deployments) * 100, 1) if total_deployments else 100.0
        )

        payload: dict[str, Any] = {
            "trust_score": trust_score,
            "deployment_confidence": deployment_confidence,
            "assets_monitored": assets_monitored,
            "assets_by_type": assets_by_type,
            "changes_last_30_days": change_repo.count_since(30),
            "failed_deployments": failed,
            "successful_deployments": successful,
            "open_high_risk_changes": change_repo.count_open_high_risk(),
            "risk_distribution": change_repo.risk_distribution(),
            "recent_changes": change_repo.list_summaries(limit=_RECENT_CHANGES_LIMIT),
            "trends": self._trends(),
        }
        logger.debug(
            "dashboard_summary_built",
            extra={"assets_monitored": assets_monitored, "trust_score": trust_score},
        )
        return payload

    # -- asset census ---------------------------------------------------------- #

    def _assets_by_type(self) -> dict[str, int]:
        """Return node counts keyed by `AssetType` value, from the graph store."""
        counts: dict[str, int] = {}
        try:
            nodes = self._store.list_nodes()
        except Exception as exc:  # noqa: BLE001 - the census must never 500
            logger.warning("dashboard_asset_census_failed", extra={"error": str(exc)})
            return counts
        for node in nodes:
            key = str(getattr(node.asset_type, "value", node.asset_type))
            counts[key] = counts.get(key, 0) + 1
        return counts

    # -- trend generation ------------------------------------------------------ #

    def _trends(self) -> dict[str, Any]:
        """Build the five 30-day series, deterministic within a calendar day."""
        rng = random.Random(_TREND_SEED)
        today = utcnow().date()
        dates = [today - timedelta(days=offset) for offset in range(_TREND_DAYS - 1, -1, -1)]

        trust_score = self._wander(rng, dates, start=88.0, drift=-0.05, noise=2.4, low=55.0, high=98.0)
        risk = self._wander(rng, dates, start=27.0, drift=0.10, noise=3.8, low=5.0, high=78.0)
        revenue = self._wander(
            rng, dates, start=182_000.0, drift=380.0, noise=9_500.0, low=90_000.0, high=270_000.0,
            weekend_dip=0.22,
        )
        orders = self._wander(
            rng, dates, start=410.0, drift=0.7, noise=32.0, low=160.0, high=650.0, weekend_dip=0.28
        )

        return {
            "trust_score": [
                {"date": d.isoformat(), "value": round(v, 1)} for d, v in zip(dates, trust_score)
            ],
            "risk": [{"date": d.isoformat(), "value": round(v, 1)} for d, v in zip(dates, risk)],
            "deployments": self._deployment_trend(rng, dates),
            "revenue": [
                {"date": d.isoformat(), "value": round(v, 2)} for d, v in zip(dates, revenue)
            ],
            "orders": [{"date": d.isoformat(), "value": round(v, 0)} for d, v in zip(dates, orders)],
        }

    @staticmethod
    def _wander(
        rng: random.Random,
        dates: list[date],
        *,
        start: float,
        drift: float,
        noise: float,
        low: float,
        high: float,
        weekend_dip: float = 0.0,
    ) -> list[float]:
        """Random-walk a value across `dates`: gentle drift plus Gaussian noise.

        Args:
            rng: A seeded `random.Random` instance, never the global module.
            dates: The 30 calendar dates the series covers, oldest first.
            start: Value on the first date.
            drift: Average per-day change, applied before noise.
            noise: Standard deviation of the per-day Gaussian jitter.
            low: Hard floor the walk is clamped to.
            high: Hard ceiling the walk is clamped to.
            weekend_dip: Fractional reduction applied on Saturdays/Sundays, for
                series with real-world weekly seasonality (orders, revenue).

        Returns:
            One float per date, clamped to `[low, high]`.
        """
        values: list[float] = []
        current = start
        for day in dates:
            current += drift + rng.gauss(0.0, noise)
            observed = current * (1.0 - weekend_dip) if day.weekday() >= 5 else current
            values.append(max(low, min(high, observed)))
        return values

    @staticmethod
    def _deployment_trend(rng: random.Random, dates: list[date]) -> list[dict[str, Any]]:
        """Generate a realistic daily success/failure deployment count."""
        points: list[dict[str, Any]] = []
        for day in dates:
            base = 1.4 if day.weekday() >= 5 else 3.2
            success = max(0, round(rng.gauss(base, 1.3)))
            failed = max(0, round(rng.gauss(base * 0.16, 0.6)))
            points.append({"date": day.isoformat(), "success": success, "failed": failed})
        return points
