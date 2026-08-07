"""Startup wiring: bring the platform from a cold process to a demo-ready state.

Called once from the FastAPI lifespan. Each stage is independently guarded so a
partial environment still yields a running application: a machine with no
database driver, no seeded demo data or an incomplete catalog should degrade to
reduced functionality rather than a failed boot. The returned report says
exactly what happened, and `/health` surfaces it.

The stages are ordered by dependency:

    1. schema/database tables exist
    2. metadata catalog is loaded from disk
    3. lineage graph is materialised from the catalog
    4. demo users and historical activity are seeded
    5. a baseline change report exists so the dashboard is not empty
"""

from __future__ import annotations

import time
from typing import Any, Callable

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Set once a successful bootstrap has run, so repeated calls are cheap.
_bootstrapped: bool = False


def _stage(report: dict[str, Any], name: str, fn: Callable[[], Any]) -> Any:
    """Run one bootstrap stage, recording success or failure.

    A stage that raises is logged with its traceback and recorded as failed;
    the bootstrap continues to the next stage regardless, because a degraded
    platform is more useful than one that will not start.

    Args:
        report: Mutable report dict to record the outcome into.
        name: Stage name used in the report and logs.
        fn: Zero-argument callable performing the stage.

    Returns:
        Whatever `fn` returned, or None when it failed.
    """
    started = time.perf_counter()
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001 - deliberate: no stage may abort boot
        duration_ms = int((time.perf_counter() - started) * 1000)
        logger.exception("Bootstrap stage '%s' failed after %dms", name, duration_ms)
        report["stages"][name] = {
            "status": "failed",
            "duration_ms": duration_ms,
            "error": f"{type(exc).__name__}: {exc}",
        }
        report["degraded"] = True
        return None

    duration_ms = int((time.perf_counter() - started) * 1000)
    report["stages"][name] = {
        "status": "ok",
        "duration_ms": duration_ms,
        "detail": result if isinstance(result, (dict, int, str)) else None,
    }
    return result


# --------------------------------------------------------------------------- #
# Stages
# --------------------------------------------------------------------------- #


def _init_database() -> dict[str, Any]:
    """Create database tables if they do not exist."""
    from app.db.session import init_db

    init_db()
    return {"initialised": True}


def _load_catalog(force: bool) -> dict[str, int]:
    """Load the metadata catalog from disk."""
    from app.services.catalog import get_catalog

    catalog = get_catalog(refresh=force)
    return catalog.asset_counts()


def _build_graph() -> dict[str, int]:
    """Materialise the lineage graph into the configured graph store."""
    from app.adapters.graph.factory import get_graph_store
    from app.services.catalog import get_catalog
    from app.services.graph_builder import populate_graph_store

    return populate_graph_store(get_graph_store(), get_catalog())


def _seed_demo(force: bool) -> dict[str, int]:
    """Seed demo users and historical deployment activity."""
    from app.db.seed.demo_seed import seed_demo_data

    return seed_demo_data(force=force)


def _seed_baseline_report(force: bool) -> dict[str, Any]:
    """Ensure at least one change report exists for the dashboard to show.

    Runs the real analysis pipeline against the demo v1 -> v2 change so the
    landing experience is populated with genuine output rather than fixtures.
    """
    from app.db.repositories import ChangeReportRepository
    from app.db.session import session_scope

    settings = get_settings()
    baseline_title = "RetailX customer schema modernisation (v1 -> v2)"

    with session_scope() as session:
        repo = ChangeReportRepository(session)
        existing = repo.list_summaries(limit=1)
        if existing and not force:
            return {"created": False, "reason": "reports already present"}

    from app.agents.orchestrator import build_pipeline

    report = build_pipeline().run(
        "v1",
        "v2",
        title=baseline_title,
        author="platform@retailx.com",
    )

    with session_scope() as session:
        ChangeReportRepository(session).save(
            report, author="platform@retailx.com", status="analyzed"
        )

    return {
        "created": True,
        "report_id": report.report_id,
        "risk_score": report.risk.score,
        "risk_level": report.risk.level.value,
        "impacted_assets": len(report.impacted_assets),
        "llm_provider": settings.llm_provider,
    }


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def bootstrap_platform(*, force: bool = False) -> dict[str, Any]:
    """Prepare the platform for serving requests.

    Safe to call more than once: without `force` a completed bootstrap returns
    immediately, and every individual stage is itself idempotent.

    Args:
        force: Re-run every stage, refreshing the catalog and re-seeding demo
            data even if it is already present.

    Returns:
        A report of the form::

            {
              "bootstrapped": bool,
              "degraded": bool,
              "duration_ms": int,
              "stages": {name: {"status", "duration_ms", "detail"|"error"}},
            }

        `degraded` is True when any stage failed, in which case the application
        still starts but some capability is unavailable.
    """
    global _bootstrapped

    if _bootstrapped and not force:
        return {"bootstrapped": True, "degraded": False, "skipped": True, "stages": {}}

    settings = get_settings()
    started = time.perf_counter()
    report: dict[str, Any] = {"bootstrapped": False, "degraded": False, "stages": {}}

    logger.info(
        "Bootstrapping %s v%s (env=%s, graph=%s, llm=%s, db=%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
        settings.graph_backend,
        settings.llm_provider,
        settings.database_url.split("://", 1)[0],
    )

    _stage(report, "database", _init_database)
    _stage(report, "catalog", lambda: _load_catalog(force))
    _stage(report, "lineage_graph", _build_graph)
    _stage(report, "demo_data", lambda: _seed_demo(force))
    _stage(report, "baseline_report", lambda: _seed_baseline_report(force))

    report["duration_ms"] = int((time.perf_counter() - started) * 1000)
    report["bootstrapped"] = not report["degraded"]
    _bootstrapped = True

    if report["degraded"]:
        failed = [
            name
            for name, outcome in report["stages"].items()
            if outcome.get("status") == "failed"
        ]
        logger.warning(
            "Bootstrap completed in %dms with %d failed stage(s): %s. "
            "The application is running in a degraded state.",
            report["duration_ms"],
            len(failed),
            ", ".join(failed),
        )
    else:
        logger.info("Bootstrap completed successfully in %dms", report["duration_ms"])

    return report


def reset_bootstrap_state() -> None:
    """Forget that bootstrap has run. Used by tests and the re-seed endpoint."""
    global _bootstrapped
    _bootstrapped = False
