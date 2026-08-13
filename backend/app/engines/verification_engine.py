"""Verified Impact Engine: shadow lineage detection + executable impact proof.

Every impact assessment elsewhere in this platform trusts hand-maintained
`depends_on` metadata -- the catalog's own admitted weak point
(`docs/FUTURE_WORK.md`: "the catalog is hand-authored JSON"). This module
closes that trust gap with two independent, deterministic verification
layers. No LLM is involved, consistent with the platform's "engines never
call a language model" invariant.

1. `ShadowLineageDetector` (static) parses the real SQL every pipeline runs
   and the real formula every KPI computes, and diffs the columns actually
   touched against the columns declared in `depends_on`. An **undeclared**
   ("shadow") dependency is the dangerous unknown-unknown: a real consumer the
   graph doesn't know about. A **stale** declaration is metadata that no
   longer matches reality. The ratio of confirmed to (confirmed + undeclared +
   stale) is an asset's Lineage Trust Score.

2. `ExecutableProofEngine` (dynamic) actually runs each impacted pipeline's
   real, transpiled SQL against an ephemeral SQLite sandbox seeded from the
   shipped CSVs -- once before and once after the proposed change's
   destructive DDL -- and records the literal result. This turns "we predict
   this breaks" into "we ran it and it broke, here is the exact error."
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from app.core.logging import get_logger
from app.domain.catalog import Catalog, Dashboard, Pipeline
from app.domain.enums import AssetType
from app.domain.models import (
    ExecutionProof,
    ImpactedAsset,
    LineageVerification,
    SchemaDiff,
    ShadowDependency,
    VerificationReport,
)
from app.services import sandbox_db

logger = get_logger(__name__)

#: Every stored SQL string and KPI formula in the catalog is written in
#: Postgres-flavoured SQL (see `docs/ARCHITECTURE.md` §7).
_DIALECT = "postgres"


# --------------------------------------------------------------------------- #
# Shared SQL analysis
# --------------------------------------------------------------------------- #


def extract_column_references(sql: str) -> set[str]:
    """Extract every `table.column` reference a statement actually touches.

    Resolves `FROM`/`JOIN` aliases to real table names via a single pass over
    the parsed tree. Columns with no table qualifier and no resolvable single
    table in scope are dropped rather than guessed -- an unresolvable
    reference must never silently count as confirmed or as a false shadow
    dependency.

    Args:
        sql: A single Postgres-flavoured SQL statement.

    Returns:
        Lower-cased `table.column` strings.

    Raises:
        sqlglot.errors.ParseError | sqlglot.errors.TokenError: When `sql`
            cannot be parsed.
    """
    tree = sqlglot.parse_one(sql, read=_DIALECT)

    alias_map: dict[str, str] = {}
    for table in tree.find_all(exp.Table):
        if table.name:
            alias_map[table.alias or table.name] = table.name
    only_table = next(iter(alias_map.values())) if len(alias_map) == 1 else None

    refs: set[str] = set()
    for column in tree.find_all(exp.Column):
        if not column.name:
            continue
        table_ref = column.table
        if table_ref:
            resolved = alias_map.get(table_ref, table_ref)
        elif only_table:
            resolved = only_table
        else:
            continue
        refs.add(f"{resolved}.{column.name}".lower())
    return refs


def _declared_set(depends_on: list[str]) -> set[str]:
    return {d.strip().lower() for d in depends_on if d.strip()}


def _found_covers(declared: set[str], found_ref: str) -> bool:
    """Whether a declared dependency accounts for `found_ref`.

    A bare-table declaration (no dot) is treated as covering every column of
    that table, mirroring the hierarchical matching `app.domain.catalog`
    already uses for consumer lookups.
    """
    if found_ref in declared:
        return True
    table = found_ref.split(".", 1)[0]
    return table in declared


def _declared_is_satisfied(declared_entry: str, found: set[str]) -> bool:
    """Whether a declared dependency is backed by something the SQL touches."""
    if "." not in declared_entry:
        return any(ref.startswith(f"{declared_entry}.") for ref in found)
    return declared_entry in found


def _verify_asset(
    asset_id: str, asset_name: str, sql: str | None, depends_on: list[str]
) -> LineageVerification:
    """Verify one asset's declared dependencies against its real SQL."""
    declared = _declared_set(depends_on)

    if not sql or not sql.strip():
        return LineageVerification(
            asset_id=asset_id,
            asset_name=asset_name,
            confirmed=sorted(declared),
            trust_score=100.0,
            parsed=False,
            note="No SQL or formula is on file for this asset; declared dependencies "
            "could not be independently verified.",
        )

    try:
        found = extract_column_references(sql)
    except (ParseError, TokenError) as exc:
        logger.warning(
            "shadow_lineage_parse_failed", extra={"asset": asset_id, "error": str(exc)}
        )
        return LineageVerification(
            asset_id=asset_id,
            asset_name=asset_name,
            confirmed=sorted(declared),
            trust_score=100.0,
            parsed=False,
            note=f"SQL could not be parsed for verification: {exc}",
        )

    confirmed = sorted(ref for ref in found if _found_covers(declared, ref))
    undeclared = sorted(ref for ref in found if not _found_covers(declared, ref))
    stale = sorted(entry for entry in declared if not _declared_is_satisfied(entry, found))

    shadow_dependencies = [
        ShadowDependency(
            asset_id=asset_id,
            reference=ref,
            kind="undeclared",
            detail=f"{asset_name} reads {ref} in its real SQL, but it is not declared in "
            "metadata -- an unknown-unknown consumer that a change to this column "
            "would silently break.",
        )
        for ref in undeclared
    ] + [
        ShadowDependency(
            asset_id=asset_id,
            reference=ref,
            kind="stale",
            detail=f"{asset_name} declares a dependency on {ref}, but its current SQL no "
            "longer references it -- the metadata has drifted from reality.",
        )
        for ref in stale
    ]

    denominator = len(confirmed) + len(undeclared) + len(stale)
    trust_score = 100.0 if denominator == 0 else round(100.0 * len(confirmed) / denominator, 1)

    return LineageVerification(
        asset_id=asset_id,
        asset_name=asset_name,
        confirmed=confirmed,
        shadow_dependencies=shadow_dependencies,
        trust_score=trust_score,
        parsed=True,
    )


