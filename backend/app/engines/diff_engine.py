"""Schema diff engine.

Compares two `SchemaVersion` snapshots and produces a normalised, ordered
`SchemaDiff`. The engine is deliberately deterministic and free of I/O so it can
be unit-tested exhaustively and reused by the CI webhook path, the REST API and
the AI agent layer alike.

Design notes
------------
The hard part of schema diffing is not spotting that a column disappeared -- it
is deciding whether `age` disappearing and `birth_date` appearing is *one*
rename or *two* independent changes. Reporting it as two changes produces a
false "breaking drop" alarm and a migration plan that silently loses data.

`_detect_renames` therefore scores every (dropped, added) candidate pair on four
independent signals -- type compatibility, name similarity, semantic aliasing and
structural role -- and only collapses the pair into a rename when the combined
score clears `RENAME_CONFIDENCE_THRESHOLD`. Pairs are matched greedily in
descending score order so the strongest evidence wins, and each column can take
part in at most one rename.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from itertools import product

from app.core.logging import get_logger
from app.domain.enums import BreakingSeverity, ChangeType
from app.domain.models import (
    ColumnDefinition,
    SchemaChange,
    SchemaDiff,
    SchemaVersion,
    TableSchema,
)

logger = get_logger(__name__)

RENAME_CONFIDENCE_THRESHOLD = 0.55

#: Families of interchangeable SQL types. Widening within a family is safe;
#: narrowing is potentially breaking; crossing families is breaking.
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

#: Ordered by increasing width; a move left-to-right within a family is lossless.
_TYPE_WIDTH_ORDER: dict[str, int] = {
    "smallint": 1, "int": 2, "integer": 2, "bigint": 3, "serial": 2, "bigserial": 3,
    "real": 1, "float": 2, "double": 3, "decimal": 3, "numeric": 3, "money": 3,
    "char": 1, "varchar": 2, "nvarchar": 2, "text": 3, "string": 3, "citext": 3,
    "date": 1, "time": 1, "datetime": 2, "timestamp": 2, "timestamptz": 3,
}

#: Column-name stems that commonly stand in for one another during refactors.
#: Used as one of four rename signals -- never on its own.
_SEMANTIC_ALIASES: tuple[frozenset[str], ...] = (
    frozenset({"age", "birth", "birthdate", "birthday", "dob", "dateofbirth"}),
    frozenset({"name", "fullname", "displayname", "title", "label"}),
    frozenset({"amount", "total", "value", "sum", "price", "cost"}),
    frozenset({"created", "createdat", "creationdate", "inserted", "timestamp"}),
    frozenset({"updated", "updatedat", "modified", "lastmodified"}),
    frozenset({"id", "identifier", "key", "uuid", "guid"}),
    frozenset({"status", "state", "stage", "phase"}),
    frozenset({"qty", "quantity", "count", "units"}),
    frozenset({"email", "emailaddress", "mail"}),
    frozenset({"phone", "phonenumber", "mobile", "contactnumber"}),
    frozenset({"address", "street", "addressline"}),
    frozenset({"zip", "zipcode", "postcode", "postalcode"}),
)


@dataclass(frozen=True, slots=True)
class _RenameCandidate:
    """A scored (dropped -> added) pairing considered during rename detection."""

    removed: ColumnDefinition
    added: ColumnDefinition
    score: float
    reasons: tuple[str, ...]


def _normalise_type(data_type: str) -> str:
    """Reduce `DECIMAL(10,2)` / `VARCHAR(255)` to the bare type token."""
    return re.split(r"[(\s]", data_type.strip().lower(), maxsplit=1)[0]


def _type_family(data_type: str) -> str | None:
    base = _normalise_type(data_type)
    for family, members in _TYPE_FAMILIES.items():
        if base in members:
            return family
    return None


def _type_precision(data_type: str) -> tuple[int, ...]:
    """Extract the numeric arguments of a parameterised type, e.g. (10, 2)."""
    return tuple(int(n) for n in re.findall(r"\d+", data_type))


def _tokenise(name: str) -> set[str]:
    """Split a column name into lowercase word stems."""
    parts = re.split(r"[_\-\s]+", re.sub(r"(?<!^)(?=[A-Z])", "_", name))
    return {p.lower() for p in parts if p}


def _semantic_affinity(left: str, right: str) -> float:
    """1.0 when two names share a known alias family, else 0.0."""
    left_tokens = _tokenise(left) | {left.replace("_", "").lower()}
    right_tokens = _tokenise(right) | {right.replace("_", "").lower()}
    for family in _SEMANTIC_ALIASES:
        if left_tokens & family and right_tokens & family:
            return 1.0
    return 0.0


def _name_similarity(left: str, right: str) -> float:
    """Blend of character-level and token-level similarity."""
    char_ratio = difflib.SequenceMatcher(None, left.lower(), right.lower()).ratio()
    left_tokens, right_tokens = _tokenise(left), _tokenise(right)
    union = left_tokens | right_tokens
    token_ratio = len(left_tokens & right_tokens) / len(union) if union else 0.0
    return max(char_ratio, token_ratio)


def _type_compatibility(left: ColumnDefinition, right: ColumnDefinition) -> float:
    """How plausible it is that the two columns hold the same information."""
    if _normalise_type(left.data_type) == _normalise_type(right.data_type):
        return 1.0
    left_family, right_family = _type_family(left.data_type), _type_family(right.data_type)
    if left_family and left_family == right_family:
        return 0.85
    # A rename that also changes representation (age INT -> birth_date DATE) is
    # common enough to be worth partial credit, but only weak credit.
    return 0.35


def _structural_affinity(left: ColumnDefinition, right: ColumnDefinition) -> float:
    """Agreement on the column's structural role (key-ness, nullability, FK)."""
    signals = [
        left.primary_key == right.primary_key,
        left.unique == right.unique,
        left.nullable == right.nullable,
        (left.foreign_key or "") == (right.foreign_key or ""),
        left.pii == right.pii,
    ]
    return sum(signals) / len(signals)


