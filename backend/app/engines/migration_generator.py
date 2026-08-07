"""Deterministic expand / migrate / contract migration planning.

The diff engine says *what* changed and the impact engine says *who breaks*.
This engine says *how to ship it without an outage*, and it does so without a
model in the loop: the same diff always yields byte-identical SQL, which is what
makes the plan reviewable in a pull request and replayable in CI.

The pattern
-----------
Every destructive change is decomposed into three phases:

``expand``
    Purely additive, instantly reversible work. New columns arrive nullable, new
    constraints arrive ``NOT VALID``, new indexes are built ``CONCURRENTLY``.
    After the expand phase both the old and the new shape are valid, so a deploy
    can be rolled back by doing nothing.
``migrate``
    Data movement and consumer migration. Backfills run in bounded batches so
    they never hold a long transaction or a table-wide lock, dual-write triggers
    keep the two shapes in sync, and a compatibility view keeps legacy readers
    alive under the *old* column names.
``contract``
    The irreversible cleanup -- dropping the old column or table -- which is
    deliberately gated behind ``settings.default_deprecation_window_days`` so
    that consumers have a deadline rather than a surprise.

Rename direction
----------------
`SchemaDiffEngine` reports a rename under its **new** name and carries the old
name in ``change.old_value`` (``customers.birth_date`` with
``old_value="age"``). Every statement below therefore has to pick the right one
per position: ``ADD COLUMN birth_date``, backfill ``FROM ... age``, ``DROP
COLUMN age``. Getting that backwards produces SQL that looks plausible and
destroys the wrong column, so `_renamed_from` is the single place the mapping is
resolved and `tests/test_migration_generator.py` asserts each position.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import ChangeType, NotificationChannel
from app.domain.models import (
    ColumnDefinition,
    ImpactedAsset,
    MigrationPlan,
    MigrationStep,
    OwnerNotification,
    SchemaChange,
    SchemaDiff,
    SchemaVersion,
)

logger = get_logger(__name__)

# --------------------------------------------------------------------------- #
# Phases
# --------------------------------------------------------------------------- #

PHASE_EXPAND = "expand"
PHASE_MIGRATE = "migrate"
PHASE_CONTRACT = "contract"

#: Phases are emitted in this order, which is what guarantees the global
#: invariant "add before backfill before drop" without any per-step sequencing.
PHASE_ORDER: tuple[str, str, str] = (PHASE_EXPAND, PHASE_MIGRATE, PHASE_CONTRACT)

#: Within a phase, changes are planned in this order so that structural work
#: (new tables, new columns) precedes anything that depends on it and
#: destructive work is planned last.
_CHANGE_ORDER_RANK: dict[ChangeType, int] = {
    ChangeType.TABLE_ADDED: 0,
    ChangeType.TABLE_RENAMED: 1,
    ChangeType.COLUMN_ADDED: 2,
    ChangeType.COLUMN_RENAMED: 3,
    ChangeType.TYPE_CHANGED: 4,
    ChangeType.NULLABILITY_CHANGED: 5,
    ChangeType.DEFAULT_CHANGED: 6,
    ChangeType.CONSTRAINT_CHANGED: 7,
    ChangeType.FOREIGN_KEY_CHANGED: 8,
    ChangeType.PRIMARY_KEY_CHANGED: 9,
    ChangeType.COLUMN_REMOVED: 10,
    ChangeType.TABLE_REMOVED: 11,
}

# --------------------------------------------------------------------------- #
# SQL helpers
# --------------------------------------------------------------------------- #

_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")

#: Loose type families, used only to decide whether a cast can be trusted. The
#: diff engine owns the authoritative severity classification.
_TYPE_FAMILIES: dict[str, set[str]] = {
    "integer": {"smallint", "int", "integer", "bigint", "serial", "bigserial"},
    "decimal": {"decimal", "numeric", "float", "double", "real", "money"},
    "string": {"char", "varchar", "text", "string", "nvarchar", "citext"},
    "temporal": {"date", "time", "timestamp", "timestamptz", "datetime"},
    "boolean": {"bool", "boolean"},
    "binary": {"blob", "bytea", "binary"},
    "structured": {"json", "jsonb", "array", "xml"},
    "uuid": {"uuid", "guid"},
}

#: Column-name stems that identify the two halves of the age/date-of-birth
#: refactor, which needs a real value transformation rather than a cast.
_AGE_TOKENS = frozenset({"age", "years", "yearsold", "ageyears"})
_BIRTH_TOKENS = frozenset(
    {"birth", "birthdate", "birthday", "dob", "dateofbirth", "born", "birthdt"}
)


def ident(name: str) -> str:
    """Render `name` as a PostgreSQL identifier, quoting it only if needed.

    Args:
        name: Raw table or column name from the catalog.

    Returns:
        A lowercase bare identifier, or a double-quoted one when the name
        contains characters that would otherwise need escaping.
    """
    cleaned = name.strip()
    lowered = cleaned.lower()
    if _SAFE_IDENT.match(lowered):
        return lowered
    return '"' + cleaned.replace('"', '""') + '"'


def literal(value: str) -> str:
    """Render `value` as a single-quoted PostgreSQL string literal."""
    return "'" + str(value).replace("'", "''") + "'"


def normalise_type(data_type: str) -> str:
    """Reduce ``DECIMAL(10,2)`` / ``VARCHAR(255)`` to the bare type token."""
    return re.split(r"[(\s]", str(data_type).strip().lower(), maxsplit=1)[0]


def type_family(data_type: str) -> str | None:
    """Return the loose family a SQL type belongs to, or None if unknown."""
    base = normalise_type(data_type)
    for family, members in _TYPE_FAMILIES.items():
        if base in members:
            return family
    return None


def _tokens(name: str) -> set[str]:
    """Split an identifier into lowercase stems plus its squashed form."""
    parts = re.split(r"[_\-\s]+", re.sub(r"(?<!^)(?=[A-Z])", "_", name))
    return {p.lower() for p in parts if p} | {name.replace("_", "").lower()}


def deprecation_deadline(window_days: int, *, today: date | None = None) -> date:
    """Return the date after which the contract phase may run."""
    base = today or datetime.now(timezone.utc).date()
    return base + timedelta(days=window_days)


# --------------------------------------------------------------------------- #
# Value transformations
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class BackfillTransform:
    """How to derive one column's value from another, in both directions.

    Both templates take a single ``{src}`` placeholder so the same expression can
    be reused verbatim in a batched ``UPDATE`` (``t.age``), a trigger body
    (``NEW.age``) and a compatibility view (``birth_date``).

    Attributes:
        forward: Expression producing the *new* column from the *old* one.
        inverse: Expression producing the *old* column from the *new* one.
        lossy: True when `inverse` cannot reproduce the original values exactly.
        note: Honest, human-readable description of the transformation.
        loss_note: What precisely is lost. Empty when `lossy` is False.
        bidirectional: True when the pair can drive a dual-write trigger.
    """

    forward: str
    inverse: str
    lossy: bool
    note: str
    loss_note: str = ""
    bidirectional: bool = True

    def forward_sql(self, src: str) -> str:
        """Return the forward expression bound to a concrete source reference."""
        return self.forward.format(src=src)

    def inverse_sql(self, src: str) -> str:
        """Return the inverse expression bound to a concrete source reference."""
        return self.inverse.format(src=src)


_AGE_TO_BIRTH_DATE = BackfillTransform(
    forward="(CURRENT_DATE - make_interval(years => {src}))::DATE",
    inverse="EXTRACT(YEAR FROM AGE(CURRENT_DATE, {src}))::INTEGER",
    lossy=True,
    note=(
        "An integer age only pins down the birth year, so the derived date of "
        "birth is an approximation anchored on today's month and day."
    ),
    loss_note=(
        "Deriving birth_date from age is lossy in both directions: the real "
        "month and day of birth were never stored, and once age is dropped the "
        "original integer can only be recomputed to year granularity (and will "
        "drift by one year for anyone whose birthday has not yet passed). "
        "Rows migrated this way must be re-collected from source, not restored."
    ),
)

_BIRTH_DATE_TO_AGE = BackfillTransform(
    forward="EXTRACT(YEAR FROM AGE(CURRENT_DATE, {src}))::INTEGER",
    inverse="(CURRENT_DATE - make_interval(years => {src}))::DATE",
    lossy=True,
    note=(
        "Age is computed from the date of birth at migration time; it is a "
        "snapshot that goes stale as soon as the row's birthday passes."
    ),
    loss_note=(
        "Collapsing a date of birth into an integer age discards the month and "
        "day permanently; the inverse can only guess a date."
    ),
)


def resolve_transform(
    old_column: str, old_type: str, new_column: str, new_type: str
) -> BackfillTransform:
    """Return the value transformation carrying `old_column` into `new_column`.

    Args:
        old_column: Name of the column as it exists in production today.
        old_type: Declared SQL type of the old column.
        new_column: Name of the replacement column.
        new_type: Declared SQL type of the new column.

    Returns:
        A `BackfillTransform` whose `lossy` flag is the honest answer to "can
        this be undone exactly?", used to set the rollback plan's data-loss risk.
    """
    old_tokens, new_tokens = _tokens(old_column), _tokens(new_column)
    old_family, new_family = type_family(old_type), type_family(new_type)

    if old_tokens & _AGE_TOKENS and new_tokens & _BIRTH_TOKENS:
        return _AGE_TO_BIRTH_DATE
    if old_tokens & _BIRTH_TOKENS and new_tokens & _AGE_TOKENS:
        return _BIRTH_DATE_TO_AGE

    old_base, new_base = normalise_type(old_type), normalise_type(new_type)
    if old_base == new_base:
        return BackfillTransform(
            forward="{src}",
            inverse="{src}",
            lossy=False,
            note="Straight value copy; the type is unchanged.",
        )

    cast = f"{{src}}::{new_type.strip().upper()}"
    back_cast = f"{{src}}::{old_type.strip().upper()}"
    if old_family and old_family == new_family:
        return BackfillTransform(
            forward=cast,
            inverse=back_cast,
            lossy=False,
            note=(
                f"Cast within the {old_family} type family "
                f"({old_type} -> {new_type}); verify the range before running."
            ),
        )

    return BackfillTransform(
        forward=cast,
        inverse=back_cast,
        lossy=True,
        note=(
            f"Cross-family cast {old_type} -> {new_type}. PostgreSQL will reject "
            f"rows it cannot convert, so run the verification query before "
            f"proceeding to the contract phase."
        ),
        loss_note=(
            f"Casting {old_type} to {new_type} is not guaranteed reversible; "
            f"values outside the target domain are lost."
        ),
        bidirectional=False,
    )


# --------------------------------------------------------------------------- #
# Internal planning state
# --------------------------------------------------------------------------- #


@dataclass
class _Draft:
    """A migration step before global ordering has been applied."""

    phase: str
    title: str
    description: str
    sql: str | None = None
    estimated_duration_minutes: int = 5
    reversible: bool = True
    validation: str | None = None


@dataclass
class _Context:
    """Everything the per-change handlers need, resolved once up front."""

    diff: SchemaDiff
    catalog: Catalog
    old_version: SchemaVersion | None
    new_version: SchemaVersion | None
    batch_size: int
    window_days: int
    deadline: date
    drafts: dict[str, list[_Draft]] = field(
        default_factory=lambda: {phase: [] for phase in PHASE_ORDER}
    )
    requires_downtime: bool = False
    lossy_notes: list[str] = field(default_factory=list)

    def add(self, draft: _Draft) -> None:
        """Record a drafted step under its phase."""
        self.drafts[draft.phase].append(draft)

    # -- schema lookups ----------------------------------------------------- #

    def column(self, table: str, column: str, *, new: bool) -> ColumnDefinition | None:
        """Return a column definition from the new or old schema version."""
        version = self.new_version if new else self.old_version
        if version is None:
            return None
        table_schema = version.table(table)
        return table_schema.column(column) if table_schema else None

    def column_type(self, table: str, column: str, *, new: bool, default: str) -> str:
        """Return a column's declared type, falling back to `default`."""
        definition = self.column(table, column, new=new)
        return definition.data_type if definition else default

    def key_column(self, table: str) -> str:
        """Return the batching key for a table.

        Prefers the declared primary key. ``ctid`` is a correct fallback for a
        batched update -- it is stable for the duration of a statement and every
        PostgreSQL table has one -- but it cannot be indexed, so callers use
        `has_primary_key` to decide whether to build a backfill index.
        """
        if self.old_version is not None:
            table_schema = self.old_version.table(table)
            if table_schema:
                key = next((c.name for c in table_schema.columns if c.primary_key), None)
                if key:
                    return key
        return "ctid"

    def has_primary_key(self, table: str) -> bool:
        """True when the batching key is a real, indexable column."""
        return self.key_column(table) != "ctid"