class ShadowLineageDetector:
    """Static verification layer: real SQL/formulas vs. declared metadata."""

    def verify_pipelines(self, pipelines: list[Pipeline]) -> list[LineageVerification]:
        """Verify every pipeline's `depends_on` against its real stored SQL."""
        return [_verify_asset(p.id, p.name, p.sql, p.depends_on) for p in pipelines]

    def verify_kpis(self, dashboards: list[Dashboard]) -> list[LineageVerification]:
        """Verify every KPI's `depends_on` against its real formula.

        Formulas are bare expressions, not full queries, so each is wrapped in
        `SELECT ...` before parsing; every column in a formula is already
        written fully-qualified (`customers.age`, never an alias), so no
        `FROM` clause is needed to resolve it.
        """
        results: list[LineageVerification] = []
        for dashboard in dashboards:
            for kpi in dashboard.kpis:
                sql = f"SELECT {kpi.formula}" if kpi.formula else None
                results.append(_verify_asset(kpi.id, kpi.name, sql, kpi.depends_on))
        return results

    def verify(self, catalog: Catalog) -> list[LineageVerification]:
        """Verify every pipeline and every KPI in the catalog."""
        return self.verify_pipelines(catalog.pipelines) + self.verify_kpis(catalog.dashboards)


# --------------------------------------------------------------------------- #
# Executable proof
# --------------------------------------------------------------------------- #


