"""Loading of the on-disk metadata catalog.

The platform's entire understanding of the enterprise -- schema versions,
dashboards, ML models, APIs, pipelines and data contracts -- is declared as JSON
under `metadata/`. This module turns those files into a validated `Catalog`
aggregate and caches one instance per process.

Design note: optional catalog files are *tolerated* rather than required. A
partially-populated catalog degrades the richness of impact analysis but must
never stop the platform from starting, so a missing or malformed optional file
is logged and skipped. Only the schema versions are mandatory -- without them
there is nothing to diff.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from app.core.config import Settings, get_settings
from app.core.exceptions import ValidationError
from app.core.logging import get_logger
from app.domain.catalog import (
    APIAsset,
    Catalog,
    DataContract,
    Dashboard,
    MLModel,
    Pipeline,
)
from app.domain.models import SchemaVersion

logger = get_logger(__name__)

#: Relative paths of the optional catalog files, mapped to the JSON key holding
#: the list of records and the model used to validate each one.
_OPTIONAL_SOURCES: tuple[tuple[str, str, type], ...] = (
    ("dashboards/dashboards.json", "dashboards", Dashboard),
    ("models/ml_models.json", "models", MLModel),
    ("apis/apis.json", "apis", APIAsset),
    ("pipelines/pipelines.json", "pipelines", Pipeline),
    ("lineage/contracts.json", "contracts", DataContract),
)

#: Attribute on `Catalog` that each optional source populates.
_TARGET_ATTRIBUTE: dict[str, str] = {
    "dashboards": "dashboards",
    "models": "ml_models",
    "apis": "apis",
    "pipelines": "pipelines",
    "contracts": "contracts",
}


class CatalogLoader:
    """Reads and validates the JSON metadata catalog from disk."""

    def __init__(self, metadata_dir: Path | None = None, *, settings: Settings | None = None) -> None:
        """Initialise the loader.

        Args:
            metadata_dir: Root of the metadata tree. Defaults to
                `settings.metadata_dir`.
            settings: Settings override, primarily for tests.
        """
        self._settings = settings or get_settings()
        self._metadata_dir = Path(metadata_dir or self._settings.metadata_dir)

    @property
    def metadata_dir(self) -> Path:
        """The directory this loader reads from."""
        return self._metadata_dir

    # -- public API ---------------------------------------------------------- #

    def load(self) -> Catalog:
        """Build a `Catalog` from the metadata directory.

        Returns:
            A fully validated catalog. Optional sections that are absent or
            malformed come back empty rather than raising.

        Raises:
            ValidationError: When the metadata directory does not exist, or when
                no schema version could be loaded -- the platform cannot
                function without at least one.
        """
        if not self._metadata_dir.is_dir():
            raise ValidationError(
                f"Metadata directory not found: {self._metadata_dir}",
                detail={"metadata_dir": str(self._metadata_dir)},
            )

        catalog = Catalog(schema_versions=self._load_schema_versions())

        for relative_path, json_key, model in _OPTIONAL_SOURCES:
            records = self._load_optional(relative_path, json_key, model)
            setattr(catalog, _TARGET_ATTRIBUTE[json_key], records)

        logger.info(
            "Metadata catalog loaded from %s: %s",
            self._metadata_dir,
            catalog.asset_counts(),
        )
        return catalog

    # -- internals ------------------------------------------------------------ #

    def _load_schema_versions(self) -> dict[str, SchemaVersion]:
        """Load every `metadata/schemas/*.json` file.

        Raises:
            ValidationError: When the directory is missing, empty, or every file
                in it fails validation.
        """
        schema_dir = self._metadata_dir / "schemas"
        if not schema_dir.is_dir():
            raise ValidationError(
                f"Schema directory not found: {schema_dir}",
                detail={"schema_dir": str(schema_dir)},
            )

        versions: dict[str, SchemaVersion] = {}
        for path in sorted(schema_dir.glob("*.json")):
            payload = self._read_json(path)
            if payload is None:
                continue
            try:
                version = SchemaVersion.model_validate(payload)
            except PydanticValidationError as exc:
                # A broken schema file is fatal in aggregate but not
                # individually -- keep going so the error report names every
                # bad file rather than only the first.
                logger.error("Invalid schema version file %s: %s", path.name, exc)
                continue
            versions[version.version] = version

        if not versions:
            raise ValidationError(
                f"No valid schema versions found in {schema_dir}",
                detail={"schema_dir": str(schema_dir)},
            )
        return versions

    def _load_optional(self, relative_path: str, json_key: str, model: type) -> list[Any]:
        """Load one optional catalog file, returning `[]` on any problem.

        Args:
            relative_path: Path relative to the metadata root.
            json_key: Top-level JSON key holding the list of records.
            model: Pydantic model used to validate each record.
        """
        path = self._metadata_dir / relative_path
        if not path.is_file():
            logger.warning(
                "Optional catalog file missing, continuing without it: %s", relative_path
            )
            return []

        payload = self._read_json(path)
        if payload is None:
            return []

        raw_records = payload.get(json_key)
        if not isinstance(raw_records, list):
            logger.error(
                "Catalog file %s has no '%s' list; skipping.", relative_path, json_key
            )
            return []

        records: list[Any] = []
        for index, raw in enumerate(raw_records):
            try:
                records.append(model.model_validate(raw))
            except PydanticValidationError as exc:
                identifier = raw.get("id", f"index {index}") if isinstance(raw, dict) else f"index {index}"
                logger.error(
                    "Skipping invalid %s record '%s' in %s: %s",
                    model.__name__,
                    identifier,
                    relative_path,
                    exc,
                )
        logger.debug("Loaded %d %s records from %s", len(records), model.__name__, relative_path)
        return records

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any] | None:
        """Parse a JSON object from `path`, returning None on failure."""
        try:
            with path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            logger.error("Could not read catalog file %s: %s", path, exc)
            return None

        if not isinstance(payload, dict):
            logger.error("Catalog file %s must contain a JSON object.", path)
            return None
        return payload


# --------------------------------------------------------------------------- #
# Process-wide cache
# --------------------------------------------------------------------------- #

_catalog: Catalog | None = None


def get_catalog(*, refresh: bool = False) -> Catalog:
    """Return the process-wide catalog singleton.

    Args:
        refresh: Force a re-read from disk, discarding the cached instance.

    Returns:
        The cached `Catalog`.
    """
    global _catalog
    if _catalog is None or refresh:
        _catalog = CatalogLoader().load()
    return _catalog


def reset_catalog() -> None:
    """Discard the cached catalog. Used by tests and the re-seed endpoint."""
    global _catalog
    _catalog = None
