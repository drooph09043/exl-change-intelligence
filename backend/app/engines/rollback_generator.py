"""Deterministic rollback planning: the migration, inverted.

`MigrationGenerator` says how to ship a change with zero downtime by planning
it in three phases -- expand, migrate, contract. This module says how to undo
it, and it does so by walking the *same* diff in the *opposite* direction: for
every `SchemaChange` the migration planned forward, this generator plans the
matching undo, and changes are visited in the reverse of the order the
migration used (`app.engines.migration_generator.ordered_changes`, reversed).

Within a single change the sub-steps are also reverse-ordered relative to the
migration's own expand -> migrate -> contract sequence, which is what makes
the plan safe to execute top to bottom: a renamed column's data is recovered
from the *new* name before the new column is dropped, a dropped table is
restored from its snapshot before the snapshot is discarded, and so on. Every
generated statement is written defensively (`IF EXISTS`, idempotent updates)
because a rollback may be invoked after the migration completed in full, after
it stopped partway through the migrate phase, or -- in the worst case -- after
its irreversible contract step already ran.

That last case is the one honesty requires calling out explicitly: dropping a
column or a table destroys data no SQL statement can bring back exactly.
`point_of_no_return` names the first such step from the *migration* plan
itself (its `reversible` flag is authoritative), and `data_loss_risk` is set
from the same lossy-transform analysis `MigrationGenerator` uses for the
age -> birth_date style renames, so a rollback plan never quietly implies a
recovery that the underlying transformation cannot actually deliver.

This module never receives the `Catalog`: everything it needs -- old and new
types, table and column names -- is already carried on the `SchemaDiff` itself
(a rename's companion `TYPE_CHANGED` entry, a removed column's `old_value`),
which keeps this generator exactly as deterministic and offline-safe as the
one it inverts.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.domain.enums import ChangeType, RiskLevel
from app.domain.models import (
    MigrationPlan,
    RollbackPlan,
    RollbackStep,
    SchemaChange,
    SchemaDiff,
)
from app.engines.migration_generator import (
    MigrationGenerator,
    _companion_type,
    _renamed_from,
    ident,
    literal,
    ordered_changes,
    resolve_transform,
    type_family,
)

logger = get_logger(__name__)

__all__ = ["RollbackGenerator"]


# --------------------------------------------------------------------------- #
# Internal planning state
# --------------------------------------------------------------------------- #


@dataclass
class _Draft:
    """One rollback step before global numbering has been applied."""

    title: str
    description: str
    sql: str | None = None
    verification: str | None = None
    estimated_duration_minutes: int = 5


@dataclass
class _Ctx:
    """Everything the per-change handlers need, accumulated in call order."""

    diff: SchemaDiff
    migration: MigrationPlan
    drafts: list[_Draft] = field(default_factory=list)
    handled_pk_tables: set[str] = field(default_factory=set)
    lossy_notes: list[str] = field(default_factory=list)

    def add(self, draft: _Draft) -> None:
        """Append a drafted step in execution order."""
        self.drafts.append(draft)


# --------------------------------------------------------------------------- #
# Generator
# --------------------------------------------------------------------------- #


class RollbackGenerator:
    """Turns a `SchemaDiff` and its `MigrationPlan` into a `RollbackPlan`."""

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialise the generator.

        Args:
            settings: Settings override, primarily for tests. Supplies the
                fallback deprecation window when a migration plan omits one.
        """
        self._settings = settings or get_settings()

    # -- public API --------------------------------------------------------- #

    def generate(self, diff: SchemaDiff, migration: MigrationPlan) -> RollbackPlan:
        """Return the rollback plan that undoes `migration`.

        Args:
            diff: The schema changes the migration shipped.
            migration: The forward migration plan being reversed. Its per-step
                `reversible` flags drive `point_of_no_return` and its
                `deprecation_window_days` seeds one of the rollback triggers.

        Returns:
            A `RollbackPlan` whose steps are the inverse of `migration`,
            ordered so that data is recovered from wherever the migration
            last put it before the structures holding it are removed.
        """
        ctx = _Ctx(diff=diff, migration=migration)
        absorbed = MigrationGenerator._absorbed_type_changes(diff)

        for change in reversed(ordered_changes(diff)):
            if id(change) in absorbed:
                continue
            handler = self._HANDLERS.get(change.change_type)
            if handler is None:  # pragma: no cover - enums are exhaustive
                logger.warning("No rollback handler for %s", change.change_type)
                continue
            handler(self, ctx, change)

        steps = [
            RollbackStep(
                order=order,
                title=draft.title,
                description=draft.description,
                sql=draft.sql,
                verification=draft.verification,
            )
            for order, draft in enumerate(ctx.drafts, start=1)
        ]
        point_of_no_return = self._point_of_no_return(migration)
        data_loss_risk = self._data_loss_risk(diff)
        plan = RollbackPlan(
            strategy=f"{migration.strategy}_rollback" if migration.strategy else "manual_rollback",
            summary=self._summary(diff, migration, steps, data_loss_risk, point_of_no_return),
            steps=steps,
            triggers=self._triggers(diff, migration),
            data_loss_risk=data_loss_risk,
            estimated_duration_minutes=sum(d.estimated_duration_minutes for d in ctx.drafts),
            point_of_no_return=point_of_no_return,
        )
        logger.info(
            "rollback_plan_generated",
            extra={
                "from_version": diff.from_version,
                "to_version": diff.to_version,
                "steps": len(plan.steps),
                "data_loss_risk": data_loss_risk.value,
            },
        )
        return plan

    # -- plan-level derivations ---------------------------------------------- #

    @staticmethod
    def _point_of_no_return(migration: MigrationPlan) -> str | None:
        """Name the first migration step that cannot be exactly undone.

        Args:
            migration: The forward plan; `MigrationStep.reversible` is
                authoritative -- this generator does not re-derive it.

        Returns:
            A human-readable pointer to that step, or None when every step in
            the migration is reversible.
        """
        irreversible = sorted(
            (s for s in migration.steps if not s.reversible), key=lambda s: s.order
        )
        if not irreversible:
            return None
        first = irreversible[0]
        return (
            f"Step {first.order} of the migration ({first.title}) is irreversible "
            f"once it runs; only a best-effort, potentially lossy recovery is "
            f"possible after that point."
        )

    @staticmethod
    def _data_loss_risk(diff: SchemaDiff) -> RiskLevel:
        """Assess how much of the change can genuinely be undone.

        Mirrors the lossy-transform analysis in `MigrationGenerator`: a rename
        whose inverse cannot reproduce the original values exactly (the
        headline `age` -> `birth_date` case) can never be a clean rollback, so
        it is scored HIGH even though a dual-write trigger keeps it
        recoverable in principle. Dropped tables and non-bidirectional casts
        are scored CRITICAL because there is no live column left to recover
        from at all.
        """
        table_dropped = False
        column_dropped = False
        lossy_bidirectional = False
        lossy_one_way = False
        # A rename that also changes representation carries a companion
        # TYPE_CHANGED entry under the *new* column name (see
        # `MigrationGenerator._absorbed_type_changes`); it is scored as part of
        # the rename below and must not be re-scored here under the wrong
        # column identity, which would misclassify e.g. age -> birth_date as a
        # same-name INTEGER -> DATE cast instead of the rename it actually is.
        absorbed = MigrationGenerator._absorbed_type_changes(diff)

        for change in diff.changes:
            if change.change_type is ChangeType.TABLE_REMOVED:
                table_dropped = True
            elif change.change_type is ChangeType.COLUMN_REMOVED:
                column_dropped = True
            elif change.change_type is ChangeType.COLUMN_RENAMED:
                new_col = change.column or ""
                old_col = _renamed_from(change) or ""
                old_type = _companion_type(diff, change.table, new_col, new=False) or "TEXT"
                new_type = _companion_type(diff, change.table, new_col, new=True) or "TEXT"
                transform = resolve_transform(old_col, old_type, new_col, new_type)
                if transform.lossy:
                    if transform.bidirectional:
                        lossy_bidirectional = True
                    else:
                        lossy_one_way = True
            elif change.change_type is ChangeType.TYPE_CHANGED and id(change) not in absorbed:
                transform = resolve_transform(
                    change.column or "",
                    str(change.old_value or "TEXT"),
                    change.column or "",
                    str(change.new_value or "TEXT"),
                )
                if transform.lossy:
                    if transform.bidirectional:
                        lossy_bidirectional = True
                    else:
                        lossy_one_way = True

        if table_dropped or lossy_one_way:
            return RiskLevel.CRITICAL
        if column_dropped or lossy_bidirectional:
            return RiskLevel.HIGH
        if diff.has_breaking_changes:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    @staticmethod
    def _summary(
        diff: SchemaDiff,
        migration: MigrationPlan,
        steps: list[RollbackStep],
        data_loss_risk: RiskLevel,
        point_of_no_return: str | None,
    ) -> str:
        """Compose the one-paragraph plan summary."""
        headline = (
            f"Reversal plan for {diff.from_version} -> {diff.to_version}: {len(steps)} "
            f"step(s) undoing the {migration.strategy} migration in reverse order."
        )
        if data_loss_risk in (RiskLevel.HIGH, RiskLevel.CRITICAL):
            headline += f" Data-loss risk is assessed as {data_loss_risk.value.upper()}."
        if point_of_no_return:
            headline += f" {point_of_no_return}"
        else:
            headline += " Every step in the underlying migration is cleanly reversible."
        return headline

    @staticmethod
    def _triggers(diff: SchemaDiff, migration: MigrationPlan) -> list[str]:
        """Return the operational conditions that should initiate a rollback."""
        window_days = migration.deprecation_window_days or get_settings().default_deprecation_window_days
        triggers = [
            "Automated post-deploy smoke tests fail against any table this change touched.",
            "Error rate or latency on an impacted downstream service spikes within the "
            "first hour after the migrate phase completes.",
            f"A required approver requests a rollback before the {window_days}-day "
            f"deprecation window closes.",
        ]
        if diff.has_breaking_changes:
            triggers.append(
                "A downstream owner reports missing, null, or incorrect values in a "
                "column this change touched."
            )
        return triggers

    # -- change handlers ------------------------------------------------------ #

    def _plan_column_renamed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a renamed column: recover the old name, then remove the new one.

        Mirrors `MigrationGenerator._plan_column_renamed` in reverse. The
        recovery step runs first because it reads the *new* column's data;
        everything installed to support the transition (compatibility view,
        dual-write trigger, backfill index) is torn down next; the new column
        itself is dropped last, once nothing still depends on it.
        """
        table = change.table
        new_col = change.column or ""
        old_col = _renamed_from(change) or ""
        if not old_col or not new_col:  # pragma: no cover - malformed diff
            logger.warning("Rename on %s is missing a name; skipping", change.target)
            return

        old_type = _companion_type(ctx.diff, table, new_col, new=False) or "TEXT"
        new_type = _companion_type(ctx.diff, table, new_col, new=True) or "TEXT"
        transform = resolve_transform(old_col, old_type, new_col, new_type)
        if transform.lossy:
            ctx.lossy_notes.append(
                f"{table}.{new_col} -> {table}.{old_col}: {transform.loss_note}"
            )

        t, old_c, new_c = ident(table), ident(old_col), ident(new_col)
        view = ident(f"{table}_{ctx.diff.from_version}_compat")
        sync_fn = ident(f"{table}_sync_{old_col}_{new_col}"[:57])
        trigger = ident(f"trg_{table}_sync_{old_col}_{new_col}"[:60])
        index_name = ident(f"ix_{table}_{new_col}_backfill"[:60])

        ctx.add(
            _Draft(
                title=f"Recover {table}.{old_col} if it was already dropped",
                description=(
                    f"Undoes the migration's point of no return. {transform.note} "
                    + (f"{transform.loss_note} " if transform.lossy else "")
                    + f"If the contract phase never ran, {old_c} still exists and this "
                    f"step is a harmless no-op."
                ),
                sql=(
                    f"ALTER TABLE {t}\n"
                    f"    ADD COLUMN IF NOT EXISTS {old_c} {old_type.strip().upper()};\n\n"
                    f"UPDATE {t}\n"
                    f"SET {old_c} = {transform.inverse_sql(new_c)}\n"
                    f"WHERE {old_c} IS NULL AND {new_c} IS NOT NULL;"
                ),
                verification=(
                    f"SELECT COUNT(*) AS still_missing FROM {t}\n"
                    f"WHERE {old_c} IS NULL AND {new_c} IS NOT NULL;"
                ),
                estimated_duration_minutes=30,
            )
        )
        ctx.add(
            _Draft(
                title=f"Drop the {view} compatibility view",
                description=(
                    f"Removes the {ctx.diff.from_version} compatibility view published "
                    f"during the migrate phase; safe to run even if it was never created."
                ),
                sql=f"DROP VIEW IF EXISTS {view};",
                verification=f"SELECT to_regclass({literal(str(view))}) IS NULL AS dropped;",
                estimated_duration_minutes=1,
            )
        )
        if transform.bidirectional:
            ctx.add(
                _Draft(
                    title=f"Remove the dual-write trigger and backfill index on {table}",
                    description=(
                        f"Undoes the expand-phase trigger that kept {old_col} and "
                        f"{new_col} in sync. Must run before {new_col} is dropped, or an "
                        f"in-flight write would try to sync into a column that no longer "
                        f"exists."
                    ),
                    sql=(
                        f"DROP TRIGGER IF EXISTS {trigger} ON {t};\n"
                        f"DROP FUNCTION IF EXISTS {sync_fn}();\n"
                        f"DROP INDEX CONCURRENTLY IF EXISTS {index_name};"
                    ),
                    verification=(
                        f"SELECT COUNT(*) AS remaining_triggers FROM pg_trigger\n"
                        f"WHERE tgrelid = {literal(table)}::regclass AND NOT tgisinternal;"
                    ),
                    estimated_duration_minutes=2,
                )
            )
        ctx.add(
            _Draft(
                title=f"Drop {table}.{new_col}",
                description=(
                    f"Removes the replacement column added by the expand phase, "
                    f"returning the table to its {ctx.diff.from_version} shape. Run last, "
                    f"after {old_col} has been recovered from it above."
                ),
                sql=f"ALTER TABLE {t}\n    DROP COLUMN IF EXISTS {new_c};",
                verification=(
                    f"SELECT COUNT(*) AS should_be_zero FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(new_col)};"
                ),
                estimated_duration_minutes=2,
            )
        )

    def _plan_column_added(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo an added column: relax any NOT NULL, then drop it."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        ctx.add(
            _Draft(
                title=f"Relax NOT NULL on {table}.{column} if it was enforced",
                description=(
                    "Idempotent even if the constraint was never applied; must run "
                    "before the column is dropped so a partially-completed migration "
                    "cannot leave writes failing mid-rollback."
                ),
                sql=f"ALTER TABLE {t} ALTER COLUMN {c} DROP NOT NULL;",
                verification=(
                    f"SELECT is_nullable FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
                estimated_duration_minutes=1,
            )
        )
        ctx.add(
            _Draft(
                title=f"Drop {table}.{column}",
                description=(
                    "Removes the column this change introduced. Irreversible for any "
                    "value written into it since deploy -- archive first if that data "
                    "matters."
                ),
                sql=f"ALTER TABLE {t}\n    DROP COLUMN IF EXISTS {c};",
                verification=(
                    f"SELECT COUNT(*) AS should_be_zero FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
                estimated_duration_minutes=2,
            )
        )

    def _plan_column_removed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a dropped column by restoring it from the migration's archive."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        old_type = str(change.old_value or "TEXT")
        t, c = ident(table), ident(column)
        archive = ident(f"{table}_{column}_archive"[:60])
        ctx.lossy_notes.append(
            f"{table}.{column} was dropped; restoring it depends entirely on {archive} "
            f"and only recovers rows captured before the snapshot was taken."
        )
        ctx.add(
            _Draft(
                title=f"Restore {table}.{column} from {archive} if it was already dropped",
                description=(
                    f"Recreates the column and repopulates it from the pre-drop "
                    f"snapshot. Any row written after the snapshot -- or after the "
                    f"drop, if the table kept accepting writes -- is not recoverable "
                    f"this way."
                ),
                sql=(
                    f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c} {old_type.strip().upper()};\n\n"
                    f"-- Replace ctid with the table's real primary key if the archive was\n"
                    f"-- keyed on one; ctid is only stable for the duration of a statement.\n"
                    f"UPDATE {t} AS tgt\n"
                    f"SET {c} = src.{c}\n"
                    f"FROM {archive} AS src\n"
                    f"WHERE src.row_key = tgt.ctid AND tgt.{c} IS NULL;"
                ),
                verification=f"SELECT COUNT(*) AS still_null FROM {t} WHERE {c} IS NULL;",
                estimated_duration_minutes=30,
            )
        )
        ctx.add(
            _Draft(
                title=f"Retire the {archive} archive table",
                description=(
                    "Optional cleanup once the restore has been verified in "
                    "production; keep it longer if you are not yet confident."
                ),
                sql=f"DROP TABLE IF EXISTS {archive};",
                verification=f"SELECT to_regclass({literal(str(archive))}) IS NULL AS dropped;",
                estimated_duration_minutes=1,
            )
        )

    def _plan_table_added(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a new table by dropping it outright."""
        table = str(change.new_value or change.table)
        t = ident(table)
        ctx.add(
            _Draft(
                title=f"Drop table {table}",
                description=(
                    "Reverses the additive CREATE TABLE from the expand phase. Safe "
                    "as long as nothing has come to depend on the new table since it "
                    "was created; CASCADE removes any such dependency along with it, "
                    "so review what it reports before running."
                ),
                sql=f"DROP TABLE IF EXISTS {t} CASCADE;",
                verification=f"SELECT to_regclass({literal(table)}) IS NULL AS dropped;",
                estimated_duration_minutes=2,
            )
        )

    def _plan_table_removed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a dropped table by restoring it from the migration's snapshot."""
        table = change.table
        t = ident(table)
        archive = ident(f"{table}_archive_{ctx.diff.from_version}"[:60])
        ctx.lossy_notes.append(
            f"Table {table} was dropped; restoring it from {archive} recovers rows "
            f"but not indexes, constraints, or grants, and nothing written after the "
            f"snapshot was taken."
        )
        ctx.add(
            _Draft(
                title=f"Restore table {table} from {archive} if it was already dropped",
                description=(
                    f"Recreates the table with its pre-drop data. Primary keys, "
                    f"foreign keys, indexes and grants are not part of the snapshot "
                    f"and must be reapplied from the {ctx.diff.from_version} schema "
                    f"definition."
                ),
                sql=f"CREATE TABLE IF NOT EXISTS {t} AS TABLE {archive};",
                verification=f"SELECT COUNT(*) AS restored_rows FROM {t};",
                estimated_duration_minutes=20,
            )
        )
        ctx.add(
            _Draft(
                title=f"Restore access to {table}",
                description=(
                    "Undoes the REVOKE ALL issued while the table was being "
                    "deprecated. Replace with the grants your access-control system "
                    "actually expects; PUBLIC SELECT is a conservative default."
                ),
                sql=f"GRANT SELECT ON TABLE {t} TO PUBLIC;",
                verification=None,
                estimated_duration_minutes=1,
            )
        )
        ctx.add(
            _Draft(
                title=f"Retire the {archive} snapshot",
                description="Optional cleanup once the restored table has been verified.",
                sql=f"DROP TABLE IF EXISTS {archive};",
                verification=f"SELECT to_regclass({literal(str(archive))}) IS NULL AS dropped;",
                estimated_duration_minutes=1,
            )
        )

    def _plan_table_renamed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a table rename: restore the compatibility view, then the name."""
        old_table = str(change.old_value or change.table)
        new_table = str(change.new_value or change.table)
        old_t, new_t = ident(old_table), ident(new_table)
        ctx.add(
            _Draft(
                title=f"Recreate the {old_table} compatibility view if it was dropped",
                description=(
                    "Undoes the contract-phase cleanup so the old name resolves "
                    "again while the rename itself is reverted."
                ),
                sql=f"CREATE OR REPLACE VIEW {old_t} AS SELECT * FROM {new_t};",
                verification=f"SELECT to_regclass({literal(old_table)}) IS NOT NULL AS view_present;",
                estimated_duration_minutes=1,
            )
        )
        ctx.add(
            _Draft(
                title=f"Rename {new_table} back to {old_table}",
                description=(
                    "Reverses the rename outright. Only safe if the table's shape "
                    "has not drifted since the rename -- reconcile any column added "
                    "or removed under the new name first."
                ),
                sql=(
                    f"BEGIN;\n"
                    f"DROP VIEW IF EXISTS {old_t};\n"
                    f"ALTER TABLE {new_t} RENAME TO {old_t};\n"
                    f"COMMIT;"
                ),
                verification=(
                    f"SELECT to_regclass({literal(old_table)}) IS NOT NULL AS restored,\n"
                    f"       to_regclass({literal(new_table)}) IS NULL AS new_name_gone;"
                ),
                estimated_duration_minutes=2,
            )
        )

    def _plan_type_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a type change, mirroring whichever path the migration took."""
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
                    title=f"Narrow {table}.{column} back to {old_type}",
                    description=(
                        f"Reverses the in-place widen. {transform.note} Any value "
                        f"written since the widen that no longer fits {old_type} will "
                        f"be rejected by this ALTER; reconcile it first."
                    ),
                    sql=(
                        f"SET lock_timeout = '5s';\n"
                        f"ALTER TABLE {t}\n"
                        f"    ALTER COLUMN {c} TYPE {old_type.strip().upper()}\n"
                        f"    USING {transform.inverse_sql(c)};"
                    ),
                    verification=(
                        f"SELECT data_type FROM information_schema.columns\n"
                        f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                    ),
                    estimated_duration_minutes=20,
                )
            )
            return

        shadow = ident(f"{column}_new"[:60])
        legacy = ident(f"{column}_legacy")
        ctx.lossy_notes.append(
            f"{table}.{column} changed type {old_type} -> {new_type} via a "
            f"shadow-column swap; reversing it depends on {legacy} still being present."
        )
        ctx.add(
            _Draft(
                title=f"Swap {table}.{column} back to its original type if the swap already ran",
                description=(
                    f"Undoes the contract-phase swap by renaming the columns back. "
                    f"Only works while {legacy} still holds the original {old_type} "
                    f"values; if it was already dropped as follow-up cleanup, the "
                    f"original values are gone."
                ),
                sql=(
                    f"BEGIN;\n"
                    f"ALTER TABLE {t} RENAME COLUMN {c} TO {shadow};\n"
                    f"ALTER TABLE {t} RENAME COLUMN {legacy} TO {c};\n"
                    f"COMMIT;"
                ),
                verification=(
                    f"SELECT data_type FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
                estimated_duration_minutes=2,
            )
        )
        ctx.add(
            _Draft(
                title=f"Drop the {shadow} shadow column",
                description="Cleanup once the reversal has been verified in production.",
                sql=f"ALTER TABLE {t}\n    DROP COLUMN IF EXISTS {shadow};",
                verification=None,
                estimated_duration_minutes=1,
            )
        )

    def _plan_nullability_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a NULL/NOT NULL change."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        tightened = str(change.new_value or "").upper().replace(" ", "") == "NOTNULL"

        if tightened:
            ctx.add(
                _Draft(
                    title=f"Allow NULL again on {table}.{column}",
                    description="Reverses the NOT NULL constraint this change added.",
                    sql=f"ALTER TABLE {t} ALTER COLUMN {c} DROP NOT NULL;",
                    verification=(
                        f"SELECT is_nullable FROM information_schema.columns\n"
                        f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                    ),
                    estimated_duration_minutes=1,
                )
            )
            return

        ctx.lossy_notes.append(
            f"{table}.{column} was relaxed to allow NULL; reinstating NOT NULL will "
            f"fail on any row that used the relaxed constraint to store NULL, and "
            f"those rows must be backfilled with a real value first."
        )
        ctx.add(
            _Draft(
                title=f"Backfill NULLs before reinstating NOT NULL on {table}.{column}",
                description=(
                    "The constraint cannot be reapplied while NULLs remain; replace "
                    "the placeholder with the agreed backfill value."
                ),
                sql=(
                    f"UPDATE {t} SET {c} = '<REPLACE WITH THE AGREED BACKFILL VALUE>'\n"
                    f"WHERE {c} IS NULL;"
                ),
                verification=f"SELECT COUNT(*) AS remaining FROM {t} WHERE {c} IS NULL;",
                estimated_duration_minutes=25,
            )
        )
        ctx.add(
            _Draft(
                title=f"Reinstate NOT NULL on {table}.{column}",
                description=(
                    "Mirrors the original NOT VALID / VALIDATE / SET NOT NULL "
                    "sequence so the table is never fully locked for a scan."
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
                verification=(
                    f"SELECT is_nullable FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
                estimated_duration_minutes=5,
            )
        )

    def _plan_default_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a default-value change."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        old_default = change.old_value
        sql = (
            f"ALTER TABLE {t} ALTER COLUMN {c} SET DEFAULT {old_default};"
            if old_default
            else f"ALTER TABLE {t} ALTER COLUMN {c} DROP DEFAULT;"
        )
        ctx.add(
            _Draft(
                title=f"Restore the previous default on {table}.{column}",
                description=(
                    f"Catalog-only change back to {old_default or 'no default'}. Rows "
                    f"already inserted under the new default keep their stored values."
                ),
                sql=sql,
                verification=(
                    f"SELECT column_default FROM information_schema.columns\n"
                    f"WHERE table_name = {literal(table)} AND column_name = {literal(column)};"
                ),
                estimated_duration_minutes=1,
            )
        )

    def _plan_constraint_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a UNIQUE constraint being added or removed."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        constraint = ident(f"uq_{table}_{column}"[:60])
        adding = "true" in str(change.new_value).lower()

        if adding:
            ctx.add(
                _Draft(
                    title=f"Drop the UNIQUE constraint on {table}.{column}",
                    description="Reverses the constraint this change added.",
                    sql=f"ALTER TABLE {t}\n    DROP CONSTRAINT IF EXISTS {constraint};",
                    verification=(
                        f"SELECT COUNT(*) AS should_be_zero FROM pg_constraint\n"
                        f"WHERE conrelid = {literal(table)}::regclass AND conname = {literal(constraint)};"
                    ),
                    estimated_duration_minutes=1,
                )
            )
            return

        ctx.add(
            _Draft(
                title=f"Rebuild the UNIQUE constraint on {table}.{column}",
                description=(
                    "Reverses the drop. Duplicate values introduced while the "
                    "constraint was absent will make this fail and must be resolved "
                    "first."
                ),
                sql=(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {constraint}\n"
                    f"    ON {t} ({c});\n\n"
                    f"ALTER TABLE {t}\n"
                    f"    ADD CONSTRAINT {constraint} UNIQUE USING INDEX {constraint};"
                ),
                verification=(
                    f"SELECT conname FROM pg_constraint\n"
                    f"WHERE conrelid = {literal(table)}::regclass AND conname = {literal(constraint)};"
                ),
                estimated_duration_minutes=15,
            )
        )

    def _plan_foreign_key_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a foreign key being introduced, retargeted or removed."""
        table, column = change.table, change.column or ""
        if not column:  # pragma: no cover - malformed diff
            return
        t, c = ident(table), ident(column)
        constraint = ident(f"fk_{table}_{column}"[:60])
        old_target = str(change.old_value or "").strip()
        new_target = str(change.new_value or "").strip()

        if new_target and "." in new_target:
            if old_target and "." in old_target:
                ref_table, ref_column = old_target.split(".", 1)
                ctx.add(
                    _Draft(
                        title=f"Restore the foreign key on {table}.{column} to {old_target}",
                        description=(
                            "Reverses a retarget by dropping the new foreign key and "
                            "re-establishing the previous one."
                        ),
                        sql=(
                            f"ALTER TABLE {t}\n    DROP CONSTRAINT IF EXISTS {constraint};\n\n"
                            f"ALTER TABLE {t}\n"
                            f"    ADD CONSTRAINT {constraint}\n"
                            f"    FOREIGN KEY ({c}) REFERENCES {ident(ref_table)} ({ident(ref_column)})\n"
                            f"    NOT VALID;\n\n"
                            f"ALTER TABLE {t}\n    VALIDATE CONSTRAINT {constraint};"
                        ),
                        verification=(
                            f"SELECT confrelid::regclass FROM pg_constraint "
                            f"WHERE conname = {literal(constraint)};"
                        ),
                        estimated_duration_minutes=15,
                    )
                )
            else:
                ctx.add(
                    _Draft(
                        title=f"Drop the foreign key on {table}.{column}",
                        description="Reverses a foreign key that this change introduced.",
                        sql=f"ALTER TABLE {t}\n    DROP CONSTRAINT IF EXISTS {constraint};",
                        verification=(
                            f"SELECT COUNT(*) AS should_be_zero FROM pg_constraint\n"
                            f"WHERE conname = {literal(constraint)};"
                        ),
                        estimated_duration_minutes=1,
                    )
                )
            return

        if old_target and "." in old_target:
            ref_table, ref_column = old_target.split(".", 1)
            ctx.add(
                _Draft(
                    title=f"Recreate the foreign key on {table}.{column}",
                    description=(
                        "Reverses a foreign key that this change dropped. Orphan rows "
                        "written while the constraint was absent must be reconciled "
                        "before this validates."
                    ),
                    sql=(
                        f"ALTER TABLE {t}\n"
                        f"    ADD CONSTRAINT {constraint}\n"
                        f"    FOREIGN KEY ({c}) REFERENCES {ident(ref_table)} ({ident(ref_column)})\n"
                        f"    NOT VALID;\n\n"
                        f"ALTER TABLE {t}\n    VALIDATE CONSTRAINT {constraint};"
                    ),
                    verification=(
                        f"SELECT convalidated FROM pg_constraint WHERE conname = {literal(constraint)};"
                    ),
                    estimated_duration_minutes=15,
                )
            )

    def _plan_primary_key_changed(self, ctx: _Ctx, change: SchemaChange) -> None:
        """Undo a primary key swap, once per table.

        `SchemaChange` records only which single column's PK membership
        flipped, not the full composite key. This handler recovers as much as
        the diff can support and leaves an explicit placeholder when it can't.
        """
        table = change.table
        if table in ctx.handled_pk_tables:
            return
        ctx.handled_pk_tables.add(table)

        related = [
            c
            for c in ctx.diff.changes
            if c.change_type is ChangeType.PRIMARY_KEY_CHANGED and c.table == table
        ]
        old_pk_columns = [c.column for c in related if str(c.old_value).lower() == "true" and c.column]
        t = ident(table)
        pkey = ident(f"{table}_pkey")

        if old_pk_columns:
            columns_sql = ", ".join(ident(name) for name in old_pk_columns)
            sql = (
                f"SET lock_timeout = '5s';\n"
                f"BEGIN;\n"
                f"ALTER TABLE {t} DROP CONSTRAINT IF EXISTS {pkey};\n"
                f"ALTER TABLE {t}\n"
                f"    ADD CONSTRAINT {pkey} PRIMARY KEY ({columns_sql});\n"
                f"COMMIT;"
            )
            note = f"Restores the primary key to ({columns_sql})."
        else:
            sql = (
                f"-- The diff only records which column(s) left the primary key, not\n"
                f"-- the full original definition. Confirm the {ctx.diff.from_version}\n"
                f"-- key columns against the schema definition before running.\n"
                f"SET lock_timeout = '5s';\n"
                f"BEGIN;\n"
                f"ALTER TABLE {t} DROP CONSTRAINT IF EXISTS {pkey};\n"
                f"ALTER TABLE {t}\n"
                f"    ADD CONSTRAINT {pkey} PRIMARY KEY (<ORIGINAL KEY COLUMN(S)>);\n"
                f"COMMIT;"
            )
            note = (
                "The rollback cannot infer the full original key composition from "
                "the diff alone; fill in the placeholder before running."
            )

        ctx.add(
            _Draft(
                title=f"Swap the primary key on {table} back",
                description=(
                    f"Requires a brief ACCESS EXCLUSIVE lock, the same as the forward "
                    f"swap. {note} Every foreign key pointing at the new key must be "
                    f"re-pointed in the same transaction."
                ),
                sql=sql,
                verification=(
                    f"SELECT conname FROM pg_constraint\n"
                    f"WHERE conrelid = {literal(table)}::regclass AND contype = 'p';"
                ),
                estimated_duration_minutes=10,
            )
        )

    #: Dispatch table covering every member of `ChangeType`.
    _HANDLERS: dict[ChangeType, object] = {}


RollbackGenerator._HANDLERS = {
    ChangeType.TABLE_ADDED: RollbackGenerator._plan_table_added,
    ChangeType.TABLE_REMOVED: RollbackGenerator._plan_table_removed,
    ChangeType.TABLE_RENAMED: RollbackGenerator._plan_table_renamed,
    ChangeType.COLUMN_ADDED: RollbackGenerator._plan_column_added,
    ChangeType.COLUMN_REMOVED: RollbackGenerator._plan_column_removed,
    ChangeType.COLUMN_RENAMED: RollbackGenerator._plan_column_renamed,
    ChangeType.TYPE_CHANGED: RollbackGenerator._plan_type_changed,
    ChangeType.NULLABILITY_CHANGED: RollbackGenerator._plan_nullability_changed,
    ChangeType.PRIMARY_KEY_CHANGED: RollbackGenerator._plan_primary_key_changed,
    ChangeType.FOREIGN_KEY_CHANGED: RollbackGenerator._plan_foreign_key_changed,
    ChangeType.DEFAULT_CHANGED: RollbackGenerator._plan_default_changed,
    ChangeType.CONSTRAINT_CHANGED: RollbackGenerator._plan_constraint_changed,
}