# --------------------------------------------------------------------------- #
# Generator
# --------------------------------------------------------------------------- #


class MigrationGenerator:
    """Turns a `SchemaDiff` into an executable, zero-downtime migration plan."""

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialise the generator.

        Args:
            settings: Settings override, primarily for tests. Supplies the
                backfill batch size and the deprecation window.
        """
        self._settings = settings or get_settings()

    # -- public API --------------------------------------------------------- #

    def generate(
        self,
        diff: SchemaDiff,
        impacted: list[ImpactedAsset],
        catalog: Catalog,
    ) -> MigrationPlan:
        """Return the migration plan for a schema diff.

        Args:
            diff: The changes being shipped.
            impacted: Downstream assets, used to address the notifications.
            catalog: Metadata catalog, used to resolve real column types,
                primary keys and the legacy column list for compatibility views.

        Returns:
            A `MigrationPlan` whose steps are globally ordered expand ->
            migrate -> contract, so every "add" precedes its backfill and every
            backfill precedes the matching drop.
        """
        ctx = self._context(diff, catalog)

        absorbed = self._absorbed_type_changes(diff)
        for change in ordered_changes(diff):
            if id(change) in absorbed:
                continue
            handler = self._HANDLERS.get(change.change_type)
            if handler is None:  # pragma: no cover - enums are exhaustive
                logger.warning("No migration handler for %s", change.change_type)
                continue
            handler(self, ctx, change)

        steps = self._flatten(ctx)
        notifications = self._notifications(ctx, diff, impacted)
        plan = MigrationPlan(
            strategy=self._strategy(ctx),
            summary=self._summary(ctx, diff, steps, notifications),
            steps=steps,
            notifications=notifications,
            validation_checklist=self._checklist(ctx, diff, steps),
            estimated_duration_minutes=sum(
                step.estimated_duration_minutes for step in steps
            ),
            deprecation_window_days=ctx.window_days,
            requires_downtime=ctx.requires_downtime,
        )
        logger.info(
            "migration_plan_generated",
            extra={
                "from_version": diff.from_version,
                "to_version": diff.to_version,
                "steps": len(plan.steps),
                "notifications": len(plan.notifications),
                "requires_downtime": plan.requires_downtime,
            },
        )
        return plan

    # -- context ------------------------------------------------------------ #

    def _context(self, diff: SchemaDiff, catalog: Catalog) -> _Context:
        window = self._settings.default_deprecation_window_days
        return _Context(
            diff=diff,
            catalog=catalog,
            old_version=_safe_version(catalog, diff.from_version),
            new_version=_safe_version(catalog, diff.to_version),
            batch_size=self._settings.default_backfill_batch_size,
            window_days=window,
            deadline=deprecation_deadline(window),
        )

    @staticmethod
    def _absorbed_type_changes(diff: SchemaDiff) -> set[int]:
        """Identify TYPE_CHANGED rows that belong to a rename.

        The diff engine emits a companion `TYPE_CHANGED` alongside a rename that
        also changes representation (``age INTEGER`` -> ``birth_date DATE``).
        The rename handler already plans the transformation, so planning the
        type change again would emit a second, contradictory shadow column.
        """
        renamed = {
            (c.table.lower(), (c.column or "").lower())
            for c in diff.changes
            if c.change_type is ChangeType.COLUMN_RENAMED
        }
        return {
            id(c)
            for c in diff.changes
            if c.change_type is ChangeType.TYPE_CHANGED
            and (c.table.lower(), (c.column or "").lower()) in renamed
        }

    @staticmethod
    def _flatten(ctx: _Context) -> list[MigrationStep]:
        """Collapse the per-phase drafts into globally ordered steps."""
        steps: list[MigrationStep] = []
        order = 0
        for phase in PHASE_ORDER:
            for draft in ctx.drafts[phase]:
                order += 1
                steps.append(
                    MigrationStep(
                        order=order,
                        title=draft.title,
                        description=draft.description,
                        sql=draft.sql,
                        phase=draft.phase,
                        estimated_duration_minutes=draft.estimated_duration_minutes,
                        reversible=draft.reversible,
                        validation=draft.validation,
                    )
                )
        return steps

    # -- change handlers ---------------------------------------------------- #

    def _plan_column_renamed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan the full expand/migrate/contract dance for a renamed column.

        This is the pattern the whole engine exists for. `change.column` is the
        **new** name and `change.old_value` is the **old** one; every statement
        below is explicit about which side it is on.
        """
        table = change.table
        new_col = change.column or ""
        old_col = _renamed_from(change)
        if not old_col or not new_col:  # pragma: no cover - malformed diff
            logger.warning("Rename on %s is missing a name; skipping", change.target)
            return

        new_type = ctx.column_type(table, new_col, new=True, default=_companion_type(
            ctx.diff, table, new_col, new=True) or "TEXT")
        old_type = ctx.column_type(table, old_col, new=False, default=_companion_type(
            ctx.diff, table, new_col, new=False) or "TEXT")
        transform = resolve_transform(old_col, old_type, new_col, new_type)
        if transform.lossy:
            ctx.lossy_notes.append(
                f"{table}.{old_col} -> {table}.{new_col}: {transform.loss_note}"
            )

        t, old_c, new_c = ident(table), ident(old_col), ident(new_col)
        key = ctx.key_column(table)
        key_c = ident(key) if key != "ctid" else "ctid"
        sync_fn = ident(f"{table}_sync_{old_col}_{new_col}"[:57])
        trigger = ident(f"trg_{table}_sync_{old_col}_{new_col}"[:60])
        index_name = ident(f"ix_{table}_{new_col}_backfill"[:60])
        view = ident(f"{table}_{ctx.diff.from_version}_compat")

        # -- expand --------------------------------------------------------- #
        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Add {table}.{new_col} as a nullable column",
                description=(
                    f"Introduce the replacement column alongside the existing "
                    f"{table}.{old_col}. It is added NULLable and without a default, "
                    f"which PostgreSQL records as a catalog-only change: no table "
                    f"rewrite, no long lock, and nothing downstream can notice it yet. "
                    f"{transform.note}"
                ),
                sql=(
                    f"-- Expand: additive only. {table}.{old_col} is untouched and every\n"
                    f"-- existing reader keeps working.\n"
                    f"ALTER TABLE {t}\n"
                    f"    ADD COLUMN IF NOT EXISTS {new_c} {new_type.strip().upper()};"
                ),
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT column_name, data_type, is_nullable\n"
                    f"FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)}\n"
                    f"  AND column_name = {literal(new_col)};"
                ),
            )
        )

        if ctx.has_primary_key(table):
            ctx.add(
                _Draft(
                    phase=PHASE_EXPAND,
                    title=f"Build the partial backfill index on {table}",
                    description=(
                        f"A partial index over the not-yet-migrated rows keeps every "
                        f"backfill batch a bounded index scan instead of a sequential "
                        f"scan of {table}, and it shrinks to nothing as the backfill "
                        f"progresses. Built CONCURRENTLY, so it takes no write lock and "
                        f"must run outside a transaction block."
                    ),
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {index_name}\n"
                        f"    ON {t} ({key_c})\n"
                        f"    WHERE {new_c} IS NULL;"
                    ),
                    estimated_duration_minutes=10,
                    validation=(
                        f"SELECT indexname, indexdef FROM pg_indexes\n"
                        f"WHERE tablename = {literal(table)}\n"
                        f"  AND indexname = {literal(index_name)};"
                    ),
                )
            )

        if transform.bidirectional:
            ctx.add(
                _Draft(
                    phase=PHASE_EXPAND,
                    title=f"Install the dual-write trigger on {table}",
                    description=(
                        f"While the deprecation window is open, writes may arrive "
                        f"against either name. This BEFORE trigger keeps "
                        f"{table}.{old_col} and {table}.{new_col} consistent in both "
                        f"directions, so applications can be re-pointed to the new "
                        f"column one deploy at a time instead of all at once."
                    ),
                    sql=self._dual_write_sql(
                        table=t,
                        old_col=old_c,
                        new_col=new_c,
                        function=sync_fn,
                        trigger=trigger,
                        transform=transform,
                    ),
                    estimated_duration_minutes=3,
                    validation=(
                        f"-- Confirm the trigger is enabled ('O' = origin).\n"
                        f"SELECT tgname, tgenabled FROM pg_trigger\n"
                        f"WHERE tgrelid = {literal(table)}::regclass\n"
                        f"  AND NOT tgisinternal;"
                    ),
                )
            )

        # -- migrate -------------------------------------------------------- #
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=(
                    f"Backfill {table}.{new_col} from {table}.{old_col} "
                    f"in batches of {ctx.batch_size:,}"
                ),
                description=(
                    f"Copy existing values forward in bounded batches. Each batch is "
                    f"its own transaction, so replication never falls behind and no "
                    f"lock is held for more than a few hundred milliseconds. "
                    f"FOR UPDATE SKIP LOCKED means the backfill never contends with "
                    f"live traffic. The loop is idempotent -- rerunning it is a no-op "
                    f"once every row is migrated. {transform.note}"
                ),
                sql=self._backfill_sql(
                    table=t,
                    key=key_c,
                    old_col=old_c,
                    new_col=new_c,
                    expression=transform.forward_sql(f"t.{old_c}"),
                    batch_size=ctx.batch_size,
                ),
                estimated_duration_minutes=45,
                validation=(
                    f"SELECT COUNT(*) AS remaining_rows FROM {t}\n"
                    f"WHERE {new_c} IS NULL AND {old_c} IS NOT NULL;"
                ),
            )
        )

        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Verify the {table}.{new_col} backfill",
                description=(
                    f"Two independent checks: that no row was missed, and that the "
                    f"round trip {old_col} -> {new_col} -> {old_col} agrees with the "
                    f"stored value. Both must return zero before the contract phase "
                    f"is allowed to run."
                    + (
                        f" Note that the round-trip check is only meaningful to the "
                        f"precision the transformation preserves -- {transform.loss_note}"
                        if transform.lossy
                        else ""
                    )
                ),
                sql=(
                    f"-- 1. Nothing left to migrate.\n"
                    f"SELECT\n"
                    f"    COUNT(*) FILTER (WHERE {new_c} IS NULL AND {old_c} IS NOT NULL)\n"
                    f"        AS unbackfilled_rows,\n"
                    f"    COUNT(*) FILTER (WHERE {new_c} IS NOT NULL) AS migrated_rows,\n"
                    f"    COUNT(*) AS total_rows\n"
                    f"FROM {t};\n\n"
                    f"-- 2. The new column round-trips back to the old value.\n"
                    f"SELECT COUNT(*) AS mismatched_rows\n"
                    f"FROM {t}\n"
                    f"WHERE {old_c} IS NOT NULL\n"
                    f"  AND {new_c} IS NOT NULL\n"
                    f"  AND {transform.inverse_sql(new_c)} IS DISTINCT FROM {old_c};"
                ),
                estimated_duration_minutes=5,
                validation=(
                    f"Both queries must report 0 unbackfilled_rows and 0 "
                    f"mismatched_rows before {ctx.deadline.isoformat()}."
                ),
            )
        )

        view_sql = self._compat_view_sql(
            ctx, table=table, old_col=old_col, new_col=new_col, transform=transform
        )
        if view_sql is not None:
            ctx.add(
                _Draft(
                    phase=PHASE_MIGRATE,
                    title=f"Publish the {view} compatibility view",
                    description=(
                        f"A read-only view that re-exposes the {ctx.diff.from_version} "
                        f"shape, including a derived {old_col} column, so BI tools, "
                        f"reverse-ETL jobs and any consumer that cannot be redeployed "
                        f"inside the window has somewhere to point. The view reads "
                        f"{table}.{new_col}, never {table}.{old_col}, so it survives "
                        f"the contract phase unchanged."
                    ),
                    sql=view_sql,
                    estimated_duration_minutes=2,
                    validation=f"SELECT {old_c} FROM {view} LIMIT 5;",
                )
            )

        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Notify the owners of everything reading {table}.{old_col}",
                description=(
                    f"Send the notifications listed on this plan and open a tracking "
                    f"ticket per owning team. Each team must repoint its asset from "
                    f"{table}.{old_col} to {table}.{new_col} (or to the {view} view) "
                    f"before {ctx.deadline.isoformat()}, which is "
                    f"{ctx.window_days} days from today. Nothing in the contract phase "
                    f"runs until every ticket is closed or explicitly waived."
                ),
                estimated_duration_minutes=15,
                validation=(
                    "Every notified owner has acknowledged, and each impacted asset "
                    "has a ticket in an accepted or waived state."
                ),
            )
        )

        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Observe {table}.{old_col} usage for {ctx.window_days} days",
                description=(
                    f"Elapsed-time step, not work: hold the old column in place until "
                    f"{ctx.deadline.isoformat()} and watch for live traffic still "
                    f"referencing it. Dropping while the counter is non-zero is what "
                    f"turns a safe rename into an incident, so this gate is manual."
                ),
                sql=(
                    f"-- Requires the pg_stat_statements extension.\n"
                    f"SELECT calls, rows, LEFT(query, 160) AS query\n"
                    f"FROM pg_stat_statements\n"
                    f"WHERE query ILIKE {literal('%' + table + '%')}\n"
                    f"  AND query ILIKE {literal('%' + old_col + '%')}\n"
                    f"ORDER BY calls DESC\n"
                    f"LIMIT 20;"
                ),
                estimated_duration_minutes=0,
                validation=(
                    f"Zero calls referencing {table}.{old_col} over the final 7 days "
                    f"of the window."
                ),
            )
        )

        # -- contract ------------------------------------------------------- #
        if transform.bidirectional:
            cleanup = (
                f"DROP TRIGGER IF EXISTS {trigger} ON {t};\n"
                f"DROP FUNCTION IF EXISTS {sync_fn}();"
            )
            if ctx.has_primary_key(table):
                cleanup += f"\nDROP INDEX CONCURRENTLY IF EXISTS {index_name};"
            ctx.add(
                _Draft(
                    phase=PHASE_CONTRACT,
                    title=f"Retire the dual-write trigger on {table}",
                    description=(
                        f"The trigger body references {table}.{old_col}, so it has to "
                        f"go before the column does. Removing it first also means any "
                        f"straggling write to the old name fails loudly here rather "
                        f"than silently after the drop. The backfill index has no rows "
                        f"left to cover and is dropped with it."
                    ),
                    sql=cleanup,
                    estimated_duration_minutes=2,
                    validation=(
                        f"SELECT COUNT(*) AS remaining_triggers FROM pg_trigger\n"
                        f"WHERE tgrelid = {literal(table)}::regclass AND NOT tgisinternal;"
                    ),
                )
            )

        drop_sql = (
            f"-- Run no earlier than {ctx.deadline.isoformat()} "
            f"({ctx.window_days}-day deprecation window).\n"
            f"-- IRREVERSIBLE: this destroys the stored {table}.{old_col} values.\n"
        )
        if transform.lossy:
            drop_sql += f"-- {transform.loss_note}\n"
        drop_sql += f"ALTER TABLE {t}\n    DROP COLUMN {old_c};"
        if view_sql is None:
            drop_sql = (
                f"-- Run no earlier than {ctx.deadline.isoformat()} "
                f"({ctx.window_days}-day deprecation window).\n"
                f"-- IRREVERSIBLE: this destroys the stored {table}.{old_col} values.\n"
                f"-- The drop and the compatibility view are one transaction so legacy\n"
                f"-- readers never observe a window without {old_col}.\n"
                f"BEGIN;\n"
                f"ALTER TABLE {t} DROP COLUMN {old_c};\n"
                f"CREATE OR REPLACE VIEW {view} AS\n"
                f"SELECT src.*, {transform.inverse_sql('src.' + new_c)} AS {old_c}\n"
                f"FROM {t} AS src;\n"
                f"COMMIT;"
            )

        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=(
                    f"Drop {table}.{old_col} after the "
                    f"{ctx.window_days}-day deprecation window"
                ),
                description=(
                    f"The point of no return. Once {table}.{old_col} is gone the "
                    f"original values are unrecoverable from this database"
                    + (
                        f" -- {transform.loss_note}"
                        if transform.lossy
                        else ", and can only be reconstructed from a backup."
                    )
                    + f" Do not run before {ctx.deadline.isoformat()}, and only once "
                    f"the observation step reports zero traffic."
                ),
                sql=drop_sql,
                estimated_duration_minutes=2,
                reversible=False,
                validation=(
                    f"SELECT COUNT(*) AS should_be_zero\n"
                    f"FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)}\n"
                    f"  AND column_name = {literal(old_col)};"
                ),
            )
        )

    def _plan_column_added(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan an added column, including the safe path to NOT NULL."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        definition = ctx.column(table, column, new=True)
        data_type = (
            definition.data_type
            if definition
            else str(change.new_value or "TEXT")
        )
        needs_not_null = bool(definition and not definition.nullable)
        default = definition.default if definition else None
        t, c = ident(table), ident(column)

        add_sql = f"ALTER TABLE {t}\n    ADD COLUMN IF NOT EXISTS {c} {data_type.strip().upper()}"
        if default:
            add_sql += f" DEFAULT {default}"
        add_sql += ";"

        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Add {table}.{column}",
                description=(
                    f"Additive change. The column is created NULLable"
                    + (f" with default {default}" if default else "")
                    + (
                        "; the NOT NULL constraint is applied in the contract phase "
                        "once every existing row has a value, because enforcing it "
                        "now would fail on historical rows."
                        if needs_not_null
                        else " and is backwards compatible with every existing reader."
                    )
                ),
                sql=add_sql,
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT column_name, data_type, is_nullable\n"
                    f"FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )

        if not needs_not_null:
            return

        key_c = ident(ctx.key_column(table)) if ctx.has_primary_key(table) else "ctid"
        fill = default or "'<REPLACE WITH THE AGREED BACKFILL VALUE>'"
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Backfill {table}.{column} in batches of {ctx.batch_size:,}",
                description=(
                    f"Every existing row needs a value before {table}.{column} can be "
                    f"made NOT NULL. Batched so the write lock is never held long."
                ),
                sql=self._backfill_sql(
                    table=t,
                    key=key_c,
                    old_col=None,
                    new_col=c,
                    expression=fill,
                    batch_size=ctx.batch_size,
                ),
                estimated_duration_minutes=30,
                validation=f"SELECT COUNT(*) AS remaining FROM {t} WHERE {c} IS NULL;",
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Enforce NOT NULL on {table}.{column}",
                description=(
                    f"Adding the constraint as NOT VALID first, then validating it, "
                    f"takes only a SHARE UPDATE EXCLUSIVE lock instead of blocking all "
                    f"writes for a full table scan. PostgreSQL 12+ then recognises the "
                    f"validated CHECK and skips the scan when SET NOT NULL runs."
                ),
                sql=(
                    f"ALTER TABLE {t}\n"
                    f"    ADD CONSTRAINT {ident(f'ck_{table}_{column}_not_null')}\n"
                    f"    CHECK ({c} IS NOT NULL) NOT VALID;\n\n"
                    f"ALTER TABLE {t}\n"
                    f"    VALIDATE CONSTRAINT {ident(f'ck_{table}_{column}_not_null')};\n\n"
                    f"ALTER TABLE {t} ALTER COLUMN {c} SET NOT NULL;\n\n"
                    f"ALTER TABLE {t}\n"
                    f"    DROP CONSTRAINT {ident(f'ck_{table}_{column}_not_null')};"
                ),
                estimated_duration_minutes=5,
                validation=(
                    f"SELECT is_nullable FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )

    def _plan_column_removed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a dropped column: archive, deprecate, then drop."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        key = ctx.key_column(table)
        key_c = ident(key) if key != "ctid" else "ctid"
        archive = ident(f"{table}_{column}_archive"[:60])

        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Archive {table}.{column} before dropping it",
                description=(
                    f"Snapshot the column next to its key so the drop is recoverable "
                    f"without restoring a full backup. Cheap insurance: the archive is "
                    f"two columns wide and is itself dropped once the change has been "
                    f"stable in production."
                ),
                sql=(
                    f"CREATE TABLE IF NOT EXISTS {archive} AS\n"
                    f"SELECT {key_c} AS row_key, {c}\n"
                    f"FROM {t};"
                ),
                estimated_duration_minutes=10,
                validation=(
                    f"SELECT COUNT(*) AS archived_rows FROM {archive};\n"
                    f"-- Must equal: SELECT COUNT(*) FROM {t};"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Confirm nothing still reads {table}.{column}",
                description=(
                    f"Notify the owning teams and hold for {ctx.window_days} days "
                    f"until {ctx.deadline.isoformat()}. The drop only proceeds once "
                    f"live traffic against {table}.{column} is zero."
                ),
                sql=(
                    f"SELECT calls, LEFT(query, 160) AS query\n"
                    f"FROM pg_stat_statements\n"
                    f"WHERE query ILIKE {literal('%' + column + '%')}\n"
                    f"ORDER BY calls DESC\n"
                    f"LIMIT 20;"
                ),
                estimated_duration_minutes=0,
                validation=f"Zero references to {table}.{column} in the last 7 days.",
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Drop {table}.{column}",
                description=(
                    f"Irreversible against the live table. Recovery means replaying "
                    f"{archive}, which restores the values but not any writes that "
                    f"happened after the archive was taken."
                ),
                sql=(
                    f"-- Run no earlier than {ctx.deadline.isoformat()}.\n"
                    f"ALTER TABLE {t}\n    DROP COLUMN {c};"
                ),
                estimated_duration_minutes=2,
                reversible=False,
                validation=(
                    f"SELECT COUNT(*) AS should_be_zero FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )
        ctx.lossy_notes.append(
            f"{table}.{column} is dropped; only the {archive} snapshot can restore it."
        )

    def _plan_type_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a type change, in place when trivially safe, shadowed otherwise."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        old_type = str(change.old_value or "TEXT")
        new_type = str(change.new_value or "TEXT")
        t, c = ident(table), ident(column)
        transform = resolve_transform(column, old_type, column, new_type)
        widening = (
            type_family(old_type) is not None
            and type_family(old_type) == type_family(new_type)
            and not transform.lossy
        )

        if widening:
            ctx.add(
                _Draft(
                    phase=PHASE_MIGRATE,
                    title=f"Widen {table}.{column} to {new_type}",
                    description=(
                        f"{old_type} -> {new_type} stays inside one type family and is "
                        f"lossless, so it can be applied in place. PostgreSQL still "
                        f"takes an ACCESS EXCLUSIVE lock for the rewrite; schedule it "
                        f"in a low-traffic window and set a short lock_timeout so a "
                        f"blocked queue fails fast instead of stalling the table."
                    ),
                    sql=(
                        f"SET lock_timeout = '5s';\n"
                        f"ALTER TABLE {t}\n"
                        f"    ALTER COLUMN {c} TYPE {new_type.strip().upper()}\n"
                        f"    USING {transform.forward_sql(c)};"
                    ),
                    estimated_duration_minutes=20,
                    validation=(
                        f"SELECT data_type, character_maximum_length, numeric_precision\n"
                        f"FROM information_schema.columns\n"
                        f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                    ),
                )
            )
            return

        shadow = ident(f"{column}_new"[:60])
        key = ctx.key_column(table)
        key_c = ident(key) if key != "ctid" else "ctid"
        ctx.lossy_notes.append(
            f"{table}.{column} changes type {old_type} -> {new_type}. {transform.note}"
        )
        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Add the {table}.{shadow} shadow column ({new_type})",
                description=(
                    f"{old_type} -> {new_type} cannot be proven lossless, so it is done "
                    f"as a shadow column rather than an in-place rewrite. That keeps "
                    f"the original values readable until the cast has been verified "
                    f"against production data."
                ),
                sql=(
                    f"ALTER TABLE {t}\n"
                    f"    ADD COLUMN IF NOT EXISTS {shadow} {new_type.strip().upper()};"
                ),
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT column_name FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(f'{column}_new')};"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Backfill {table}.{shadow} in batches of {ctx.batch_size:,}",
                description=(
                    f"Cast every existing value into the shadow column in bounded "
                    f"batches. {transform.note}"
                ),
                sql=self._backfill_sql(
                    table=t,
                    key=key_c,
                    old_col=c,
                    new_col=shadow,
                    expression=transform.forward_sql(f"t.{c}"),
                    batch_size=ctx.batch_size,
                ),
                estimated_duration_minutes=40,
                validation=(
                    f"SELECT COUNT(*) AS remaining FROM {t}\n"
                    f"WHERE {shadow} IS NULL AND {c} IS NOT NULL;"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Swap {table}.{shadow} into place",
                description=(
                    f"One transaction so no reader ever sees the table without "
                    f"{column}. The original column is renamed rather than dropped, "
                    f"and is removed in a follow-up change once the new type has been "
                    f"stable for {ctx.window_days} days."
                ),
                sql=(
                    f"BEGIN;\n"
                    f"ALTER TABLE {t} RENAME COLUMN {c} TO {ident(f'{column}_legacy')};\n"
                    f"ALTER TABLE {t} RENAME COLUMN {shadow} TO {c};\n"
                    f"COMMIT;"
                ),
                estimated_duration_minutes=2,
                reversible=False,
                validation=(
                    f"SELECT data_type FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )

    def _plan_nullability_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a NULL/NOT NULL change."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        tightened = str(change.new_value or "").upper().replace(" ", "") == "NOTNULL"

        if not tightened:
            ctx.add(
                _Draft(
                    phase=PHASE_MIGRATE,
                    title=f"Allow NULL on {table}.{column}",
                    description=(
                        f"Relaxing a constraint is instant and takes no rewrite, but it "
                        f"is not invisible: consumers that assumed a value is always "
                        f"present will start seeing NULLs and must handle them."
                    ),
                    sql=f"ALTER TABLE {t} ALTER COLUMN {c} DROP NOT NULL;",
                    estimated_duration_minutes=1,
                    validation=(
                        f"SELECT is_nullable FROM information_schema.columns\n"
                        f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                    ),
                )
            )
            return

        key = ctx.key_column(table)
        key_c = ident(key) if key != "ctid" else "ctid"
        default = ctx.column(table, column, new=True)
        fill = (
            default.default
            if default and default.default
            else "'<REPLACE WITH THE AGREED BACKFILL VALUE>'"
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Backfill NULLs in {table}.{column}",
                description=(
                    f"The constraint cannot be applied while NULLs remain. Batched "
                    f"update of {ctx.batch_size:,} rows at a time."
                ),
                sql=self._backfill_sql(
                    table=t,
                    key=key_c,
                    old_col=None,
                    new_col=c,
                    expression=fill,
                    batch_size=ctx.batch_size,
                ),
                estimated_duration_minutes=25,
                validation=f"SELECT COUNT(*) AS remaining FROM {t} WHERE {c} IS NULL;",
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Enforce NOT NULL on {table}.{column}",
                description=(
                    "Validated as a NOT VALID CHECK first so the table is never "
                    "blocked for the duration of a full scan."
                ),
                sql=(
                    f"ALTER TABLE {t}\n"
                    f"    ADD CONSTRAINT {ident(f'ck_{table}_{column}_not_null')}\n"
                    f"    CHECK ({c} IS NOT NULL) NOT VALID;\n\n"
                    f"ALTER TABLE {t}\n"
                    f"    VALIDATE CONSTRAINT {ident(f'ck_{table}_{column}_not_null')};\n\n"
                    f"ALTER TABLE {t} ALTER COLUMN {c} SET NOT NULL;"
                ),
                estimated_duration_minutes=5,
                validation=(
                    f"SELECT is_nullable FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )

    def _plan_default_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a change of column default."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        new_default = change.new_value
        sql = (
            f"ALTER TABLE {t} ALTER COLUMN {c} SET DEFAULT {new_default};"
            if new_default
            else f"ALTER TABLE {t} ALTER COLUMN {c} DROP DEFAULT;"
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Change the default on {table}.{column}",
                description=(
                    f"Catalog-only change from {change.old_value or 'no default'} to "
                    f"{new_default or 'no default'}. Existing rows are untouched, so "
                    f"any consumer that expects the old default to hold retroactively "
                    f"needs a separate backfill."
                ),
                sql=sql,
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT column_default FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
            )
        )

    def _plan_constraint_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a UNIQUE constraint being added or removed."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        constraint = ident(f"uq_{table}_{column}"[:60])
        adding = "true" in str(change.new_value).lower()

        if adding:
            ctx.add(
                _Draft(
                    phase=PHASE_EXPAND,
                    title=f"Build the unique index for {table}.{column}",
                    description=(
                        "Built CONCURRENTLY so writes are never blocked. If it fails "
                        "it leaves an INVALID index behind, which must be dropped and "
                        "rebuilt after the duplicates have been resolved."
                    ),
                    sql=(
                        f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {constraint}\n"
                        f"    ON {t} ({c});"
                    ),
                    estimated_duration_minutes=15,
                    validation=(
                        f"SELECT indisvalid FROM pg_index\n"
                        f"WHERE indexrelid = {literal(constraint)}::regclass;"
                    ),
                )
            )
            ctx.add(
                _Draft(
                    phase=PHASE_MIGRATE,
                    title=f"Attach the UNIQUE constraint on {table}.{column}",
                    description=(
                        "Promoting a ready-made index to a constraint is a catalog "
                        "update and does not rescan the table."
                    ),
                    sql=(
                        f"ALTER TABLE {t}\n"
                        f"    ADD CONSTRAINT {constraint} UNIQUE USING INDEX {constraint};"
                    ),
                    estimated_duration_minutes=2,
                    validation=(
                        f"SELECT conname, contype FROM pg_constraint\n"
                        f"WHERE conrelid = {literal(table)}::regclass AND conname = {literal(constraint)};"
                    ),
                )
            )
            return

        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Drop the UNIQUE constraint on {table}.{column}",
                description=(
                    "Instant, but consumers that de-duplicated on this guarantee may "
                    "start double counting; notify them before this runs."
                ),
                sql=f"ALTER TABLE {t}\n    DROP CONSTRAINT IF EXISTS {constraint};",
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT COUNT(*) AS should_be_zero FROM pg_constraint\n"
                    f"WHERE conrelid = {literal(table)}::regclass AND conname = {literal(constraint)};"
                ),
            )
        )

    def _plan_foreign_key_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a foreign key being introduced, retargeted or removed."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        constraint = ident(f"fk_{table}_{column}"[:60])
        target = str(change.new_value or "").strip()

        if target and "." in target:
            ref_table, ref_column = target.split(".", 1)
            ctx.add(
                _Draft(
                    phase=PHASE_EXPAND,
                    title=f"Add the foreign key on {table}.{column} as NOT VALID",
                    description=(
                        f"NOT VALID means the constraint applies to new rows "
                        f"immediately while existing rows are left unchecked, so no "
                        f"long lock is taken. It is validated in the migrate phase."
                    ),
                    sql=(
                        f"ALTER TABLE {t}\n"
                        f"    ADD CONSTRAINT {constraint}\n"
                        f"    FOREIGN KEY ({c}) REFERENCES {ident(ref_table)} ({ident(ref_column)})\n"
                        f"    NOT VALID;"
                    ),
                    estimated_duration_minutes=2,
                    validation=(
                        f"SELECT conname, convalidated FROM pg_constraint\n"
                        f"WHERE conname = {literal(constraint)};"
                    ),
                )
            )
            ctx.add(
                _Draft(
                    phase=PHASE_MIGRATE,
                    title=f"Validate the foreign key on {table}.{column}",
                    description=(
                        "Scans existing rows under a SHARE UPDATE EXCLUSIVE lock, "
                        "which permits concurrent reads and writes. Orphan rows must "
                        "be reconciled before this succeeds."
                    ),
                    sql=f"ALTER TABLE {t}\n    VALIDATE CONSTRAINT {constraint};",
                    estimated_duration_minutes=15,
                    validation=(
                        f"SELECT convalidated FROM pg_constraint WHERE conname = {literal(constraint)};"
                    ),
                )
            )
            return

        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Drop the foreign key on {table}.{column}",
                description=(
                    f"Referential integrity for {table}.{column} stops being enforced "
                    f"by the database; anything relying on the guarantee has to "
                    f"enforce it in application code."
                ),
                sql=f"ALTER TABLE {t}\n    DROP CONSTRAINT IF EXISTS {constraint};",
                estimated_duration_minutes=1,
                validation=(
                    f"SELECT COUNT(*) AS should_be_zero FROM pg_constraint\n"
                    f"WHERE conname = {literal(constraint)};"
                ),
            )
        )

    def _plan_primary_key_changed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a primary key swap: the one change that needs a lock window."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        ctx.requires_downtime = True
        t, c = ident(table), ident(column)
        index_name = ident(f"ix_{table}_pk_new"[:60])

        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Build the replacement primary key index on {table}",
                description=(
                    f"Built CONCURRENTLY over {table}.{column} so the expensive part "
                    f"happens without blocking traffic. The swap itself is a short "
                    f"catalog operation in the contract phase."
                ),
                sql=(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {index_name}\n"
                    f"    ON {t} ({c});"
                ),
                estimated_duration_minutes=20,
                validation=(
                    f"SELECT indisvalid FROM pg_index WHERE indexrelid = {literal(index_name)}::regclass;"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Swap the primary key on {table}",
                description=(
                    f"Requires a brief ACCESS EXCLUSIVE lock -- the only step in this "
                    f"plan that is not zero-downtime. Schedule it in a maintenance "
                    f"window with a short lock_timeout. Every foreign key pointing at "
                    f"the old key must be re-pointed in the same transaction."
                ),
                sql=(
                    f"SET lock_timeout = '5s';\n"
                    f"BEGIN;\n"
                    f"ALTER TABLE {t} DROP CONSTRAINT {ident(f'{table}_pkey')};\n"
                    f"ALTER TABLE {t}\n"
                    f"    ADD CONSTRAINT {ident(f'{table}_pkey')} PRIMARY KEY USING INDEX {index_name};\n"
                    f"COMMIT;"
                ),
                estimated_duration_minutes=10,
                reversible=False,
                validation=(
                    f"SELECT conname, contype FROM pg_constraint\n"
                    f"WHERE conrelid = {literal(table)}::regclass AND contype = 'p';"
                ),
            )
        )

    def _plan_table_added(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a brand new table."""
        table = change.new_value or change.table
        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Create table {table}",
                description=(
                    f"Purely additive: no existing consumer can be affected. Grants "
                    f"and row-level security policies must be applied before any "
                    f"pipeline is pointed at it."
                ),
                sql=self._create_table_sql(ctx, str(table)),
                estimated_duration_minutes=3,
                validation=(
                    f"SELECT to_regclass({literal(str(table))}) IS NOT NULL AS created;"
                ),
            )
        )

    def _plan_table_removed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a dropped table: snapshot, deprecate, then drop."""
        table = change.table
        t = ident(table)
        archive = ident(f"{table}_archive_{ctx.diff.from_version}"[:60])
        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Snapshot {table} before dropping it",
                description=(
                    f"A full copy taken while the table is still live, so the drop can "
                    f"be undone without a point-in-time restore of the whole cluster."
                ),
                sql=f"CREATE TABLE IF NOT EXISTS {archive} AS TABLE {t};",
                estimated_duration_minutes=20,
                validation=(
                    f"SELECT (SELECT COUNT(*) FROM {archive}) = (SELECT COUNT(*) FROM {t})\n"
                    f"    AS snapshot_complete;"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Revoke access to {table} and hold for {ctx.window_days} days",
                description=(
                    f"Revoking first turns any forgotten consumer into a loud "
                    f"permission error during the window rather than a silent outage "
                    f"after the drop. Hold until {ctx.deadline.isoformat()}."
                ),
                sql=f"REVOKE ALL ON TABLE {t} FROM PUBLIC;",
                estimated_duration_minutes=1,
                validation=f"Zero queries against {table} in the final 7 days.",
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Drop table {table}",
                description=(
                    f"Irreversible against the live database; {archive} is the only "
                    f"recovery path and it does not include writes made after the "
                    f"snapshot. RESTRICT (the default) makes the statement fail if "
                    f"anything still depends on the table, which is the safe outcome."
                ),
                sql=(
                    f"-- Run no earlier than {ctx.deadline.isoformat()}.\n"
                    f"DROP TABLE {t} RESTRICT;"
                ),
                estimated_duration_minutes=2,
                reversible=False,
                validation=f"SELECT to_regclass({literal(table)}) IS NULL AS dropped;",
            )
        )
        ctx.lossy_notes.append(
            f"Table {table} is dropped; recovery depends entirely on {archive}."
        )

    def _plan_table_renamed(self, ctx: _Context, change: SchemaChange) -> None:
        """Plan a renamed table with a view keeping the old name resolvable."""
        old_table = str(change.old_value or change.table)
        new_table = str(change.new_value or change.table)
        old_t, new_t = ident(old_table), ident(new_table)

        ctx.add(
            _Draft(
                phase=PHASE_EXPAND,
                title=f"Rename {old_table} to {new_table} behind a compatibility view",
                description=(
                    f"The rename itself is a catalog update and is instant. Recreating "
                    f"the old name as a view in the same transaction means queries "
                    f"against {old_table} keep resolving, so consumers can be migrated "
                    f"on their own schedule."
                ),
                sql=(
                    f"BEGIN;\n"
                    f"ALTER TABLE {old_t} RENAME TO {new_t};\n"
                    f"CREATE VIEW {old_t} AS SELECT * FROM {new_t};\n"
                    f"COMMENT ON VIEW {old_t} IS\n"
                    f"    {literal(f'Deprecated compatibility view; drop after {ctx.deadline.isoformat()}.')};\n"
                    f"COMMIT;"
                ),
                estimated_duration_minutes=2,
                validation=(
                    f"SELECT to_regclass({literal(new_table)}) IS NOT NULL AS renamed,\n"
                    f"       to_regclass({literal(old_table)}) IS NOT NULL AS compat_view_present;"
                ),
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_MIGRATE,
                title=f"Migrate consumers from {old_table} to {new_table}",
                description=(
                    f"Every query, dbt model and dashboard still naming {old_table} "
                    f"must be repointed before {ctx.deadline.isoformat()}. The view "
                    f"is read-only for anything that needs a rowid, so writers must "
                    f"move first."
                ),
                estimated_duration_minutes=20,
                validation=f"Zero traffic against {old_table} in the final 7 days.",
            )
        )
        ctx.add(
            _Draft(
                phase=PHASE_CONTRACT,
                title=f"Drop the {old_table} compatibility view",
                description=(
                    f"After this, queries naming {old_table} fail outright. Reversible "
                    f"in principle -- the view can be recreated -- but only until the "
                    f"underlying columns diverge."
                ),
                sql=(
                    f"-- Run no earlier than {ctx.deadline.isoformat()}.\n"
                    f"DROP VIEW IF EXISTS {old_t};"
                ),
                estimated_duration_minutes=1,
                validation=f"SELECT to_regclass({literal(old_table)}) IS NULL AS dropped;",
            )
        )

    #: Dispatch table covering every member of `ChangeType`.
    _HANDLERS: dict[ChangeType, object] = {}

    # -- SQL builders ------------------------------------------------------- #

    @staticmethod
    def _backfill_sql(
        *,
        table: str,
        key: str,
        old_col: str | None,
        new_col: str,
        expression: str,
        batch_size: int,
    ) -> str:
        """Render a bounded, restartable batched UPDATE loop.

        The loop is a real `DO` block rather than pseudo-code: each iteration
        claims at most `batch_size` unmigrated rows with ``FOR UPDATE SKIP
        LOCKED`` (so it never contends with live traffic), updates them, commits,
        and yields briefly to let replication catch up.

        Args:
            table: Quoted table identifier.
            key: Quoted key column, or ``ctid`` when the table has no primary key.
            old_col: Quoted source column, or None when filling a constant.
            new_col: Quoted destination column.
            expression: SQL expression for the new value, already bound to ``t``.
            batch_size: Rows per transaction.

        Returns:
            A runnable PostgreSQL script.
        """
        source_predicate = f"\n      AND {old_col} IS NOT NULL" if old_col else ""
        source_note = f" from {old_col}" if old_col else ""
        return (
            f"-- Backfill {table}.{new_col}{source_note} in batches of {batch_size:,}.\n"
            f"-- Restartable and idempotent: rerunning it after completion updates 0 rows.\n"
            f"DO $$\n"
            f"DECLARE\n"
            f"    batch_rows INTEGER;\n"
            f"    total_rows BIGINT := 0;\n"
            f"BEGIN\n"
            f"    LOOP\n"
            f"        WITH batch AS (\n"
            f"            SELECT {key}\n"
            f"            FROM {table}\n"
            f"            WHERE {new_col} IS NULL{source_predicate}\n"
            f"            ORDER BY {key}\n"
            f"            LIMIT {batch_size}\n"
            f"            FOR UPDATE SKIP LOCKED\n"
            f"        )\n"
            f"        UPDATE {table} AS t\n"
            f"        SET {new_col} = {expression}\n"
            f"        FROM batch\n"
            f"        WHERE t.{key} = batch.{key};\n"
            f"\n"
            f"        GET DIAGNOSTICS batch_rows = ROW_COUNT;\n"
            f"        total_rows := total_rows + batch_rows;\n"
            f"        EXIT WHEN batch_rows = 0;\n"
            f"\n"
            f"        COMMIT;                 -- keep transactions short\n"
            f"        PERFORM pg_sleep(0.1);  -- let replicas catch up\n"
            f"    END LOOP;\n"
            f"    RAISE NOTICE 'backfilled % row(s) into {table}.{new_col}', total_rows;\n"
            f"END\n"
            f"$$;"
        )

    @staticmethod
    def _dual_write_sql(
        *,
        table: str,
        old_col: str,
        new_col: str,
        function: str,
        trigger: str,
        transform: BackfillTransform,
    ) -> str:
        """Render the bidirectional sync trigger for a renamed column."""
        return (
            f"CREATE OR REPLACE FUNCTION {function}()\n"
            f"RETURNS trigger\n"
            f"LANGUAGE plpgsql\n"
            f"AS $$\n"
            f"BEGIN\n"
            f"    IF TG_OP = 'INSERT' THEN\n"
            f"        -- A writer that only knows one name still populates both.\n"
            f"        IF NEW.{new_col} IS NOT NULL THEN\n"
            f"            NEW.{old_col} := {transform.inverse_sql(f'NEW.{new_col}')};\n"
            f"        ELSIF NEW.{old_col} IS NOT NULL THEN\n"
            f"            NEW.{new_col} := {transform.forward_sql(f'NEW.{old_col}')};\n"
            f"        END IF;\n"
            f"    ELSE\n"
            f"        -- On UPDATE, whichever side actually changed wins.\n"
            f"        IF NEW.{new_col} IS DISTINCT FROM OLD.{new_col} THEN\n"
            f"            NEW.{old_col} := {transform.inverse_sql(f'NEW.{new_col}')};\n"
            f"        ELSIF NEW.{old_col} IS DISTINCT FROM OLD.{old_col} THEN\n"
            f"            NEW.{new_col} := {transform.forward_sql(f'NEW.{old_col}')};\n"
            f"        END IF;\n"
            f"    END IF;\n"
            f"    RETURN NEW;\n"
            f"END;\n"
            f"$$;\n"
            f"\n"
            f"DROP TRIGGER IF EXISTS {trigger} ON {table};\n"
            f"CREATE TRIGGER {trigger}\n"
            f"    BEFORE INSERT OR UPDATE OF {old_col}, {new_col} ON {table}\n"
            f"    FOR EACH ROW EXECUTE FUNCTION {function}();"
        )

    @staticmethod
    def _compat_view_sql(
        ctx: _Context,
        *,
        table: str,
        old_col: str,
        new_col: str,
        transform: BackfillTransform,
    ) -> str | None:
        """Render a view that republishes the old schema shape, or None.

        Returns None when the old schema version is not in the catalog, in which
        case the caller falls back to creating the view atomically with the drop
        (a ``SELECT *`` view can only be defined once the old column is gone,
        otherwise the derived alias would collide with the real column).
        """
        if ctx.old_version is None:
            return None
        old_table = ctx.old_version.table(table)
        if old_table is None or not old_table.columns:
            return None

        new_table = ctx.new_version.table(table) if ctx.new_version else None
        surviving = (
            {c.name.lower() for c in new_table.columns} if new_table else None
        )

        projections: list[str] = []
        for column in old_table.columns:
            if column.name.lower() == old_col.lower():
                projections.append(
                    f"    {transform.inverse_sql(ident(new_col))} AS {ident(old_col)}"
                )
                continue
            if surviving is not None and column.name.lower() not in surviving:
                projections.append(
                    f"    -- {column.name} was removed by this change and cannot be republished"
                )
                continue
            projections.append(f"    {ident(column.name)}")

        if not any(p.strip().startswith("--") is False for p in projections):
            return None  # pragma: no cover - degenerate schema

        view = ident(f"{table}_{ctx.diff.from_version}_compat")
        body = ",\n".join(p for p in projections if not p.strip().startswith("--"))
        comments = "\n".join(p for p in projections if p.strip().startswith("--"))
        select_block = body + (f"\n{comments}" if comments else "")
        return (
            f"-- Legacy read path: exposes the {ctx.diff.from_version} column names,\n"
            f"-- with {old_col} derived from {new_col}. Reads {ident(new_col)} only, so\n"
            f"-- it stays valid after {ident(old_col)} is dropped.\n"
            f"CREATE OR REPLACE VIEW {view} AS\n"
            f"SELECT\n"
            f"{select_block}\n"
            f"FROM {ident(table)};\n"
            f"\n"
            f"COMMENT ON VIEW {view} IS\n"
            f"    {literal(f'Deprecated {ctx.diff.from_version} compatibility view. Retire after {ctx.deadline.isoformat()}.')};"
        )

    @staticmethod
    def _create_table_sql(ctx: _Context, table: str) -> str:
        """Render CREATE TABLE DDL from the new schema version, if it is known."""
        schema = ctx.new_version.table(table) if ctx.new_version else None
        if schema is None or not schema.columns:
            return (
                f"-- The new schema version is not loaded, so the column list cannot\n"
                f"-- be rendered. Apply the DDL from the schema definition for {table}.\n"
                f"CREATE TABLE IF NOT EXISTS {ident(table)} (\n"
                f"    -- see metadata/schemas/{ctx.diff.to_version}.json\n"
                f");"
            )

        lines = [_column_ddl(c) for c in schema.columns]
        primary = [c.name for c in schema.columns if c.primary_key]
        if primary:
            keys = ", ".join(ident(name) for name in primary)
            lines.append(f"CONSTRAINT {ident(f'{table}_pkey')} PRIMARY KEY ({keys})")
        for column in schema.columns:
            if column.foreign_key and "." in column.foreign_key:
                ref_table, ref_column = column.foreign_key.split(".", 1)
                lines.append(
                    f"CONSTRAINT {ident(f'fk_{table}_{column.name}')} "
                    f"FOREIGN KEY ({ident(column.name)}) "
                    f"REFERENCES {ident(ref_table)} ({ident(ref_column)})"
                )
        body = ",\n".join(f"    {line}" for line in lines)
        return f"CREATE TABLE IF NOT EXISTS {ident(table)} (\n{body}\n);"

    # -- narrative ---------------------------------------------------------- #

    @staticmethod
    def _strategy(ctx: _Context) -> str:
        """Name the strategy in the terms a reviewer will recognise."""
        if ctx.drafts[PHASE_CONTRACT]:
            return "expand_migrate_contract"
        if ctx.drafts[PHASE_MIGRATE]:
            return "expand_migrate"
        return "additive_only"

    @staticmethod
    def _summary(
        ctx: _Context,
        diff: SchemaDiff,
        steps: list[MigrationStep],
        notifications: list[OwnerNotification],
    ) -> str:
        """Compose the one-paragraph plan summary."""
        counts = {phase: len(ctx.drafts[phase]) for phase in PHASE_ORDER}
        renamed = [
            f"{c.table}.{_renamed_from(c)} -> {c.table}.{c.column}"
            for c in diff.changes
            if c.change_type is ChangeType.COLUMN_RENAMED and _renamed_from(c)
        ]
        headline = (
            f"Zero-downtime plan for {diff.from_version} -> {diff.to_version}: "
            f"{len(steps)} steps "
            f"({counts[PHASE_EXPAND]} expand, {counts[PHASE_MIGRATE]} migrate, "
            f"{counts[PHASE_CONTRACT]} contract) across "
            f"{len(diff.affected_tables)} table(s)."
        )
        if renamed:
            headline += (
                f" The critical path is {', '.join(renamed)}: the new column is added "
                f"first, backfilled in batches of {ctx.batch_size:,}, kept in sync by a "
                f"dual-write trigger, and only then is the old column dropped -- no "
                f"earlier than {ctx.deadline.isoformat()}."
            )
        if notifications:
            headline += (
                f" {len(notifications)} owning team(s) must acknowledge before the "
                f"contract phase runs."
            )
        if ctx.requires_downtime:
            headline += (
                " One step (the primary key swap) needs a brief maintenance window."
            )
        return headline

    @staticmethod
    def _checklist(
        ctx: _Context, diff: SchemaDiff, steps: list[MigrationStep]
    ) -> list[str]:
        """Build the pre-flight and post-deploy checklist."""
        checklist = [
            f"Take a verified backup (or confirm a PITR window covering "
            f"{ctx.deadline.isoformat()}) before the first contract step.",
            "Dry-run the whole plan against a production-sized staging clone and "
            "record the actual backfill duration.",
            "Set lock_timeout and statement_timeout on the migration role so a "
            "blocked DDL statement fails fast instead of queueing behind traffic.",
        ]
        for step in steps:
            if step.phase == PHASE_MIGRATE and step.validation:
                checklist.append(f"Step {step.order}: {step.validation.splitlines()[0]}")
        if diff.breaking_changes:
            checklist.append(
                f"Confirm all {len(diff.breaking_changes)} breaking change(s) have an "
                f"acknowledged owner before starting the contract phase."
            )
        checklist.append(
            "Re-run the downstream smoke tests (dashboard refresh, model training "
            "job, API contract tests) after the migrate phase and again after the "
            "contract phase."
        )
        checklist.append(
            f"Confirm zero traffic against the deprecated names, then run the "
            f"contract phase no earlier than {ctx.deadline.isoformat()}."
        )
        if ctx.lossy_notes:
            checklist.append(
                "Acknowledge the irreversible data transformations listed on the "
                "rollback plan: " + " ".join(ctx.lossy_notes)
            )
        return checklist

    @staticmethod
    def _notifications(
        ctx: _Context, diff: SchemaDiff, impacted: list[ImpactedAsset]
    ) -> list[OwnerNotification]:
        """Build one notification per distinct owner of an impacted asset.

        Owners of the changed tables themselves are included as well: they have
        to run the migration, and they are the escalation path when a downstream
        team misses the deadline.
        """
        by_owner: dict[str, list[ImpactedAsset]] = {}
        for asset in impacted:
            owner = (asset.node.owner or "").strip()
            if owner:
                by_owner.setdefault(owner, []).append(asset)

        table_owners: dict[str, list[str]] = {}
        if ctx.old_version is not None:
            for table_name in diff.affected_tables:
                table_schema = ctx.old_version.table(table_name)
                owner = (table_schema.owner or "").strip() if table_schema else ""
                if owner:
                    table_owners.setdefault(owner, []).append(table_name)

        deadline = ctx.deadline.isoformat()
        change_summary = _change_summary(diff)
        notifications: list[OwnerNotification] = []

        for owner in sorted(set(by_owner) | set(table_owners)):
            assets = sorted(
                by_owner.get(owner, []),
                key=lambda a: (-a.impact_score, a.node.name),
            )
            asset_ids = [a.node.id for a in assets]
            named = [
                f"{a.node.name} ({a.node.asset_type.value}, {a.node.criticality.value})"
                for a in assets[:6]
            ]
            remainder = len(assets) - len(named)
            owned_tables = sorted(table_owners.get(owner, []))

            parts = [f"Schema change {diff.from_version} -> {diff.to_version}: {change_summary}"]
            if named:
                listing = "; ".join(named)
                if remainder > 0:
                    listing += f"; and {remainder} more"
                parts.append(
                    f"You own {len(assets)} impacted asset(s): {listing}."
                )
            if owned_tables:
                parts.append(
                    f"You also own the table(s) being changed: {', '.join(owned_tables)}."
                )
            parts.append(
                f"A compatibility path (dual-write trigger plus a "
                f"{diff.from_version} view) keeps the old column names readable until "
                f"{deadline}. After that the deprecated names are dropped and any "
                f"query still using them will fail."
            )
            parts.append(
                f"Action required before {deadline} ({ctx.window_days} days): repoint "
                f"your assets and reply on this thread to acknowledge."
            )

            notifications.append(
                OwnerNotification(
                    owner=owner,
                    channel=NotificationChannel.SLACK.value,
                    assets=asset_ids + [f"table:{name}" for name in owned_tables],
                    message=" ".join(parts),
                )
            )
        return notifications