class SchemaDiffEngine:
    """Compute the difference between two schema versions."""

    def __init__(self, rename_threshold: float = RENAME_CONFIDENCE_THRESHOLD) -> None:
        self._rename_threshold = rename_threshold

    # -- public API --------------------------------------------------------- #

    def diff(self, old: SchemaVersion, new: SchemaVersion) -> SchemaDiff:
        """Return the complete, ordered set of changes from `old` to `new`."""
        changes: list[SchemaChange] = []

        old_tables = {t.name.lower(): t for t in old.tables}
        new_tables = {t.name.lower(): t for t in new.tables}

        removed_names = sorted(set(old_tables) - set(new_tables))
        added_names = sorted(set(new_tables) - set(old_tables))
        common_names = sorted(set(old_tables) & set(new_tables))

        renamed_tables = self._detect_table_renames(
            [old_tables[n] for n in removed_names], [new_tables[n] for n in added_names]
        )
        renamed_old = {c.removed.name.lower() for c in renamed_tables}
        renamed_new = {c.added.name.lower() for c in renamed_tables}

        for candidate in renamed_tables:
            changes.append(
                SchemaChange(
                    change_type=ChangeType.TABLE_RENAMED,
                    severity=BreakingSeverity.BREAKING,
                    table=candidate.removed.name,
                    old_value=candidate.removed.name,
                    new_value=candidate.added.name,
                    detail=(
                        f"Table '{candidate.removed.name}' appears to have been renamed to "
                        f"'{candidate.added.name}' ({', '.join(candidate.reasons)}). Every "
                        f"query referencing the old name will fail."
                    ),
                    rename_confidence=round(candidate.score, 2),
                )
            )
            # Still diff the columns across the rename boundary.
            changes.extend(self._diff_table(candidate.removed, candidate.added))

        for name in removed_names:
            if name in renamed_old:
                continue
            table = old_tables[name]
            changes.append(
                SchemaChange(
                    change_type=ChangeType.TABLE_REMOVED,
                    severity=BreakingSeverity.BREAKING,
                    table=table.name,
                    old_value=table.name,
                    detail=(
                        f"Table '{table.name}' ({len(table.columns)} columns) was dropped. "
                        f"All downstream consumers reading this table will fail immediately."
                    ),
                )
            )

        for name in added_names:
            if name in renamed_new:
                continue
            table = new_tables[name]
            changes.append(
                SchemaChange(
                    change_type=ChangeType.TABLE_ADDED,
                    severity=BreakingSeverity.NON_BREAKING,
                    table=table.name,
                    new_value=table.name,
                    detail=(
                        f"New table '{table.name}' introduced with {len(table.columns)} "
                        f"columns. Additive and backwards compatible."
                    ),
                )
            )

        for name in common_names:
            changes.extend(self._diff_table(old_tables[name], new_tables[name]))

        diff = SchemaDiff(
            from_version=old.version, to_version=new.version, changes=self._sort(changes)
        )
        logger.info(
            "schema_diff_computed",
            extra={
                "from_version": old.version,
                "to_version": new.version,
                "changes": len(diff.changes),
                "breaking": len(diff.breaking_changes),
            },
        )
        return diff

    # -- table-level diffing ------------------------------------------------ #

    def _diff_table(self, old: TableSchema, new: TableSchema) -> list[SchemaChange]:
        changes: list[SchemaChange] = []
        old_cols = {c.name.lower(): c for c in old.columns}
        new_cols = {c.name.lower(): c for c in new.columns}

        removed = [old_cols[n] for n in sorted(set(old_cols) - set(new_cols))]
        added = [new_cols[n] for n in sorted(set(new_cols) - set(old_cols))]

        renames = self._detect_renames(removed, added)
        renamed_old = {c.removed.name.lower() for c in renames}
        renamed_new = {c.added.name.lower() for c in renames}

        for candidate in renames:
            changes.append(self._rename_change(new.name, candidate))
            # A rename can also carry a type change; surface it separately so the
            # migration generator knows a transformation is required.
            if _normalise_type(candidate.removed.data_type) != _normalise_type(
                candidate.added.data_type
            ):
                changes.append(
                    SchemaChange(
                        change_type=ChangeType.TYPE_CHANGED,
                        severity=BreakingSeverity.BREAKING,
                        table=new.name,
                        column=candidate.added.name,
                        old_value=candidate.removed.data_type,
                        new_value=candidate.added.data_type,
                        detail=(
                            f"'{new.name}.{candidate.removed.name}' -> "
                            f"'{candidate.added.name}' also changes type from "
                            f"{candidate.removed.data_type} to {candidate.added.data_type}; "
                            f"a value transformation is required during backfill."
                        ),
                        rename_confidence=round(candidate.score, 2),
                    )
                )

        for column in removed:
            if column.name.lower() in renamed_old:
                continue
            changes.append(
                SchemaChange(
                    change_type=ChangeType.COLUMN_REMOVED,
                    severity=BreakingSeverity.BREAKING,
                    table=new.name,
                    column=column.name,
                    old_value=column.data_type,
                    detail=(
                        f"Column '{new.name}.{column.name}' ({column.data_type}) was dropped. "
                        f"Any consumer selecting this column fails at query time."
                        + (" This column holds PII." if column.pii else "")
                    ),
                )
            )

        for column in added:
            if column.name.lower() in renamed_new:
                continue
            severity = (
                BreakingSeverity.POTENTIALLY_BREAKING
                if not column.nullable and column.default is None
                else BreakingSeverity.NON_BREAKING
            )
            detail = (
                f"Column '{new.name}.{column.name}' ({column.data_type}) was added."
            )
            if severity is BreakingSeverity.POTENTIALLY_BREAKING:
                detail += (
                    " It is NOT NULL with no default, so inserts that omit it will fail "
                    "and the backfill must complete before the constraint is enforced."
                )
            else:
                detail += " Additive and backwards compatible."
            changes.append(
                SchemaChange(
                    change_type=ChangeType.COLUMN_ADDED,
                    severity=severity,
                    table=new.name,
                    column=column.name,
                    new_value=column.data_type,
                    detail=detail,
                )
            )

        for name in sorted(set(old_cols) & set(new_cols)):
            changes.extend(self._diff_column(new.name, old_cols[name], new_cols[name]))

        return changes

    def _diff_column(
        self, table: str, old: ColumnDefinition, new: ColumnDefinition
    ) -> list[SchemaChange]:
        changes: list[SchemaChange] = []
        qualified = f"{table}.{new.name}"

        if old.data_type.strip().lower() != new.data_type.strip().lower():
            severity, note = self._classify_type_change(old.data_type, new.data_type)
            changes.append(
                SchemaChange(
                    change_type=ChangeType.TYPE_CHANGED,
                    severity=severity,
                    table=table,
                    column=new.name,
                    old_value=old.data_type,
                    new_value=new.data_type,
                    detail=f"'{qualified}' changed type "
                    f"from {old.data_type} to {new.data_type}. {note}",
                )
            )

        if old.nullable != new.nullable:
            tightened = old.nullable and not new.nullable
            changes.append(
                SchemaChange(
                    change_type=ChangeType.NULLABILITY_CHANGED,
                    severity=(
                        BreakingSeverity.POTENTIALLY_BREAKING
                        if tightened
                        else BreakingSeverity.NON_BREAKING
                    ),
                    table=table,
                    column=new.name,
                    old_value="NULL" if old.nullable else "NOT NULL",
                    new_value="NULL" if new.nullable else "NOT NULL",
                    detail=(
                        f"'{qualified}' is now NOT NULL. Existing rows containing NULL must "
                        f"be backfilled before the constraint can be applied, and writers "
                        f"that omit the column will start failing."
                        if tightened
                        else f"'{qualified}' now permits NULL. Consumers that assume a value "
                        f"is always present may produce incorrect results."
                    ),
                )
            )

        if old.primary_key != new.primary_key:
            changes.append(
                SchemaChange(
                    change_type=ChangeType.PRIMARY_KEY_CHANGED,
                    severity=BreakingSeverity.BREAKING,
                    table=table,
                    column=new.name,
                    old_value=old.primary_key,
                    new_value=new.primary_key,
                    detail=(
                        f"Primary key membership of '{qualified}' changed. Joins, upserts and "
                        f"incremental pipeline watermarks that rely on this key are affected."
                    ),
                )
            )

        if (old.foreign_key or None) != (new.foreign_key or None):
            changes.append(
                SchemaChange(
                    change_type=ChangeType.FOREIGN_KEY_CHANGED,
                    severity=BreakingSeverity.POTENTIALLY_BREAKING,
                    table=table,
                    column=new.name,
                    old_value=old.foreign_key,
                    new_value=new.foreign_key,
                    detail=(
                        f"Foreign key on '{qualified}' changed from "
                        f"{old.foreign_key or 'none'} to {new.foreign_key or 'none'}. "
                        f"Referential integrity and join semantics change for consumers."
                    ),
                )
            )

        if (old.default or None) != (new.default or None):
            changes.append(
                SchemaChange(
                    change_type=ChangeType.DEFAULT_CHANGED,
                    severity=BreakingSeverity.NON_BREAKING,
                    table=table,
                    column=new.name,
                    old_value=old.default,
                    new_value=new.default,
                    detail=(
                        f"Default for '{qualified}' changed from {old.default or 'none'} "
                        f"to {new.default or 'none'}. Only affects rows inserted from now on."
                    ),
                )
            )

        if old.unique != new.unique:
            changes.append(
                SchemaChange(
                    change_type=ChangeType.CONSTRAINT_CHANGED,
                    severity=(
                        BreakingSeverity.POTENTIALLY_BREAKING
                        if new.unique
                        else BreakingSeverity.NON_BREAKING
                    ),
                    table=table,
                    column=new.name,
                    old_value=f"unique={old.unique}",
                    new_value=f"unique={new.unique}",
                    detail=(
                        f"A UNIQUE constraint was added to '{qualified}'. Writes that would "
                        f"duplicate an existing value will now be rejected."
                        if new.unique
                        else f"The UNIQUE constraint on '{qualified}' was dropped. Consumers "
                        f"that assumed one row per value may now double count."
                    ),
                )
            )

        return changes

    @staticmethod
    def _classify_type_change(old_type: str, new_type: str) -> tuple[BreakingSeverity, str]:
        """Decide how dangerous a type change is and explain why."""
        old_family, new_family = _type_family(old_type), _type_family(new_type)
        old_base, new_base = _normalise_type(old_type), _normalise_type(new_type)

        if old_family != new_family:
            return (
                BreakingSeverity.BREAKING,
                "The types belong to different families, so existing values cannot be "
                "cast implicitly and every consumer must be updated.",
            )

        old_width = _TYPE_WIDTH_ORDER.get(old_base, 0)
        new_width = _TYPE_WIDTH_ORDER.get(new_base, 0)
        if new_width < old_width:
            return (
                BreakingSeverity.BREAKING,
                "This narrows the type, so values outside the new range will be "
                "truncated or rejected.",
            )

        old_precision, new_precision = _type_precision(old_type), _type_precision(new_type)
        if old_precision and new_precision and len(old_precision) == len(new_precision):
            if any(new < old for new, old in zip(new_precision, old_precision)):
                return (
                    BreakingSeverity.BREAKING,
                    "Precision or length was reduced, which can silently truncate data.",
                )
            return (
                BreakingSeverity.NON_BREAKING,
                "Precision was widened within the same type family, which is lossless; "
                "downstream consumers may still need to widen their own column types.",
            )

        if new_width > old_width:
            return (
                BreakingSeverity.NON_BREAKING,
                "This widens the type within the same family and is lossless for "
                "existing data.",
            )

        return (
            BreakingSeverity.POTENTIALLY_BREAKING,
            "The change is within one type family but its effect on existing values "
            "cannot be proven safe automatically; validate against production data.",
        )

    # -- rename detection --------------------------------------------------- #

    def _detect_renames(
        self, removed: list[ColumnDefinition], added: list[ColumnDefinition]
    ) -> list[_RenameCandidate]:
        """Greedily pair dropped and added columns that are likely renames."""
        if not removed or not added:
            return []

        scored = sorted(
            (self._score_rename(old, new) for old, new in product(removed, added)),
            key=lambda c: (-c.score, c.removed.name, c.added.name),
        )

        matched: list[_RenameCandidate] = []
        used_old: set[str] = set()
        used_new: set[str] = set()
        for candidate in scored:
            if candidate.score < self._rename_threshold:
                break
            old_key, new_key = candidate.removed.name.lower(), candidate.added.name.lower()
            if old_key in used_old or new_key in used_new:
                continue
            matched.append(candidate)
            used_old.add(old_key)
            used_new.add(new_key)
        return matched

    @staticmethod
    def _score_rename(old: ColumnDefinition, new: ColumnDefinition) -> _RenameCandidate:
        """Combine four independent signals into one rename-confidence score."""
        type_score = _type_compatibility(old, new)
        name_score = _name_similarity(old.name, new.name)
        semantic_score = _semantic_affinity(old.name, new.name)
        structural_score = _structural_affinity(old, new)

        # Name similarity and semantic aliasing are alternative forms of the same
        # evidence, so take the stronger rather than double counting.
        identity_score = max(name_score, semantic_score)
        score = (
            0.45 * identity_score
            + 0.25 * type_score
            + 0.30 * structural_score
        )

        reasons: list[str] = []
        if semantic_score >= 1.0:
            reasons.append("names are known semantic equivalents")
        elif name_score >= 0.6:
            reasons.append(f"name similarity {name_score:.0%}")
        if type_score >= 0.85:
            reasons.append("compatible types")
        elif type_score < 0.5:
            reasons.append("type also changes")
        if structural_score >= 0.8:
            reasons.append("identical structural role")
        if not reasons:
            reasons.append("weak positional match")

        return _RenameCandidate(
            removed=old, added=new, score=min(score, 1.0), reasons=tuple(reasons)
        )

    def _detect_table_renames(
        self, removed: list[TableSchema], added: list[TableSchema]
    ) -> list[_RenameCandidate]:
        """Pair dropped and added tables whose names and shapes both align."""
        if not removed or not added:
            return []

        matched: list[_RenameCandidate] = []
        used_new: set[str] = set()
        scored: list[_RenameCandidate] = []

        for old, new in product(removed, added):
            name_score = _name_similarity(old.name, new.name)
            old_cols = {c.name.lower() for c in old.columns}
            new_cols = {c.name.lower() for c in new.columns}
            union = old_cols | new_cols
            overlap = len(old_cols & new_cols) / len(union) if union else 0.0
            score = 0.4 * name_score + 0.6 * overlap
            reasons: list[str] = []
            if overlap >= 0.6:
                reasons.append(f"{overlap:.0%} of columns are identical")
            if name_score >= 0.6:
                reasons.append(f"name similarity {name_score:.0%}")
            scored.append(
                _RenameCandidate(
                    removed=old,  # type: ignore[arg-type]
                    added=new,  # type: ignore[arg-type]
                    score=score,
                    reasons=tuple(reasons or ("structural similarity",)),
                )
            )

        for candidate in sorted(scored, key=lambda c: -c.score):
            if candidate.score < 0.7:  # tables demand stronger evidence than columns
                break
            if candidate.added.name.lower() in used_new:
                continue
            matched.append(candidate)
            used_new.add(candidate.added.name.lower())
        return matched

    # -- ordering ----------------------------------------------------------- #

    @staticmethod
    def _sort(changes: list[SchemaChange]) -> list[SchemaChange]:
        """Order changes most-dangerous-first, then alphabetically for stability."""
        severity_rank = {
            BreakingSeverity.BREAKING: 0,
            BreakingSeverity.POTENTIALLY_BREAKING: 1,
            BreakingSeverity.NON_BREAKING: 2,
        }
        return sorted(
            changes,
            key=lambda c: (severity_rank[c.severity], c.table, c.column or "", c.change_type),
        )

    @staticmethod
    def _rename_change(table: str, candidate: _RenameCandidate) -> SchemaChange:
        return SchemaChange(
            change_type=ChangeType.COLUMN_RENAMED,
            severity=BreakingSeverity.BREAKING,
            table=table,
            column=candidate.added.name,
            old_value=candidate.removed.name,
            new_value=candidate.added.name,
            detail=(
                f"'{table}.{candidate.removed.name}' appears to have been renamed to "
                f"'{candidate.added.name}' ({', '.join(candidate.reasons)}). Consumers "
                f"referencing the old name break, but the data itself is preserved, so an "
                f"expand/contract migration can ship this with zero downtime."
            ),
            rename_confidence=round(candidate.score, 2),
        )


diff_engine = SchemaDiffEngine()
