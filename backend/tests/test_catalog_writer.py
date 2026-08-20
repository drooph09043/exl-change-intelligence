"""Catalog write path: draft lifecycle, column mutations and safety rules.

Every test runs against a temporary copy of `metadata/`, so the shipped catalog
is never touched and the `v1 -> v2` demo stays reproducible.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.domain.models import ColumnDefinition, SchemaVersion
from app.services.catalog_writer import DRAFT_SUFFIX, CatalogWriter, is_draft


@pytest.fixture
def metadata_dir(tmp_path: Path) -> Path:
    """A disposable copy of the real metadata directory, published versions only.

    Drafts are working state produced by using the app. Copying them in would
    make these tests depend on whatever the developer last clicked, so they are
    stripped and every test starts from the shipped catalog.
    """
    source = get_settings().metadata_dir
    destination = tmp_path / "metadata"
    shutil.copytree(source, destination)
    for draft in (destination / "schemas").glob(f"*{DRAFT_SUFFIX}.json"):
        draft.unlink()
    return destination


@pytest.fixture
def writer(metadata_dir: Path) -> CatalogWriter:
    """A writer bound to the disposable catalog."""
    return CatalogWriter(metadata_dir=metadata_dir)


@pytest.fixture
def draft(writer: CatalogWriter) -> SchemaVersion:
    """A draft branched from the shipped `v2`."""
    return writer.create_draft("v2")


def _load(metadata_dir: Path, version: str) -> SchemaVersion:
    """Read a version straight off disk, bypassing every cache."""
    path = metadata_dir / "schemas" / f"{version}.json"
    return SchemaVersion.model_validate(json.loads(path.read_text(encoding="utf-8")))


class TestDraftLifecycle:
    def test_create_draft_copies_the_source(
        self, writer: CatalogWriter, metadata_dir: Path
    ) -> None:
        source = _load(metadata_dir, "v2")
        created = writer.create_draft("v2")

        assert is_draft(created.version)
        assert created.table_names == source.table_names
        assert _load(metadata_dir, created.version).table_names == source.table_names

    def test_requested_name_gains_the_draft_suffix(self, writer: CatalogWriter) -> None:
        """A caller must not be able to create an immutable version by accident."""
        created = writer.create_draft("v2", version="experiment")
        assert created.version == f"experiment{DRAFT_SUFFIX}"

    def test_create_draft_from_unknown_version_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(NotFoundError):
            writer.create_draft("v99")

    def test_duplicate_draft_raises(self, writer: CatalogWriter) -> None:
        writer.create_draft("v2", version="dup")
        with pytest.raises(ConflictError):
            writer.create_draft("v2", version="dup")

    def test_publish_removes_the_draft_and_writes_the_version(
        self, writer: CatalogWriter, metadata_dir: Path
    ) -> None:
        created = writer.create_draft("v2", version="v3")
        published = writer.publish(created.version)

        assert published.version == "v3"
        assert (metadata_dir / "schemas" / "v3.json").exists()
        assert not (metadata_dir / "schemas" / f"{created.version}.json").exists()

    def test_publish_over_an_existing_version_raises(self, writer: CatalogWriter) -> None:
        created = writer.create_draft("v2", version="v1")  # -> v1-draft
        with pytest.raises(ConflictError):
            writer.publish(created.version)

    def test_publishing_a_published_version_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(ValidationError):
            writer.publish("v2")

    def test_discard_removes_the_draft(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        writer.discard(draft.version)
        assert not (metadata_dir / "schemas" / f"{draft.version}.json").exists()

    def test_discarding_a_published_version_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(ValidationError):
            writer.discard("v1")


class TestPublishedVersionsAreImmutable:
    """The shipped baseline must be unreachable from every mutating path."""

    def test_add_column_to_published_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(ValidationError, match="immutable"):
            writer.add_column(
                "v1", "customers", ColumnDefinition(name="x", data_type="TEXT")
            )

    def test_update_column_on_published_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(ValidationError, match="immutable"):
            writer.update_column("v1", "customers", "age", {"name": "birth_date"})

    def test_drop_column_on_published_raises(self, writer: CatalogWriter) -> None:
        with pytest.raises(ValidationError, match="immutable"):
            writer.drop_column("v1", "customers", "age")

    def test_v1_file_is_byte_identical_after_rejected_writes(
        self, writer: CatalogWriter, metadata_dir: Path
    ) -> None:
        path = metadata_dir / "schemas" / "v1.json"
        before = path.read_bytes()
        for attempt in (
            lambda: writer.drop_column("v1", "customers", "age"),
            lambda: writer.update_column("v1", "customers", "age", {"pii": True}),
        ):
            with pytest.raises(ValidationError):
                attempt()
        assert path.read_bytes() == before


class TestColumnMutations:
    def test_add_column_persists(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        column = ColumnDefinition(name="zz_added_col", data_type="TEXT", nullable=True)
        mutation = writer.add_column(draft.version, "customers", column)

        assert mutation.kind == "add_column"
        assert mutation.before is None
        assert mutation.after is not None and mutation.after.name == "zz_added_col"

        on_disk = _load(metadata_dir, draft.version).table("customers")
        assert on_disk is not None
        assert "zz_added_col" in on_disk.column_names

    def test_add_duplicate_column_raises(
        self, writer: CatalogWriter, draft: SchemaVersion
    ) -> None:
        existing = _load(writer.schema_dir.parent, draft.version).table("customers")
        assert existing is not None
        name = existing.column_names[0]
        with pytest.raises(ConflictError):
            writer.add_column(
                draft.version, "customers", ColumnDefinition(name=name, data_type="TEXT")
            )

    def test_rename_column_persists_and_reports_both_sides(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        table = _load(metadata_dir, draft.version).table("customers")
        assert table is not None
        original = table.column_names[-1]

        mutation = writer.update_column(
            draft.version, "customers", original, {"name": "renamed_col"}
        )

        assert mutation.before is not None and mutation.before.name == original
        assert mutation.after is not None and mutation.after.name == "renamed_col"
        assert "renamed" in mutation.summary.lower()

        after = _load(metadata_dir, draft.version).table("customers")
        assert after is not None
        assert "renamed_col" in after.column_names
        assert original not in after.column_names

    def test_rename_onto_an_existing_column_raises(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        table = _load(metadata_dir, draft.version).table("customers")
        assert table is not None
        first, second = table.column_names[0], table.column_names[1]
        with pytest.raises(ConflictError):
            writer.update_column(draft.version, "customers", first, {"name": second})

    def test_update_rejects_unknown_fields(
        self, writer: CatalogWriter, draft: SchemaVersion
    ) -> None:
        with pytest.raises(ValidationError, match="cannot be changed"):
            writer.update_column(
                draft.version, "customers", "customer_id", {"not_a_field": 1}
            )

    def test_update_rejects_an_empty_change_set(
        self, writer: CatalogWriter, draft: SchemaVersion
    ) -> None:
        with pytest.raises(ValidationError):
            writer.update_column(draft.version, "customers", "customer_id", {})

    def test_drop_column_persists(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        table = _load(metadata_dir, draft.version).table("customers")
        assert table is not None
        victim = table.column_names[-1]

        mutation = writer.drop_column(draft.version, "customers", victim)

        assert mutation.after is None
        assert mutation.before is not None and mutation.before.name == victim
        after = _load(metadata_dir, draft.version).table("customers")
        assert after is not None
        assert victim not in after.column_names

    def test_unknown_table_and_column_raise(
        self, writer: CatalogWriter, draft: SchemaVersion
    ) -> None:
        with pytest.raises(NotFoundError):
            writer.drop_column(draft.version, "no_such_table", "age")
        with pytest.raises(NotFoundError):
            writer.drop_column(draft.version, "customers", "no_such_column")


class TestDryRun:
    """A previewed mutation must be computable without any side effect."""

    @pytest.mark.parametrize("operation", ["add", "update", "drop"])
    def test_dry_run_leaves_disk_untouched(
        self,
        writer: CatalogWriter,
        metadata_dir: Path,
        draft: SchemaVersion,
        operation: str,
    ) -> None:
        path = metadata_dir / "schemas" / f"{draft.version}.json"
        before = path.read_bytes()

        if operation == "add":
            mutation = writer.add_column(
                draft.version,
                "customers",
                ColumnDefinition(name="preview_col", data_type="TEXT"),
                dry_run=True,
            )
        elif operation == "update":
            mutation = writer.update_column(
                draft.version, "customers", "customer_id", {"pii": True}, dry_run=True
            )
        else:
            mutation = writer.drop_column(
                draft.version, "customers", "customer_id", dry_run=True
            )

        assert mutation.dry_run is True
        assert path.read_bytes() == before

    def test_dry_run_still_returns_the_resulting_schema(
        self, writer: CatalogWriter, draft: SchemaVersion
    ) -> None:
        """This is what lets an agent propose a change for a human to approve."""
        mutation = writer.add_column(
            draft.version,
            "customers",
            ColumnDefinition(name="proposed_col", data_type="TEXT"),
            dry_run=True,
        )
        table = mutation.schema_version.table("customers")
        assert table is not None
        assert "proposed_col" in table.column_names


class TestDraftsAreNeverTheBaseline:
    """Regression guard for the sharpest bug the write path can cause.

    The lineage graph is built from `Catalog.baseline_version()`, which returns
    the *earliest* version. Draft files live in the same directory as published
    ones, and version ordering falls back to 0 for a name with no digits -- so
    a draft called `apitest-draft` sorted ahead of `v1` and silently became the
    production baseline, changing every impact score in the platform (the
    reference change report moved from 94.7/36 to 74.9/23). Drafts must be
    excluded from baseline and latest selection, always.
    """

    def _catalog_with_draft(self, metadata_dir: Path, draft_name: str) -> Any:
        from app.services.catalog import CatalogLoader

        CatalogWriter(metadata_dir=metadata_dir).create_draft("v2", version=draft_name)
        return CatalogLoader(metadata_dir=metadata_dir).load()

    @pytest.mark.parametrize(
        "draft_name",
        [
            "apitest",  # no digits -> sort key 0 -> ahead of v1
            "aaa",  # alphabetically first
            "v0",  # numerically ahead of v1
        ],
    )
    def test_baseline_ignores_drafts(self, metadata_dir: Path, draft_name: str) -> None:
        catalog = self._catalog_with_draft(metadata_dir, draft_name)
        assert catalog.baseline_version().version == "v1"

    @pytest.mark.parametrize("draft_name", ["v9", "zzz"])
    def test_latest_ignores_drafts(self, metadata_dir: Path, draft_name: str) -> None:
        catalog = self._catalog_with_draft(metadata_dir, draft_name)
        assert not is_draft(catalog.latest_version().version)

    def test_drafts_are_still_loadable_and_diffable(self, metadata_dir: Path) -> None:
        """Excluding drafts from baseline must not exclude them from the catalog."""
        catalog = self._catalog_with_draft(metadata_dir, "apitest")
        assert f"apitest{DRAFT_SUFFIX}" in catalog.version_names()
        assert f"apitest{DRAFT_SUFFIX}" not in catalog.published_version_names()
        assert catalog.version(f"apitest{DRAFT_SUFFIX}").tables


class TestWriteSafety:
    def test_version_names_cannot_escape_the_schema_directory(
        self, writer: CatalogWriter
    ) -> None:
        for hostile in ("../../etc/passwd", "a/b", "", "x" * 65):
            with pytest.raises(ValidationError):
                writer.create_draft("v2", version=hostile)

    def test_no_temp_files_are_left_behind(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        writer.add_column(
            draft.version, "customers", ColumnDefinition(name="tmp_check", data_type="TEXT")
        )
        leftovers = list((metadata_dir / "schemas").glob("*.tmp"))
        assert leftovers == []

    def test_written_draft_reloads_as_a_valid_version(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        """A malformed write would stop the whole platform from starting."""
        writer.update_column(
            draft.version, "customers", "customer_id", {"description": "edited"}
        )
        reloaded = _load(metadata_dir, draft.version)
        assert reloaded.version == draft.version
        assert reloaded.tables


class TestDraftsRecordTheirParent:
    """The parent is what scopes the editor's diff to the user's own change.

    A draft branched from `v2` diffed against `v1` reports `v2`'s changes too:
    36 impacted assets and a 94.7 score before the user has touched anything.
    Diffed against `v2` it reports zero, then exactly what they changed.
    """

    def test_a_draft_records_where_it_came_from(self, writer: CatalogWriter) -> None:
        assert writer.create_draft("v2").parent_version == "v2"
        assert writer.create_draft("v1", version="other").parent_version == "v1"

    def test_the_parent_survives_a_round_trip_to_disk(
        self, writer: CatalogWriter, metadata_dir: Path
    ) -> None:
        created = writer.create_draft("v2", version="persisted")
        assert _load(metadata_dir, created.version).parent_version == "v2"

    def test_a_draft_of_a_draft_points_at_the_draft(self, writer: CatalogWriter) -> None:
        first = writer.create_draft("v2", version="first")
        assert writer.create_draft(first.version, version="second").parent_version == (
            first.version
        )

    def test_editing_does_not_lose_the_parent(
        self, writer: CatalogWriter, metadata_dir: Path, draft: SchemaVersion
    ) -> None:
        writer.drop_column(draft.version, "customers", "email")
        assert _load(metadata_dir, draft.version).parent_version == "v2"

    def test_publishing_clears_it(self, writer: CatalogWriter) -> None:
        """A released version is not a branch of anything."""
        created = writer.create_draft("v2", version="release")
        assert writer.publish(created.version).parent_version is None

    def test_shipped_versions_have_no_parent(self, writer: CatalogWriter) -> None:
        assert writer._read_version("v1").parent_version is None  # noqa: SLF001
        assert writer._read_version("v2").parent_version is None  # noqa: SLF001