MigrationGenerator._HANDLERS = {
    ChangeType.TABLE_ADDED: MigrationGenerator._plan_table_added,
    ChangeType.TABLE_REMOVED: MigrationGenerator._plan_table_removed,
    ChangeType.TABLE_RENAMED: MigrationGenerator._plan_table_renamed,
    ChangeType.COLUMN_ADDED: MigrationGenerator._plan_column_added,
    ChangeType.COLUMN_REMOVED: MigrationGenerator._plan_column_removed,
    ChangeType.COLUMN_RENAMED: MigrationGenerator._plan_column_renamed,
    ChangeType.TYPE_CHANGED: MigrationGenerator._plan_type_changed,
    ChangeType.NULLABILITY_CHANGED: MigrationGenerator._plan_nullability_changed,
    ChangeType.PRIMARY_KEY_CHANGED: MigrationGenerator._plan_primary_key_changed,
    ChangeType.FOREIGN_KEY_CHANGED: MigrationGenerator._plan_foreign_key_changed,
    ChangeType.DEFAULT_CHANGED: MigrationGenerator._plan_default_changed,
    ChangeType.CONSTRAINT_CHANGED: MigrationGenerator._plan_constraint_changed,
}


# --------------------------------------------------------------------------- #
# Shared helpers (also used by the rollback generator)
# --------------------------------------------------------------------------- #