class ExecutableProofEngine:
    """Dynamic verification layer: run real pipeline SQL against a sandbox."""

    def __init__(self, catalog: Catalog, seed_data_dir: Path) -> None:
        """Initialise the engine.

        Args:
            catalog: Loaded metadata catalog, source of pipeline SQL.
            seed_data_dir: Directory holding the `<table>.csv` seed files.
        """
        self._catalog = catalog
        self._seed_data_dir = seed_data_dir

    def prove(
        self, diff: SchemaDiff, impacted: list[ImpactedAsset]
    ) -> list[ExecutionProof]:
        """Run every impacted pipeline's real SQL before and after `diff`.

        Only pipelines are proven this way -- they are the assets with a
        full, runnable statement on file; dashboards and models carry
        expressions, not queries, and stay in the static layer.

        Every pipeline in one verification run shares the same baseline
        schema and the same proposed diff, so a single baseline sandbox and
        a single post-change sandbox are built once and reused across all of
        them, rather than rebuilt from the CSVs per pipeline.

        Args:
            diff: The proposed schema change.
            impacted: Output of `ImpactEngine.analyse` for the same diff.

        Returns:
            One `ExecutionProof` per impacted pipeline that has SQL on file.
        """
        pipeline_ids = sorted(
            {a.node.id for a in impacted if a.node.asset_type is AssetType.PIPELINE}
        )
        if not pipeline_ids:
            return []

        pipelines_by_id = {p.id: p for p in self._catalog.pipelines}
        baseline_version = self._catalog.baseline_version()

        baseline_conn = sandbox_db.build_sandbox(baseline_version, self._seed_data_dir)
        post_conn = sandbox_db.build_sandbox(baseline_version, self._seed_data_dir)
        sandbox_db.apply_schema_change(post_conn, diff)
        try:
            proofs: list[ExecutionProof] = []
            for pipeline_id in pipeline_ids:
                pipeline = pipelines_by_id.get(pipeline_id)
                if pipeline is None or not pipeline.sql:
                    continue
                proofs.append(self._prove_one(pipeline, baseline_conn, post_conn))
            return proofs
        finally:
            baseline_conn.close()
            post_conn.close()

    def _prove_one(
        self, pipeline: Pipeline, baseline_conn: sqlite3.Connection, post_conn: sqlite3.Connection
    ) -> ExecutionProof:
        """Run one pipeline's transpiled SQL against the shared before/after sandboxes."""
        assert pipeline.sql is not None, "caller must filter out pipelines with no SQL"
        try:
            transpiled = sqlglot.transpile(pipeline.sql, read=_DIALECT, write="sqlite")[0]
        except (ParseError, TokenError) as exc:
            message = f"Could not transpile SQL for the sandbox: {exc}"
            return ExecutionProof(
                pipeline_id=pipeline.id,
                pipeline_name=pipeline.name,
                transpiled_sql="",
                baseline_status="error",
                baseline_error=message,
                post_change_status="error",
                post_change_error=message,
                breaks=False,
                proof_summary=f"{pipeline.name}'s real SQL could not be run in the sandbox: {exc}",
            )

        baseline_status, baseline_rows, baseline_error = self._run(baseline_conn, transpiled)
        post_status, post_rows, post_error = self._run(post_conn, transpiled)

        breaks = baseline_status == "success" and post_status == "error"
        if breaks:
            summary = (
                f"Ran {pipeline.name}'s real SQL in a live sandbox: it succeeds today "
                f"({baseline_rows} row(s)) and fails after this change with a literal "
                f"database error: {post_error}"
            )
        elif post_status == "error":
            summary = (
                f"{pipeline.name}'s real SQL fails in the sandbox both before and after "
                f"this change ({post_error}); the change is not the cause."
            )
        else:
            summary = (
                f"Ran {pipeline.name}'s real SQL before and after this change: both "
                f"executions succeeded ({baseline_rows} vs {post_rows} row(s)), no runtime "
                "failure reproduced."
            )

        return ExecutionProof(
            pipeline_id=pipeline.id,
            pipeline_name=pipeline.name,
            transpiled_sql=transpiled,
            baseline_status=baseline_status,
            baseline_row_count=baseline_rows,
            baseline_error=baseline_error,
            post_change_status=post_status,
            post_change_row_count=post_rows,
            post_change_error=post_error,
            breaks=breaks,
            proof_summary=summary,
        )

    @staticmethod
    def _run(conn: sqlite3.Connection, transpiled_sql: str) -> tuple[str, int | None, str | None]:
        """Run `transpiled_sql` against an already-built sandbox connection.

        Returns:
            `(status, row_count, error)`, where `status` is `"success"` or
            `"error"`.
        """
        try:
            cursor = conn.execute(transpiled_sql)
            rows = cursor.fetchall()
            return "success", len(rows), None
        except sqlite3.Error as exc:
            return "error", None, str(exc)


# --------------------------------------------------------------------------- #
# Composition
# --------------------------------------------------------------------------- #


class VerificationEngine:
    """Composes the static and dynamic verification layers into one report."""

    def __init__(self, catalog: Catalog, seed_data_dir: Path) -> None:
        """Initialise the engine.

        Args:
            catalog: Loaded metadata catalog.
            seed_data_dir: Directory holding the `<table>.csv` seed files.
        """
        self._catalog = catalog
        self._shadow = ShadowLineageDetector()
        self._proof = ExecutableProofEngine(catalog, seed_data_dir)

    def verify(self, diff: SchemaDiff, impacted: list[ImpactedAsset]) -> VerificationReport:
        """Run both verification layers and assemble the combined report.

        Args:
            diff: The proposed schema change.
            impacted: Output of `ImpactEngine.analyse` for the same diff.

        Returns:
            A `VerificationReport` covering every pipeline and KPI in the
            catalog (static) plus every impacted pipeline (dynamic).
        """
        lineage_verifications = self._shadow.verify(self._catalog)
        execution_proofs = self._proof.prove(diff, impacted)

        shadow_count = sum(
            1
            for lv in lineage_verifications
            for sd in lv.shadow_dependencies
            if sd.kind == "undeclared"
        )
        stale_count = sum(
            1
            for lv in lineage_verifications
            for sd in lv.shadow_dependencies
            if sd.kind == "stale"
        )
        confirmed_breakages = sum(1 for proof in execution_proofs if proof.breaks)

        parsed_scores = [lv.trust_score for lv in lineage_verifications if lv.parsed]
        overall_trust_score = (
            round(sum(parsed_scores) / len(parsed_scores), 1) if parsed_scores else 100.0
        )

        logger.info(
            "verification_engine_complete",
            extra={
                "assets_verified": len(lineage_verifications),
                "shadow_dependencies": shadow_count,
                "stale_dependencies": stale_count,
                "pipelines_proven": len(execution_proofs),
                "confirmed_breakages": confirmed_breakages,
            },
        )

        return VerificationReport(
            lineage_verifications=lineage_verifications,
            execution_proofs=execution_proofs,
            overall_trust_score=overall_trust_score,
            shadow_dependency_count=shadow_count,
            stale_dependency_count=stale_count,
            confirmed_breakages=confirmed_breakages,
        )
