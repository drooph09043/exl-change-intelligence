"""Demo data seeding (CONTRACTS.md §2.1, BUILD_SPEC.md §5).

Populates a freshly created database with the three demo accounts and roughly
a month of plausible operating history, so the platform is demoable the
instant it boots rather than showing an empty dashboard until someone
manually creates a change report. Everything here is generated from
`random.Random(_SEED)` -- never the global RNG -- so re-running the seed with
`force=True` reproduces the same storyline instead of a new random one.

Idempotency is the whole point of the `force` flag: this module is called
from `app.services.bootstrap.bootstrap_platform` on every process start, so a
plain `seed_demo_data()` must be a safe no-op once the demo users already
exist, and only `seed_demo_data(force=True)` wipes and rebuilds the history.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.core.logging import get_logger
from app.core.security import hash_password
from app.db.models import AuditLogRecord, DeploymentRecord, NotificationRecord, User
from app.db.repositories import (
    AuditRepository,
    DeploymentRepository,
    NotificationRepository,
    UserRepository,
    new_id,
)
from app.db.session import session_scope, to_iso, utcnow
from app.domain.enums import DeploymentDecision, DeploymentStatus, NotificationChannel, UserRole
from app.services.notification_service import render_notification_payload

logger = get_logger(__name__)

__all__ = ["seed_demo_data"]

#: Fixed seed so the generated history reads the same on every fresh install.
_SEED = 990_133
_HISTORY_DAYS = 30

_DEMO_USERS: tuple[dict[str, str], ...] = (
    {
        "username": "admin",
        "password": "admin123",
        "role": UserRole.ADMIN.value,
        "full_name": "Priya Rao",
        "email": "admin@retailx.com",
        "avatar_color": "#0B3D91",
    },
    {
        "username": "engineer",
        "password": "engineer123",
        "role": UserRole.DATA_ENGINEER.value,
        "full_name": "Sam Okafor",
        "email": "engineer@retailx.com",
        "avatar_color": "#00A3E0",
    },
    {
        "username": "analyst",
        "password": "analyst123",
        "role": UserRole.ANALYST.value,
        "full_name": "Riley Chen",
        "email": "analyst@retailx.com",
        "avatar_color": "#10B981",
    },
)

#: (title, from_version, to_version, owning team email) pool the generator
#: samples from -- realistic RetailX schema-change titles, not "Change #N".
_CHANGE_TITLES: tuple[tuple[str, str, str, str], ...] = (
    ("Widen payments.amount to DECIMAL(12,4)", "v1", "v2", "payments-eng@retailx.com"),
    ("Add products.sustainability_score", "v1", "v2", "catalog-eng@retailx.com"),
    ("Rename customers.age to birth_date", "v1", "v2", "data-platform@retailx.com"),
    ("Add the customer_segments table", "v1", "v2", "data-platform@retailx.com"),
    ("Enforce NOT NULL on reviews.rating", "v1", "v2", "cx-eng@retailx.com"),
    ("Retarget products.supplier_id foreign key", "v1", "v2", "supply-chain@retailx.com"),
    ("Rename orders.total_amount to order_total", "v1", "v2", "orders-eng@retailx.com"),
    ("Backfill missing shipment carrier codes", "v1", "v1", "logistics@retailx.com"),
    ("Add employees.termination_date index", "v1", "v1", "hr-systems@retailx.com"),
    ("Tighten marketing.campaign_id uniqueness", "v1", "v1", "marketing-eng@retailx.com"),
)

#: (status, weight, decision) -- the realistic success/failure mix.
_OUTCOME_WEIGHTS: tuple[tuple[DeploymentStatus, int, DeploymentDecision], ...] = (
    (DeploymentStatus.DEPLOYED, 62, DeploymentDecision.APPROVED),
    (DeploymentStatus.DEPLOYED, 8, DeploymentDecision.APPROVED_WITH_CONDITIONS),
    (DeploymentStatus.FAILED, 10, DeploymentDecision.APPROVED_WITH_CONDITIONS),
    (DeploymentStatus.ROLLED_BACK, 6, DeploymentDecision.APPROVED_WITH_CONDITIONS),
    (DeploymentStatus.REJECTED, 9, DeploymentDecision.REJECTED),
    (DeploymentStatus.AWAITING_APPROVAL, 5, DeploymentDecision.REQUIRES_APPROVAL),
)

_SIMULATION_STEP_NAMES: tuple[str, ...] = (
    "Preflight checks",
    "Schema validation",
    "Lineage impact check",
    "Data contract check",
    "Dependency smoke test",
    "Deployment gate decision",
)


def seed_demo_data(*, force: bool = False) -> dict[str, int]:
    """Seed demo users and ~30 days of deployment history.

    Args:
        force: When True, wipe the users/deployments/notifications/audit
            tables this seed owns and rebuild the whole storyline. When
            False (the default), a database that already has the demo
            admin user is left untouched.

    Returns:
        ``{"users": int, "deployments": int, "notifications": int,
        "audit_entries": int, "seeded": 0|1}`` -- `seeded` is 0 when the call
        was a no-op because the data already existed.
    """
    with session_scope() as session:
        user_repo = UserRepository(session)
        already_seeded = user_repo.get_by_username("admin") is not None

        if already_seeded and not force:
            logger.info("demo_data_already_seeded")
            return {
                "users": user_repo.count(),
                "deployments": DeploymentRepository(session).count(),
                "notifications": NotificationRepository(session).count(),
                "audit_entries": AuditRepository(session).count(),
                "seeded": 0,
            }

        if already_seeded:
            _wipe_seeded_tables(session)

        rng = random.Random(_SEED)
        counts = {"users": 0, "deployments": 0, "notifications": 0, "audit_entries": 0}

        _seed_users(session, counts)
        _seed_history(session, rng, counts)

    counts["seeded"] = 1
    logger.info("demo_data_seeded", extra=counts)
    return counts


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #


def _seed_users(session: Any, counts: dict[str, int]) -> None:
    """Create the three demo accounts with their pinned credentials."""
    repo = UserRepository(session)
    for spec in _DEMO_USERS:
        repo.create(
            username=spec["username"],
            email=spec["email"],
            full_name=spec["full_name"],
            hashed_password=hash_password(spec["password"]),
            role=spec["role"],
            avatar_color=spec["avatar_color"],
        )
        counts["users"] += 1


# --------------------------------------------------------------------------- #
# Deployment / audit / notification history
# --------------------------------------------------------------------------- #


def _seed_history(session: Any, rng: random.Random, counts: dict[str, int]) -> None:
    """Generate ~30 days of deployments with matching audit and notification rows."""
    deploy_repo = DeploymentRepository(session)
    audit_repo = AuditRepository(session)
    notify_repo = NotificationRepository(session)

    actors = [u["username"] for u in _DEMO_USERS if u["role"] != UserRole.ANALYST.value]
    today = utcnow().date()

    for day_offset in range(_HISTORY_DAYS - 1, -1, -1):
        day = today - timedelta(days=day_offset)
        # Weekends see less deployment traffic, like any real engineering org.
        deployments_today = rng.choices([0, 1, 2, 3], weights=[35, 40, 20, 5] if day.weekday() < 5 else [70, 25, 5, 0])[0]

        for _ in range(deployments_today):
            _seed_one_deployment(
                session,
                rng,
                day=day,
                actors=actors,
                deploy_repo=deploy_repo,
                audit_repo=audit_repo,
                notify_repo=notify_repo,
                counts=counts,
            )


def _seed_one_deployment(
    session: Any,
    rng: random.Random,
    *,
    day: date,
    actors: list[str],
    deploy_repo: DeploymentRepository,
    audit_repo: AuditRepository,
    notify_repo: NotificationRepository,
    counts: dict[str, int],
) -> None:
    """Create one historical deployment plus its audit trail and notification."""
    title, from_version, to_version, owner = rng.choice(_CHANGE_TITLES)
    status, decision = _weighted_outcome(rng)

    requested_by = rng.choice(actors)
    created_at = datetime(
        day.year,
        day.month,
        day.day,
        hour=rng.randint(7, 18),
        minute=rng.randint(0, 59),
        second=rng.randint(0, 59),
        tzinfo=timezone.utc,
    )

    decided_by: str | None = None
    decided_at = None
    if status is not DeploymentStatus.AWAITING_APPROVAL:
        decided_by = "admin" if status is DeploymentStatus.REJECTED else rng.choice(actors)
        decided_at = created_at + timedelta(minutes=rng.randint(5, 240))

    confidence = _confidence_for(rng, status)
    report_id = new_id("chg")

    simulation_log = _synthetic_simulation_log(rng, created_at, status, title)

    deployment = deploy_repo.create(
        report_id=report_id,
        decision=decision,
        status=status,
        confidence=confidence,
        actor=requested_by,
        decided_by=decided_by,
        comment=_comment_for(status, title),
        simulation_log=simulation_log,
        created_at=created_at,
        decided_at=decided_at,
    )
    counts["deployments"] += 1

    audit_repo.record(
        actor=requested_by,
        action="deployment.simulate",
        resource_type="deployment",
        resource_id=deployment["id"],
        detail=f"Simulated deployment of '{title}' ({from_version} -> {to_version}).",
        ip_address=_synthetic_ip(rng),
        created_at=created_at,
    )
    counts["audit_entries"] += 1

    if decided_by is not None:
        action = "deployment.reject" if status is DeploymentStatus.REJECTED else "deployment.approve"
        audit_repo.record(
            actor=decided_by,
            action=action,
            resource_type="deployment",
            resource_id=deployment["id"],
            detail=_comment_for(status, title),
            ip_address=_synthetic_ip(rng),
            created_at=decided_at,
        )
        counts["audit_entries"] += 1

    subject, body = _notification_content(status, title, from_version, to_version)
    rendered = render_notification_payload(
        NotificationChannel.SLACK, recipient=owner, subject=subject, body=body
    )
    notify_repo.create(
        channel=NotificationChannel.SLACK.value,
        recipient=owner,
        subject=subject,
        body=rendered,
        status="sent",
        report_id=report_id,
        sent_at=decided_at or created_at,
    )
    counts["notifications"] += 1


def _weighted_outcome(rng: random.Random) -> tuple[DeploymentStatus, DeploymentDecision]:
    """Sample a (status, decision) pair from the realistic outcome mix."""
    statuses = [row[0] for row in _OUTCOME_WEIGHTS]
    weights = [row[1] for row in _OUTCOME_WEIGHTS]
    decisions = {row[0]: row[2] for row in _OUTCOME_WEIGHTS}
    status = rng.choices(statuses, weights=weights)[0]
    return status, decisions[status]


def _confidence_for(rng: random.Random, status: DeploymentStatus) -> float:
    """Pick a plausible gate confidence for the given outcome."""
    ranges: dict[DeploymentStatus, tuple[float, float]] = {
        DeploymentStatus.DEPLOYED: (72.0, 97.0),
        DeploymentStatus.FAILED: (45.0, 70.0),
        DeploymentStatus.ROLLED_BACK: (40.0, 65.0),
        DeploymentStatus.REJECTED: (5.0, 35.0),
        DeploymentStatus.AWAITING_APPROVAL: (45.0, 72.0),
    }
    low, high = ranges.get(status, (50.0, 80.0))
    return round(rng.uniform(low, high), 1)


def _comment_for(status: DeploymentStatus, title: str) -> str:
    """A short, human comment attached to the decision."""
    return {
        DeploymentStatus.DEPLOYED: f"Shipped '{title}' without incident.",
        DeploymentStatus.FAILED: f"'{title}' deployed but failed post-deploy validation.",
        DeploymentStatus.ROLLED_BACK: f"'{title}' was rolled back after a downstream regression.",
        DeploymentStatus.REJECTED: f"Rejected '{title}': risk score exceeded the approval threshold.",
        DeploymentStatus.AWAITING_APPROVAL: f"'{title}' is awaiting a tier-1 owner's sign-off.",
    }.get(status, title)


def _notification_content(
    status: DeploymentStatus, title: str, from_version: str, to_version: str
) -> tuple[str, str]:
    """Build a (subject, body) pair describing the deployment outcome."""
    subject = f"[{status.value.replace('_', ' ').title()}] {title}"
    body = (
        f"Schema change '{title}' ({from_version} -> {to_version}) is now "
        f"*{status.value.replace('_', ' ')}*. {_comment_for(status, title)}"
    )
    return subject, body


def _synthetic_simulation_log(
    rng: random.Random, created_at: datetime, status: DeploymentStatus, title: str
) -> list[dict[str, Any]]:
    """Build a short, plausible dry-run console log for a historical deployment."""
    final_status = "failed" if status is DeploymentStatus.REJECTED else "passed"
    log: list[dict[str, Any]] = []
    for index, name in enumerate(_SIMULATION_STEP_NAMES):
        step_status = final_status if index == len(_SIMULATION_STEP_NAMES) - 1 else (
            "warning" if rng.random() < 0.12 else "passed"
        )
        log.append(
            {
                "step": name,
                "status": step_status,
                "message": f"{name} for '{title}' completed.",
                "timestamp": to_iso(created_at + timedelta(seconds=index * 2)),
            }
        )
    return log


def _synthetic_ip(rng: random.Random) -> str:
    """A private-range IP, plausible as an internal CI runner's address."""
    return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def _wipe_seeded_tables(session: Any) -> None:
    """Remove every row this seed owns, so `force=True` starts from empty.

    Leaves `change_reports` and the chat tables untouched -- those belong to
    other flows (the pipeline's baseline report, the chat agent) and are not
    this module's data to discard.
    """
    session.query(NotificationRecord).delete()
    session.query(AuditLogRecord).delete()
    session.query(DeploymentRecord).delete()
    session.query(User).delete()
    session.commit()