def ordered_changes(diff: SchemaDiff) -> list[SchemaChange]:
    """Return the diff's changes in canonical migration-planning order.

    The rollback generator walks the same order backwards, which is what makes
    "the rollback is the migration reversed" a structural property rather than a
    claim.
    """
    return sorted(
        diff.changes,
        key=lambda c: (
            c.table.lower(),
            _CHANGE_ORDER_RANK.get(c.change_type, 99),
            (c.column or "").lower(),
        ),
    )


def _renamed_from(change: SchemaChange) -> str | None:
    """Return the pre-change column name carried by a rename.

    `SchemaChange.column` holds the **new** name and `old_value` the **old** one.
    Every generated statement resolves the old name through this function so the
    convention is asserted in exactly one place.
    """
    old = str(change.old_value or "").strip()
    if not old or old.lower() == (change.column or "").lower():
        return None
    return old


def _companion_type(
    diff: SchemaDiff, table: str, column: str, *, new: bool
) -> str | None:
    """Return the type recorded by the TYPE_CHANGED companion of a rename."""
    for change in diff.changes:
        if (
            change.change_type is ChangeType.TYPE_CHANGED
            and change.table.lower() == table.lower()
            and (change.column or "").lower() == column.lower()
        ):
            value = change.new_value if new else change.old_value
            if value:
                return str(value)
    return None


def _safe_version(catalog: Catalog, name: str) -> SchemaVersion | None:
    """Return a schema version from the catalog, or None when absent."""
    version = catalog.schema_versions.get(name)
    if version is None:
        version = catalog.schema_versions.get(name.lower())
    return version


def _column_ddl(column: ColumnDefinition) -> str:
    """Render one column's DDL fragment for a CREATE TABLE statement."""
    parts = [ident(column.name), column.data_type.strip().upper()]
    if not column.nullable:
        parts.append("NOT NULL")
    if column.default:
        parts.append(f"DEFAULT {column.default}")
    if column.unique and not column.primary_key:
        parts.append("UNIQUE")
    return " ".join(parts)


def _change_summary(diff: SchemaDiff) -> str:
    """One clause naming what actually changed, for notification bodies."""
    clauses: list[str] = []
    for change in ordered_changes(diff):
        if change.change_type is ChangeType.COLUMN_RENAMED:
            old = _renamed_from(change)
            if old:
                clauses.append(
                    f"{change.table}.{old} is renamed to {change.table}.{change.column}"
                )
        elif change.change_type is ChangeType.COLUMN_REMOVED:
            clauses.append(f"{change.target} is dropped")
        elif change.change_type is ChangeType.TABLE_REMOVED:
            clauses.append(f"table {change.table} is dropped")
        elif change.change_type is ChangeType.TYPE_CHANGED:
            clauses.append(
                f"{change.target} changes type from {change.old_value} to {change.new_value}"
            )
        if len(clauses) == 4:
            break
    if not clauses:
        return f"{len(diff.changes)} change(s), none of them destructive"
    remaining = len(diff.changes) - len(clauses)
    text = "; ".join(clauses)
    return text + (f"; plus {remaining} further change(s)" if remaining > 0 else "")
