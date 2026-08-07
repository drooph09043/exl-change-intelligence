#!/usr/bin/env python
"""Deterministic synthetic data generator for the RetailX ``v1`` schema.

The RetailX Change Intelligence demo needs a body of realistic-looking data that
matches ``metadata/schemas/v1.json`` byte for byte: same tables, same column
names in the same order, same declared types, and — crucially — the same
referential structure, so a reviewer can open ``seed/data/orders.csv``, pick any
``customer_id``, and find that row in ``seed/data/customers.csv``.

Design notes:

* **Schema-driven.** Column order, data types, nullability and foreign keys are
  read from ``metadata/schemas/v1.json`` at run time. Nothing about the shape of
  the output is hard-coded here, so the CSVs cannot silently drift from the
  frozen schema.
* **Deterministic.** Every random draw comes from a single seeded
  :class:`random.Random` instance and a seeded :class:`faker.Faker` instance.
  The generator never reads the wall clock: the simulated "now" is the fixed
  constant :data:`SIMULATION_NOW`. Two runs with the same ``--seed`` therefore
  produce byte-identical files on any machine.
* **Referentially and arithmetically honest.** Parents are generated before
  children, every foreign key is drawn from a live parent pool, and derived
  measures (order totals, available stock, customer lifetime value, product
  rating averages) are computed rather than invented.

Usage::

    python backend/scripts/generate_synthetic_data.py
    python backend/scripts/generate_synthetic_data.py --seed 7 --quiet
    python backend/scripts/generate_synthetic_data.py --rows customers=200,orders=1000
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Generic, Iterable, Mapping, Sequence, TypeVar

try:  # pragma: no cover - import guard is exercised only on a broken install.
    from faker import Faker
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "Faker is required to generate synthetic data. Install it with:\n"
        "    python -m pip install faker"
    ) from exc

__all__ = [
    "DEFAULT_ROW_COUNTS",
    "DEFAULT_SEED",
    "SIMULATION_NOW",
    "DataIntegrityError",
    "ReferencePool",
    "SchemaCatalog",
    "build_dataset",
    "main",
]

LOGGER = logging.getLogger("retailx.synthetic_data")

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
"""Repository root, derived from this file's location (``backend/scripts/``)."""

SCHEMA_PATH: Path = REPO_ROOT / "metadata" / "schemas" / "v1.json"
"""Frozen ``v1`` schema this generator conforms to. Read-only."""

DEFAULT_OUTPUT_DIR: Path = REPO_ROOT / "seed" / "data"
"""Default destination for the generated CSV files."""

DEFAULT_SEED: int = 42
"""Seed used when ``--seed`` is not supplied."""

SIMULATION_NOW: datetime = datetime(2026, 8, 1, 9, 0, 0)
"""Fixed "current time" for the simulated world.

Using a constant instead of :func:`datetime.now` is what makes the output
reproducible across days as well as across machines.
"""

SIMULATION_TODAY: date = SIMULATION_NOW.date()

DEFAULT_ROW_COUNTS: dict[str, int] = {
    "customers": 1000,
    "orders": 10000,
    "products": 500,
    "payments": 5000,
    "inventory": 2000,
    "stores": 50,
    "employees": 300,
    "suppliers": 120,
    "shipments": 6000,
    "reviews": 4000,
    "marketing": 200,
    "returns": 800,
}
"""Row counts mandated by ``docs/CONTRACTS.md`` §1.8."""

# Categorical vocabularies. Kept next to each other so the "business language"
# of the dataset is reviewable in one place.

LOYALTY_TIERS: tuple[tuple[str, float], ...] = (
    ("bronze", 0.46),
    ("silver", 0.30),
    ("gold", 0.17),
    ("platinum", 0.07),
)
GENDERS: tuple[str, ...] = ("female", "male", "non_binary", "prefer_not_to_say")
COUNTRY_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("US", 0.62),
    ("CA", 0.09),
    ("GB", 0.09),
    ("DE", 0.06),
    ("FR", 0.05),
    ("AU", 0.04),
    ("IN", 0.03),
    ("JP", 0.02),
)
COUNTRY_CURRENCY: dict[str, str] = {
    "US": "USD",
    "CA": "CAD",
    "GB": "GBP",
    "DE": "EUR",
    "FR": "EUR",
    "AU": "AUD",
    "IN": "INR",
    "JP": "JPY",
}
COUNTRY_TAX_RATE: dict[str, Decimal] = {
    "US": Decimal("0.0725"),
    "CA": Decimal("0.13"),
    "GB": Decimal("0.20"),
    "DE": Decimal("0.19"),
    "FR": Decimal("0.20"),
    "AU": Decimal("0.10"),
    "IN": Decimal("0.18"),
    "JP": Decimal("0.10"),
}

ORDER_STATUSES: tuple[tuple[str, float], ...] = (
    ("delivered", 0.54),
    ("shipped", 0.12),
    ("confirmed", 0.11),
    ("pending", 0.06),
    ("cancelled", 0.10),
    ("refunded", 0.07),
)
ORDER_CHANNELS: tuple[tuple[str, float], ...] = (
    ("web", 0.42),
    ("mobile", 0.31),
    ("store", 0.16),
    ("marketplace", 0.08),
    ("phone", 0.03),
)
REVENUE_STATUSES: frozenset[str] = frozenset({"confirmed", "shipped", "delivered"})
"""Order states that contribute to ``customers.lifetime_value``."""

PRODUCT_TAXONOMY: dict[str, tuple[str, ...]] = {
    "Electronics": ("Audio", "Computing", "Mobile", "Smart Home", "Wearables"),
    "Apparel": ("Menswear", "Womenswear", "Footwear", "Outerwear", "Accessories"),
    "Home & Garden": ("Kitchen", "Furniture", "Bedding", "Outdoor", "Lighting"),
    "Beauty": ("Skincare", "Haircare", "Fragrance", "Cosmetics"),
    "Grocery": ("Pantry", "Beverages", "Snacks", "Frozen"),
    "Sports": ("Fitness", "Cycling", "Team Sports", "Outdoor Recreation"),
    "Toys": ("Building Sets", "Games", "Plush", "Educational"),
    "Health": ("Supplements", "Personal Care", "Medical Devices"),
}
PRODUCT_ADJECTIVES: tuple[str, ...] = (
    "Classic", "Premium", "Everyday", "Pro", "Compact", "Ultra", "Essential",
    "Heritage", "Studio", "Traveller", "Signature", "Core", "Lite", "Max",
)
PRODUCT_NOUNS: tuple[str, ...] = (
    "Headphones", "Backpack", "Kettle", "Sneakers", "Desk Lamp", "Jacket",
    "Blender", "Yoga Mat", "Serum", "Notebook", "Speaker", "Cookware Set",
    "Water Bottle", "Duvet", "Trainers", "Monitor", "Keyboard", "Chair",
)
BRANDS: tuple[str, ...] = (
    "Northwind", "Aurora", "Vertex", "Lumen", "Kestrel", "Bluepeak", "Solace",
    "Ironwood", "Marlow", "Cadence", "Halcyon", "RetailX Essentials",
)

PAYMENT_METHODS: tuple[tuple[str, float], ...] = (
    ("credit_card", 0.44),
    ("debit_card", 0.20),
    ("paypal", 0.14),
    ("apple_pay", 0.12),
    ("gift_card", 0.06),
    ("bnpl", 0.04),
)
CARD_METHODS: frozenset[str] = frozenset({"credit_card", "debit_card"})
PAYMENT_STATUSES: tuple[tuple[str, float], ...] = (
    ("captured", 0.76),
    ("authorized", 0.06),
    ("failed", 0.05),
    ("refunded", 0.07),
    ("chargeback", 0.02),
    ("pending", 0.04),
)
PAYMENT_PROCESSORS: tuple[tuple[str, float], ...] = (
    ("stripe", 0.40),
    ("adyen", 0.28),
    ("braintree", 0.14),
    ("worldpay", 0.10),
    ("checkout_com", 0.08),
)

STORE_TYPES: tuple[tuple[str, float], ...] = (
    ("standard", 0.46),
    ("flagship", 0.16),
    ("outlet", 0.18),
    ("popup", 0.08),
    ("fulfillment_center", 0.12),
)
STORE_REGIONS: tuple[str, ...] = (
    "North America East", "North America West", "North America Central",
    "UK & Ireland", "Western Europe", "Central Europe", "APAC", "ANZ",
)

STORE_JOB_TITLES: tuple[str, ...] = (
    "Assistant Store Manager", "Sales Associate", "Senior Sales Associate",
    "Cashier", "Visual Merchandiser", "Stock Associate", "Shift Supervisor",
)
STORE_MANAGER_TITLE = "Store Manager"
HEAD_OFFICE_ROLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Merchandising", ("Buyer", "Category Manager", "Merchandise Planner")),
    ("Supply Chain", ("Demand Planner", "Logistics Analyst", "Inventory Manager")),
    ("Finance", ("Financial Analyst", "Controller", "Accounts Payable Clerk")),
    ("Marketing", ("Growth Marketer", "Campaign Manager", "Brand Strategist")),
    ("Technology", ("Software Engineer", "Data Engineer", "Platform Architect")),
    ("People", ("HR Business Partner", "Recruiter", "People Operations Lead")),
)
EMPLOYMENT_STATUSES: tuple[tuple[str, float], ...] = (
    ("active", 0.82),
    ("on_leave", 0.06),
    ("terminated", 0.12),
)

SHIPMENT_CARRIERS: tuple[tuple[str, float], ...] = (
    ("UPS", 0.30),
    ("FedEx", 0.26),
    ("DHL", 0.18),
    ("USPS", 0.16),
    ("Royal Mail", 0.06),
    ("Australia Post", 0.04),
)

RETURN_REASONS: tuple[tuple[str, float], ...] = (
    ("wrong_size", 0.26),
    ("changed_mind", 0.22),
    ("not_as_described", 0.17),
    ("damaged", 0.15),
    ("defective", 0.12),
    ("late_delivery", 0.08),
)
RETURN_STATUSES: tuple[tuple[str, float], ...] = (
    ("refunded", 0.44),
    ("received", 0.18),
    ("in_transit", 0.12),
    ("approved", 0.11),
    ("requested", 0.09),
    ("rejected", 0.06),
)
NON_RESTOCKING_REASONS: frozenset[str] = frozenset({"damaged", "defective", "late_delivery"})
CONDITION_GRADES: tuple[tuple[str, float], ...] = (
    ("new", 0.30),
    ("like_new", 0.34),
    ("refurbish", 0.24),
    ("scrap", 0.12),
)
RESELLABLE_GRADES: frozenset[str] = frozenset({"new", "like_new"})

MARKETING_CHANNELS: tuple[tuple[str, float], ...] = (
    ("paid_search", 0.26),
    ("paid_social", 0.24),
    ("email", 0.20),
    ("display", 0.14),
    ("affiliate", 0.10),
    ("direct_mail", 0.06),
)
MARKETING_THEMES: tuple[str, ...] = (
    "Spring Refresh", "Summer Sale", "Back to School", "Black Friday",
    "Festive Gifting", "New Year Reset", "Loyalty Winback", "Always On Prospecting",
    "Clearance Push", "New Arrivals",
)
MARKETING_SEGMENTS: tuple[str, ...] = (
    "high_value_loyalists", "lapsed_90d", "new_customers", "price_sensitive",
    "premium_browsers", "family_shoppers", "young_professionals", "bargain_hunters",
)

REVIEW_TITLES_POSITIVE: tuple[str, ...] = (
    "Exactly what I needed", "Great value for money", "Better than expected",
    "Would buy again", "Excellent quality", "Fast delivery, perfect item",
)
REVIEW_TITLES_NEUTRAL: tuple[str, ...] = (
    "Does the job", "Fine, with caveats", "Decent but not outstanding",
    "Good, a few niggles",
)
REVIEW_TITLES_NEGATIVE: tuple[str, ...] = (
    "Disappointed", "Not as described", "Broke within a week",
    "Would not recommend", "Poor quality for the price",
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

Row = dict[str, Any]
"""A single generated record, keyed by column name, holding Python values."""

Dataset = dict[str, list[Row]]
"""All generated tables, keyed by table name."""


class DataIntegrityError(RuntimeError):
    """Raised when a generated value violates the declared ``v1`` schema."""


# --------------------------------------------------------------------------- #
# Schema model
# --------------------------------------------------------------------------- #

_TYPE_PATTERN = re.compile(
    r"^(?P<base>[A-Z]+)(?:\((?P<first>\d+)(?:,\s*(?P<second>\d+))?\))?$"
)


@dataclass(frozen=True)
class ColumnSpec:
    """One column of a ``v1`` table, as declared in the frozen schema.

    Attributes:
        name: Column name; also the CSV header cell.
        data_type: Raw declared type, e.g. ``DECIMAL(10,2)`` or ``VARCHAR(80)``.
        nullable: Whether an empty CSV cell is legal for this column.
        primary_key: Whether the column is the table's primary key.
        unique: Whether values must be distinct across the table.
        foreign_key: ``"<table>.<column>"`` parent reference, or ``None``.
    """

    name: str
    data_type: str
    nullable: bool
    primary_key: bool
    unique: bool
    foreign_key: str | None

    @property
    def base_type(self) -> str:
        """Return the type keyword without its size arguments."""
        match = _TYPE_PATTERN.match(self.data_type)
        if match is None:
            raise DataIntegrityError(f"Unparseable data type {self.data_type!r}")
        return match.group("base")

    @property
    def length(self) -> int | None:
        """Return the declared character length for ``VARCHAR``/``CHAR``."""
        match = _TYPE_PATTERN.match(self.data_type)
        if match is None or match.group("first") is None:
            return None
        if match.group("second") is not None:
            return None
        return int(match.group("first"))

    @property
    def precision_scale(self) -> tuple[int, int] | None:
        """Return ``(precision, scale)`` for ``DECIMAL`` columns."""
        match = _TYPE_PATTERN.match(self.data_type)
        if match is None or match.group("second") is None:
            return None
        return int(match.group("first")), int(match.group("second"))


@dataclass(frozen=True)
class TableSpec:
    """One table of the ``v1`` schema."""

    name: str
    columns: tuple[ColumnSpec, ...]

    @property
    def column_names(self) -> list[str]:
        """Return column names in declaration order (the CSV header)."""
        return [column.name for column in self.columns]

    def column(self, name: str) -> ColumnSpec:
        """Return the spec for ``name``.

        Args:
            name: Column name to look up.

        Returns:
            The matching :class:`ColumnSpec`.

        Raises:
            DataIntegrityError: If the column is not declared on this table.
        """
        for column in self.columns:
            if column.name == name:
                return column
        raise DataIntegrityError(f"{self.name} has no column {name!r}")


@dataclass(frozen=True)
class SchemaCatalog:
    """In-memory view of ``metadata/schemas/v1.json``."""

    version: str
    tables: tuple[TableSpec, ...]

    @classmethod
    def load(cls, path: Path) -> SchemaCatalog:
        """Load and parse a schema version file.

        Args:
            path: Path to a schema JSON document such as ``v1.json``.

        Returns:
            A populated :class:`SchemaCatalog`.

        Raises:
            SystemExit: If the file is missing or malformed.
        """
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:  # pragma: no cover - operator error
            raise SystemExit(f"Schema file not found: {path}") from exc
        except json.JSONDecodeError as exc:  # pragma: no cover - operator error
            raise SystemExit(f"Schema file {path} is not valid JSON: {exc}") from exc

        tables = tuple(
            TableSpec(
                name=table["name"],
                columns=tuple(
                    ColumnSpec(
                        name=column["name"],
                        data_type=column["data_type"],
                        nullable=bool(column["nullable"]),
                        primary_key=bool(column.get("primary_key", False)),
                        unique=bool(column.get("unique", False)),
                        foreign_key=column.get("foreign_key"),
                    )
                    for column in table["columns"]
                ),
            )
            for table in payload["tables"]
        )
        return cls(version=payload["version"], tables=tables)

    @property
    def table_names(self) -> list[str]:
        """Return table names in schema declaration order."""
        return [table.name for table in self.tables]

    def table(self, name: str) -> TableSpec:
        """Return the spec for table ``name``.

        Args:
            name: Table name to look up.

        Returns:
            The matching :class:`TableSpec`.

        Raises:
            DataIntegrityError: If the table is not part of this schema version.
        """
        for table in self.tables:
            if table.name == name:
                return table
        raise DataIntegrityError(f"Schema {self.version} has no table {name!r}")


# --------------------------------------------------------------------------- #
# Value rendering
# --------------------------------------------------------------------------- #


def render_value(column: ColumnSpec, value: Any) -> str:
    """Render a Python value as the CSV text for ``column``.

    The renderer is deliberately strict: it is the last line of defence between
    a generator bug and a CSV that contradicts the frozen schema.

    Args:
        column: Column the value belongs to.
        value: Python value (``None`` means SQL ``NULL`` / empty cell).

    Returns:
        The exact string to write into the CSV cell.

    Raises:
        DataIntegrityError: If the value is ``None`` for a non-nullable column,
            has the wrong Python type for the declared SQL type, or overflows a
            declared ``CHAR``/``DECIMAL`` width.
    """
    if value is None:
        if not column.nullable:
            raise DataIntegrityError(
                f"Column {column.name!r} is NOT NULL but received None"
            )
        return ""

    base = column.base_type

    if base == "INTEGER":
        if isinstance(value, bool) or not isinstance(value, int):
            raise DataIntegrityError(
                f"Column {column.name!r} is INTEGER but received {value!r}"
            )
        return str(value)

    if base == "BOOLEAN":
        if not isinstance(value, bool):
            raise DataIntegrityError(
                f"Column {column.name!r} is BOOLEAN but received {value!r}"
            )
        return "true" if value else "false"

    if base == "DECIMAL":
        precision_scale = column.precision_scale
        if precision_scale is None:  # pragma: no cover - schema is well-formed
            raise DataIntegrityError(f"{column.name}: DECIMAL without precision")
        precision, scale = precision_scale
        try:
            quantised = Decimal(str(value)).quantize(
                Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP
            )
        except InvalidOperation as exc:
            raise DataIntegrityError(
                f"Column {column.name!r} cannot render {value!r} as DECIMAL"
            ) from exc
        digits = len(quantised.as_tuple().digits)
        exponent = quantised.as_tuple().exponent
        integer_digits = max(digits + int(exponent), 0)
        if integer_digits > precision - scale:
            raise DataIntegrityError(
                f"Column {column.name!r} value {quantised} exceeds "
                f"DECIMAL({precision},{scale})"
            )
        return f"{quantised:f}"

    if base == "DATE":
        if not isinstance(value, date) or isinstance(value, datetime):
            raise DataIntegrityError(
                f"Column {column.name!r} is DATE but received {value!r}"
            )
        return value.isoformat()

    if base == "TIMESTAMP":
        if not isinstance(value, datetime):
            raise DataIntegrityError(
                f"Column {column.name!r} is TIMESTAMP but received {value!r}"
            )
        return value.replace(microsecond=0).isoformat(sep="T")

    if base == "CHAR":
        text = str(value)
        expected = column.length
        if expected is not None and len(text) != expected:
            raise DataIntegrityError(
                f"Column {column.name!r} expects exactly {expected} characters, "
                f"got {text!r}"
            )
        return text

    if base in {"VARCHAR", "TEXT"}:
        text = " ".join(str(value).split())
        limit = column.length
        if limit is not None and len(text) > limit:
            text = text[:limit].rstrip()
        return text

    raise DataIntegrityError(f"Unsupported data type {column.data_type!r}")


def write_table(spec: TableSpec, rows: Sequence[Row], output_dir: Path) -> Path:
    """Write one table to ``<output_dir>/<table>.csv``.

    Args:
        spec: Table spec supplying the header and the rendering rules.
        rows: Generated records keyed by column name.
        output_dir: Directory to write into; created if absent.

    Returns:
        The path that was written.

    Raises:
        DataIntegrityError: If a row carries an unknown column, or any value
            fails :func:`render_value`.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{spec.name}.csv"
    header = spec.column_names
    known = set(header)

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for index, row in enumerate(rows):
            unexpected = set(row) - known
            if unexpected:
                raise DataIntegrityError(
                    f"{spec.name} row {index} has undeclared columns: "
                    f"{sorted(unexpected)}"
                )
            writer.writerow(
                [render_value(column, row.get(column.name)) for column in spec.columns]
            )
    return path


# --------------------------------------------------------------------------- #
# Random helpers
# --------------------------------------------------------------------------- #


def chance(rng: random.Random, probability: float) -> bool:
    """Return ``True`` with the given probability.

    Args:
        rng: Seeded random source.
        probability: Probability in ``[0, 1]``.

    Returns:
        ``True`` with probability ``probability``.
    """
    return rng.random() < probability


def weighted_choice(rng: random.Random, options: Sequence[tuple[str, float]]) -> str:
    """Pick one option from ``(value, weight)`` pairs.

    Args:
        rng: Seeded random source.
        options: Candidate values with relative weights.

    Returns:
        The chosen value.
    """
    values = [value for value, _ in options]
    weights = [weight for _, weight in options]
    return rng.choices(values, weights=weights, k=1)[0]


def random_decimal(
    rng: random.Random, low: float, high: float, scale: int
) -> Decimal:
    """Draw a decimal uniformly from ``[low, high]`` at the given scale.

    Args:
        rng: Seeded random source.
        low: Inclusive lower bound.
        high: Inclusive upper bound.
        scale: Number of decimal places to quantise to.

    Returns:
        A quantised :class:`~decimal.Decimal`.
    """
    raw = Decimal(str(rng.uniform(low, high)))
    return raw.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)


def money(value: Decimal | int | float | str) -> Decimal:
    """Quantise a value to two decimal places (currency scale).

    Args:
        value: Amount to quantise.

    Returns:
        The amount rounded half-up to two decimal places.
    """
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def random_datetime(
    rng: random.Random, start: datetime, end: datetime
) -> datetime:
    """Draw a whole-second timestamp uniformly from ``[start, end]``.

    Args:
        rng: Seeded random source.
        start: Inclusive lower bound.
        end: Inclusive upper bound; clamped to ``start`` when it precedes it.

    Returns:
        A timezone-naive UTC timestamp with second precision.
    """
    if end < start:
        end = start
    span = int((end - start).total_seconds())
    offset = rng.randint(0, span) if span > 0 else 0
    return (start + timedelta(seconds=offset)).replace(microsecond=0)


def random_date(rng: random.Random, start: date, end: date) -> date:
    """Draw a date uniformly from ``[start, end]``.

    Args:
        rng: Seeded random source.
        start: Inclusive lower bound.
        end: Inclusive upper bound; clamped to ``start`` when it precedes it.

    Returns:
        A :class:`datetime.date`.
    """
    if end < start:
        end = start
    return start + timedelta(days=rng.randint(0, (end - start).days))


def clamp_datetime(value: datetime, ceiling: datetime = SIMULATION_NOW) -> datetime:
    """Clamp a timestamp so the simulated world never runs into the future.

    Args:
        value: Candidate timestamp.
        ceiling: Upper bound, defaulting to :data:`SIMULATION_NOW`.

    Returns:
        ``min(value, ceiling)``.
    """
    return min(value, ceiling)


# --------------------------------------------------------------------------- #
# Reference pools
# --------------------------------------------------------------------------- #

FactT = TypeVar("FactT")


class ReferencePool(Generic[FactT]):
    """Keys of an already-generated parent table, plus the facts children need.

    Foreign keys are only ever drawn from a pool, which is what guarantees
    referential integrity: a child cannot invent a parent that was not
    generated. Pools also carry a small "fact" record per key (an order's date
    and total, a product's price, a store's country) so children can stay
    consistent with their parent rather than merely pointing at it.
    """

    def __init__(self, name: str, facts: Mapping[int, FactT]) -> None:
        """Initialise the pool.

        Args:
            name: Parent table name, used in error messages.
            facts: Mapping of primary key to the parent's fact record.
        """
        self._name = name
        self._facts: dict[int, FactT] = dict(facts)
        self._ids: list[int] = list(self._facts)

    @property
    def name(self) -> str:
        """Return the parent table name."""
        return self._name

    @property
    def ids(self) -> list[int]:
        """Return every key in the pool, in generation order."""
        return list(self._ids)

    def __len__(self) -> int:
        """Return the number of keys in the pool."""
        return len(self._ids)

    def __bool__(self) -> bool:
        """Return ``True`` when the pool holds at least one key."""
        return bool(self._ids)

    def fact(self, key: int) -> FactT:
        """Return the fact record for ``key``.

        Args:
            key: Primary key value.

        Returns:
            The parent's fact record.

        Raises:
            DataIntegrityError: If the key is not in the pool.
        """
        try:
            return self._facts[key]
        except KeyError as exc:
            raise DataIntegrityError(
                f"{key!r} is not a valid {self._name} reference"
            ) from exc

    def pick(self, rng: random.Random) -> int:
        """Pick one key uniformly at random.

        Args:
            rng: Seeded random source.

        Returns:
            A key that is guaranteed to exist in the parent table.

        Raises:
            DataIntegrityError: If the pool is empty.
        """
        if not self._ids:
            raise DataIntegrityError(f"Cannot pick from empty {self._name} pool")
        return rng.choice(self._ids)

    def pick_optional(self, rng: random.Random, null_rate: float) -> int | None:
        """Pick a key, or ``None`` with probability ``null_rate``.

        Args:
            rng: Seeded random source.
            null_rate: Probability of returning ``None``.

        Returns:
            A valid key, or ``None`` (also returned when the pool is empty).
        """
        if not self._ids or chance(rng, null_rate):
            return None
        return rng.choice(self._ids)

    def pick_weighted(self, rng: random.Random, weights: Sequence[float]) -> int:
        """Pick a key using per-key weights, e.g. to model heavy buyers.

        Args:
            rng: Seeded random source.
            weights: One weight per key, in :attr:`ids` order.

        Returns:
            The chosen key.

        Raises:
            DataIntegrityError: If the pool is empty or the weights mismatch.
        """
        if not self._ids:
            raise DataIntegrityError(f"Cannot pick from empty {self._name} pool")
        if len(weights) != len(self._ids):
            raise DataIntegrityError(
                f"{self._name}: expected {len(self._ids)} weights, got {len(weights)}"
            )
        return rng.choices(self._ids, weights=list(weights), k=1)[0]

    def sample(self, rng: random.Random, count: int) -> list[int]:
        """Draw ``count`` keys, without replacement where the pool allows it.

        Args:
            rng: Seeded random source.
            count: Number of keys required.

        Returns:
            A list of ``count`` keys (empty when the pool is empty).
        """
        if count <= 0 or not self._ids:
            return []
        if count <= len(self._ids):
            return rng.sample(self._ids, count)
        drawn = rng.sample(self._ids, len(self._ids))
        drawn.extend(rng.choices(self._ids, k=count - len(self._ids)))
        return drawn

    def subset(self, predicate: Callable[[int, FactT], bool]) -> ReferencePool[FactT]:
        """Return a new pool holding only the keys matching ``predicate``.

        Args:
            predicate: Called with ``(key, fact)``; truthy keeps the key.

        Returns:
            A filtered :class:`ReferencePool` sharing the same fact records.
        """
        return ReferencePool(
            self._name,
            {key: fact for key, fact in self._facts.items() if predicate(key, fact)},
        )


# --------------------------------------------------------------------------- #
# Parent fact records
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SupplierFact:
    """Facts about a supplier that downstream tables need."""

    country_code: str
    lead_time_days: int


@dataclass(frozen=True)
class CustomerFact:
    """Facts about a customer that downstream tables need."""

    country_code: str
    created_at: datetime
    postal_code: str | None


@dataclass(frozen=True)
class EmployeeFact:
    """Facts about an employee that downstream tables need."""

    store_id: int | None
    job_title: str
    employment_status: str
    hire_date: date


@dataclass(frozen=True)
class StoreFact:
    """Facts about a store that downstream tables need."""

    country_code: str
    postal_code: str | None
    opened_date: date
    is_active: bool


@dataclass(frozen=True)
class ProductFact:
    """Facts about a product that downstream tables need."""

    unit_price: Decimal
    is_active: bool
    is_discontinued: bool
    launch_date: date | None


@dataclass(frozen=True)
class OrderFact:
    """Facts about an order that downstream tables need."""

    customer_id: int
    store_id: int | None
    order_date: datetime
    order_status: str
    currency_code: str
    total_amount: Decimal


# --------------------------------------------------------------------------- #
# Table generators — one function per table, parents first
# --------------------------------------------------------------------------- #


def generate_suppliers(
    rng: random.Random, fake: Faker, count: int
) -> tuple[list[Row], ReferencePool[SupplierFact]]:
    """Generate the ``suppliers`` table.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.

    Returns:
        The generated rows and a pool of supplier keys.
    """
    rows: list[Row] = []
    facts: dict[int, SupplierFact] = {}

    for supplier_id in range(1, count + 1):
        country = weighted_choice(rng, COUNTRY_WEIGHTS)
        lead_time = rng.randint(3, 75)
        contract_start = random_date(rng, date(2017, 1, 1), SIMULATION_TODAY)
        has_end = chance(rng, 0.72)
        contract_end = (
            contract_start + timedelta(days=rng.randint(365, 1825)) if has_end else None
        )
        supplier_name = fake.company()
        has_contact = chance(rng, 0.88)
        contact_name = fake.name() if has_contact else None
        contact_email = (
            f"{contact_name.split()[0].lower()}.{supplier_id}@"
            f"{re.sub(r'[^a-z0-9]', '', supplier_name.lower())[:18] or 'supplier'}.com"
            if has_contact and chance(rng, 0.94)
            else None
        )

        rows.append(
            {
                "supplier_id": supplier_id,
                "supplier_code": f"SUP-{supplier_id:05d}",
                "supplier_name": supplier_name,
                "contact_name": contact_name,
                "contact_email": contact_email,
                "contact_phone": (
                    fake.numerify("+1-###-###-####")
                    if has_contact and chance(rng, 0.86)
                    else None
                ),
                "country_code": country,
                "lead_time_days": lead_time,
                "quality_score": (
                    random_decimal(rng, 5.4, 9.9, 2) if chance(rng, 0.92) else None
                ),
                "on_time_delivery_rate": (
                    random_decimal(rng, 0.7200, 0.9995, 4) if chance(rng, 0.91) else None
                ),
                "contract_start_date": contract_start,
                "contract_end_date": contract_end,
                "is_preferred": chance(rng, 0.28),
            }
        )
        facts[supplier_id] = SupplierFact(country_code=country, lead_time_days=lead_time)

    return rows, ReferencePool("suppliers", facts)


def generate_customers(
    rng: random.Random, fake: Faker, count: int
) -> tuple[list[Row], ReferencePool[CustomerFact]]:
    """Generate the ``customers`` table.

    ``lifetime_value`` is seeded at zero here and recomputed from the generated
    orders by :func:`apply_derived_measures`.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.

    Returns:
        The generated rows and a pool of customer keys.
    """
    rows: list[Row] = []
    facts: dict[int, CustomerFact] = {}

    for customer_id in range(1, count + 1):
        first_name = fake.first_name()
        last_name = fake.last_name()
        country = weighted_choice(rng, COUNTRY_WEIGHTS)
        created_at = random_datetime(
            rng, datetime(2021, 1, 4, 6, 0, 0), SIMULATION_NOW - timedelta(days=3)
        )
        has_postal = chance(rng, 0.9)
        postal_code = fake.postcode() if has_postal else None

        rows.append(
            {
                "customer_id": customer_id,
                "first_name": first_name,
                "last_name": last_name,
                "email": (
                    f"{first_name}.{last_name}{customer_id}@"
                    f"{fake.free_email_domain()}"
                ).lower(),
                "phone": fake.numerify("+1-###-###-####") if chance(rng, 0.84) else None,
                "age": rng.randint(18, 84) if chance(rng, 0.94) else None,
                "gender": rng.choice(GENDERS) if chance(rng, 0.79) else None,
                "address_line1": fake.street_address() if chance(rng, 0.9) else None,
                "city": fake.city() if chance(rng, 0.92) else None,
                "country_code": country,
                "postal_code": postal_code,
                "loyalty_tier": weighted_choice(rng, LOYALTY_TIERS),
                "lifetime_value": ZERO,
                "marketing_opt_in": chance(rng, 0.58),
                "created_at": created_at,
                "updated_at": (
                    random_datetime(rng, created_at, SIMULATION_NOW)
                    if chance(rng, 0.88)
                    else None
                ),
            }
        )
        facts[customer_id] = CustomerFact(
            country_code=country, created_at=created_at, postal_code=postal_code
        )

    return rows, ReferencePool("customers", facts)


def generate_products(
    rng: random.Random,
    fake: Faker,
    count: int,
    suppliers: ReferencePool[SupplierFact],
) -> tuple[list[Row], ReferencePool[ProductFact]]:
    """Generate the ``products`` table.

    ``rating_avg`` is left null here and recomputed from approved reviews by
    :func:`apply_derived_measures`.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        suppliers: Pool of supplier keys for the soft sourcing reference.

    Returns:
        The generated rows and a pool of product keys.
    """
    rows: list[Row] = []
    facts: dict[int, ProductFact] = {}
    categories = list(PRODUCT_TAXONOMY)

    for product_id in range(1, count + 1):
        category = rng.choice(categories)
        subcategory = (
            rng.choice(PRODUCT_TAXONOMY[category]) if chance(rng, 0.9) else None
        )
        unit_price = random_decimal(rng, 4.99, 1499.0, 2)
        unit_cost = money(unit_price * Decimal(str(round(rng.uniform(0.32, 0.71), 4))))
        launch_date = (
            random_date(rng, date(2019, 1, 1), SIMULATION_TODAY - timedelta(days=14))
            if chance(rng, 0.95)
            else None
        )
        discontinued_date: date | None = None
        if launch_date is not None and chance(rng, 0.12):
            candidate = launch_date + timedelta(days=rng.randint(120, 1500))
            discontinued_date = min(candidate, SIMULATION_TODAY)
        is_active = discontinued_date is None and chance(rng, 0.97)
        created_at = (
            datetime.combine(launch_date, datetime.min.time())
            - timedelta(days=rng.randint(7, 90), seconds=rng.randint(0, 86399))
            if launch_date is not None
            else random_datetime(rng, datetime(2019, 1, 1), SIMULATION_NOW)
        )

        rows.append(
            {
                "product_id": product_id,
                "sku": f"SKU-{category[:3].upper()}-{product_id:05d}",
                "product_name": (
                    f"{rng.choice(PRODUCT_ADJECTIVES)} {rng.choice(PRODUCT_NOUNS)} "
                    f"{rng.choice(('MkI', 'MkII', 'MkIII', 'Series 2', 'Series 5'))}"
                ),
                "category": category,
                "subcategory": subcategory,
                "brand": rng.choice(BRANDS) if chance(rng, 0.88) else None,
                "supplier_id": suppliers.pick_optional(rng, null_rate=0.06),
                "unit_price": unit_price,
                "unit_cost": unit_cost,
                "weight_kg": (
                    random_decimal(rng, 0.05, 28.0, 3) if chance(rng, 0.93) else None
                ),
                "is_active": is_active,
                "launch_date": launch_date,
                "discontinued_date": discontinued_date,
                "rating_avg": None,
                "created_at": clamp_datetime(created_at),
            }
        )
        facts[product_id] = ProductFact(
            unit_price=unit_price,
            is_active=is_active,
            is_discontinued=discontinued_date is not None,
            launch_date=launch_date,
        )

    return rows, ReferencePool("products", facts)


def generate_employees(
    rng: random.Random, fake: Faker, count: int, store_ids: Sequence[int]
) -> tuple[list[Row], ReferencePool[EmployeeFact]]:
    """Generate the ``employees`` table.

    ``stores`` and ``employees`` reference each other, so the store key range is
    fixed up front and passed in; :func:`generate_stores` then picks its manager
    from the employees actually assigned to it.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        store_ids: Keys the ``stores`` table will be generated with.

    Returns:
        The generated rows and a pool of employee keys.
    """
    rows: list[Row] = []
    facts: dict[int, EmployeeFact] = {}
    employee_ids = list(range(1, count + 1))

    store_staff_count = int(count * 0.8) if store_ids else 0
    assignments: list[int | None] = [
        store_ids[index % len(store_ids)] for index in range(store_staff_count)
    ]
    assignments.extend([None] * (count - store_staff_count))
    manager_slots = set(range(min(len(store_ids), store_staff_count)))

    leadership = employee_ids[:3]
    senior = employee_ids[3:12]
    manager_pool = employee_ids[:12]

    for index, employee_id in enumerate(employee_ids):
        store_id = assignments[index]
        if store_id is not None:
            department = "Store Operations"
            job_title = (
                STORE_MANAGER_TITLE
                if index in manager_slots
                else rng.choice(STORE_JOB_TITLES)
            )
        else:
            department, titles = rng.choice(HEAD_OFFICE_ROLES)
            job_title = rng.choice(titles)

        first_name = fake.first_name()
        last_name = fake.last_name()
        hire_date = random_date(
            rng, date(2015, 1, 5), SIMULATION_TODAY - timedelta(days=20)
        )
        employment_status = weighted_choice(rng, EMPLOYMENT_STATUSES)
        termination_date: date | None = None
        if employment_status == "terminated":
            termination_date = random_date(rng, hire_date, SIMULATION_TODAY)

        if employee_id in leadership:
            manager_id: int | None = None
        elif employee_id in senior:
            manager_id = rng.choice(leadership)
        else:
            manager_id = rng.choice(manager_pool)

        rows.append(
            {
                "employee_id": employee_id,
                "employee_number": f"EMP{employee_id:06d}",
                "first_name": first_name,
                "last_name": last_name,
                "work_email": (
                    f"{first_name}.{last_name}{employee_id}@retailx.com"
                ).lower(),
                "store_id": store_id,
                "job_title": job_title,
                "department": department,
                "hire_date": hire_date,
                "termination_date": termination_date,
                "employment_status": employment_status,
                "annual_salary": (
                    random_decimal(rng, 31000, 245000, 2) if chance(rng, 0.9) else None
                ),
                "manager_id": manager_id,
            }
        )
        facts[employee_id] = EmployeeFact(
            store_id=store_id,
            job_title=job_title,
            employment_status=employment_status,
            hire_date=hire_date,
        )

    return rows, ReferencePool("employees", facts)


def generate_stores(
    rng: random.Random,
    fake: Faker,
    store_ids: Sequence[int],
    employees: ReferencePool[EmployeeFact],
) -> tuple[list[Row], ReferencePool[StoreFact]]:
    """Generate the ``stores`` table.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        store_ids: Keys to generate, fixed before ``employees`` was built.
        employees: Pool of employee keys, used to pick each store's manager.

    Returns:
        The generated rows and a pool of store keys.
    """
    rows: list[Row] = []
    facts: dict[int, StoreFact] = {}

    managers_by_store: dict[int, list[int]] = {}
    for employee_id in employees.ids:
        fact = employees.fact(employee_id)
        if (
            fact.store_id is not None
            and fact.job_title == STORE_MANAGER_TITLE
            and fact.employment_status == "active"
        ):
            managers_by_store.setdefault(fact.store_id, []).append(employee_id)

    for store_id in store_ids:
        city = fake.city()
        country = weighted_choice(rng, COUNTRY_WEIGHTS)
        store_type = weighted_choice(rng, STORE_TYPES)
        opened_date = random_date(
            rng, date(2008, 1, 1), SIMULATION_TODAY - timedelta(days=45)
        )
        is_active = chance(rng, 0.92)
        postal_code = fake.postcode() if chance(rng, 0.95) else None
        candidates = managers_by_store.get(store_id, [])
        manager_employee_id = (
            rng.choice(candidates) if candidates and chance(rng, 0.94) else None
        )

        rows.append(
            {
                "store_id": store_id,
                "store_code": f"ST-{store_id:04d}",
                "store_name": f"RetailX {city} {store_type.replace('_', ' ').title()}",
                "store_type": store_type,
                "region": rng.choice(STORE_REGIONS),
                "city": city,
                "country_code": country,
                "postal_code": postal_code,
                "latitude": (
                    random_decimal(rng, -54.0, 64.0, 6) if chance(rng, 0.92) else None
                ),
                "longitude": (
                    random_decimal(rng, -168.0, 174.0, 6) if chance(rng, 0.92) else None
                ),
                "manager_employee_id": manager_employee_id,
                "square_footage": (
                    rng.randint(1200, 92000) if chance(rng, 0.9) else None
                ),
                "opened_date": opened_date,
                "is_active": is_active,
            }
        )
        facts[store_id] = StoreFact(
            country_code=country,
            postal_code=postal_code,
            opened_date=opened_date,
            is_active=is_active,
        )

    return rows, ReferencePool("stores", facts)


def generate_orders(
    rng: random.Random,
    fake: Faker,
    count: int,
    customers: ReferencePool[CustomerFact],
    stores: ReferencePool[StoreFact],
    employees: ReferencePool[EmployeeFact],
) -> tuple[list[Row], ReferencePool[OrderFact]]:
    """Generate the ``orders`` table.

    Money is computed in :class:`~decimal.Decimal` so the invariant
    ``total_amount = subtotal_amount - discount_amount + tax_amount +
    shipping_fee`` holds exactly, to the cent, on every row.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        customers: Pool of customer keys.
        stores: Pool of store keys (nullable reference).
        employees: Pool of employee keys (nullable reference).

    Returns:
        The generated rows and a pool of order keys.
    """
    rows: list[Row] = []
    facts: dict[int, OrderFact] = {}

    # A Pareto-ish buying propensity: a minority of customers place most orders.
    customer_ids = customers.ids
    purchase_weights = [rng.paretovariate(1.6) for _ in customer_ids]

    staff_by_store: dict[int, list[int]] = {}
    for employee_id in employees.ids:
        fact = employees.fact(employee_id)
        if fact.store_id is not None and fact.employment_status != "terminated":
            staff_by_store.setdefault(fact.store_id, []).append(employee_id)

    window_start = datetime(2024, 1, 1, 0, 0, 0)

    for order_id in range(1, count + 1):
        customer_id = customers.pick_weighted(rng, purchase_weights)
        customer = customers.fact(customer_id)
        country = customer.country_code

        channel = weighted_choice(rng, ORDER_CHANNELS)
        store_id: int | None = None
        if stores and (channel == "store" or chance(rng, 0.24)):
            store_id = stores.pick(rng)
        employee_id: int | None = None
        if store_id is not None:
            candidates = staff_by_store.get(store_id, [])
            if candidates and chance(rng, 0.82):
                employee_id = rng.choice(candidates)

        earliest = max(window_start, customer.created_at)
        order_date = random_datetime(rng, earliest, SIMULATION_NOW)

        item_count = rng.choices(
            [1, 2, 3, 4, 5, 6, 8, 11], weights=[26, 24, 18, 12, 8, 6, 4, 2], k=1
        )[0]
        average_price = random_decimal(rng, 6.5, 240.0, 2)
        subtotal = money(average_price * item_count)
        discount_rate = (
            Decimal(str(round(rng.uniform(0.05, 0.30), 4)))
            if chance(rng, 0.38)
            else Decimal("0")
        )
        discount = money(subtotal * discount_rate)
        taxable = subtotal - discount
        tax = money(taxable * COUNTRY_TAX_RATE.get(country, Decimal("0.08")))
        shipping = (
            ZERO
            if chance(rng, 0.42)
            else money(Decimal(str(rng.choice([4.99, 6.99, 9.99, 14.99, 24.99]))))
        )
        total = subtotal - discount + tax + shipping

        status = weighted_choice(rng, ORDER_STATUSES)
        currency = COUNTRY_CURRENCY.get(country, "USD")

        rows.append(
            {
                "order_id": order_id,
                "customer_id": customer_id,
                "store_id": store_id,
                "employee_id": employee_id,
                "order_date": order_date,
                "order_status": status,
                "channel": channel,
                "currency_code": currency,
                "subtotal_amount": subtotal,
                "discount_amount": discount,
                "tax_amount": tax,
                "shipping_fee": shipping,
                "total_amount": total,
                "item_count": item_count,
                "promo_code": (
                    f"{rng.choice(('SAVE', 'WELCOME', 'VIP', 'FLASH', 'LOYAL'))}"
                    f"{rng.randint(5, 40)}"
                    if discount > ZERO and chance(rng, 0.74)
                    else None
                ),
                "updated_at": (
                    random_datetime(
                        rng,
                        order_date,
                        clamp_datetime(order_date + timedelta(days=21)),
                    )
                    if chance(rng, 0.86)
                    else None
                ),
            }
        )
        facts[order_id] = OrderFact(
            customer_id=customer_id,
            store_id=store_id,
            order_date=order_date,
            order_status=status,
            currency_code=currency,
            total_amount=total,
        )

    return rows, ReferencePool("orders", facts)


def generate_payments(
    rng: random.Random,
    fake: Faker,
    count: int,
    orders: ReferencePool[OrderFact],
) -> list[Row]:
    """Generate the ``payments`` table.

    Payments are raised against orders that were not cancelled. Roughly one in
    fifteen orders is split-tendered across two rows whose amounts sum exactly
    to the order total; every other payment carries the full order total.
    ``refunded_amount`` never exceeds ``amount``.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        orders: Pool of order keys.

    Returns:
        The generated rows.
    """
    if not orders:
        return []

    payable = orders.subset(lambda _, fact: fact.order_status != "cancelled")
    if not payable:
        payable = orders

    # Decide the order for each payment slot, allowing split tender pairs.
    order_slots: list[tuple[int, int, int]] = []  # (order_id, part_index, part_count)
    remaining = count
    distinct_needed = max(1, int(count * 0.94))
    candidate_orders = payable.sample(rng, distinct_needed)
    cursor = 0
    while remaining > 0:
        order_id = candidate_orders[cursor % len(candidate_orders)]
        cursor += 1
        if remaining >= 2 and chance(rng, 0.07):
            order_slots.append((order_id, 0, 2))
            order_slots.append((order_id, 1, 2))
            remaining -= 2
        else:
            order_slots.append((order_id, 0, 1))
            remaining -= 1

    rows: list[Row] = []
    for index, (order_id, part_index, part_count) in enumerate(order_slots, start=1):
        order = orders.fact(order_id)
        if part_count == 1:
            amount = order.total_amount
        elif part_index == 0:
            amount = money(order.total_amount * Decimal("0.5"))
        else:
            amount = order.total_amount - money(order.total_amount * Decimal("0.5"))
        amount = max(amount, ZERO)

        method = weighted_choice(rng, PAYMENT_METHODS)
        status = weighted_choice(rng, PAYMENT_STATUSES)
        if order.order_status == "refunded" and chance(rng, 0.8):
            status = "refunded"
        elif order.order_status == "delivered" and status == "pending":
            status = "captured"

        authorized_at: datetime | None = None
        captured_at: datetime | None = None
        if status != "failed" and status != "pending":
            authorized_at = clamp_datetime(
                order.order_date + timedelta(seconds=rng.randint(5, 900))
            )
            if status != "authorized":
                captured_at = clamp_datetime(
                    authorized_at + timedelta(seconds=rng.randint(60, 172800))
                )
        elif status == "pending" and chance(rng, 0.3):
            authorized_at = clamp_datetime(
                order.order_date + timedelta(seconds=rng.randint(5, 900))
            )

        if status == "refunded":
            refunded = amount if chance(rng, 0.72) else money(amount * Decimal("0.5"))
        elif status == "chargeback":
            refunded = amount
        elif status == "captured" and chance(rng, 0.04):
            refunded = money(amount * Decimal(str(round(rng.uniform(0.1, 0.6), 3))))
        else:
            refunded = ZERO
        refunded = min(refunded, amount)

        rows.append(
            {
                "payment_id": index,
                "order_id": order_id,
                "customer_id": order.customer_id,
                "payment_method": method,
                "payment_status": status,
                "amount": amount,
                "currency_code": order.currency_code,
                "card_last_four": (
                    f"{rng.randint(0, 9999):04d}" if method in CARD_METHODS else None
                ),
                "processor": weighted_choice(rng, PAYMENT_PROCESSORS),
                "processor_reference": (
                    f"txn_{fake.lexify('??????????', letters='abcdef0123456789')}"
                    f"{index:07d}"
                    if chance(rng, 0.95)
                    else None
                ),
                "authorized_at": authorized_at,
                "captured_at": captured_at,
                "refunded_amount": refunded,
                "is_fraud_flagged": (
                    True if status == "chargeback" else chance(rng, 0.015)
                ),
            }
        )

    return rows


def generate_inventory(
    rng: random.Random,
    fake: Faker,
    count: int,
    products: ReferencePool[ProductFact],
    stores: ReferencePool[StoreFact],
) -> list[Row]:
    """Generate the ``inventory`` table.

    Each row is a distinct product/store pair (where the pools allow it) and
    satisfies ``quantity_available = quantity_on_hand - quantity_reserved``.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        products: Pool of product keys.
        stores: Pool of store keys.

    Returns:
        The generated rows.
    """
    if not products or not stores:
        return []

    product_ids = products.ids
    store_ids = stores.ids
    total_pairs = len(product_ids) * len(store_ids)
    pair_count = min(count, total_pairs)
    chosen = rng.sample(range(total_pairs), pair_count)
    pairs = [
        (product_ids[index // len(store_ids)], store_ids[index % len(store_ids)])
        for index in chosen
    ]
    while len(pairs) < count:  # only reachable via aggressive --rows overrides
        pairs.append((products.pick(rng), stores.pick(rng)))

    rows: list[Row] = []
    for inventory_id, (product_id, store_id) in enumerate(pairs, start=1):
        product = products.fact(product_id)
        on_hand = rng.choices(
            [0, rng.randint(1, 25), rng.randint(26, 180), rng.randint(181, 900)],
            weights=[6, 24, 46, 24],
            k=1,
        )[0]
        reserved = rng.randint(0, min(on_hand, max(1, on_hand // 3))) if on_hand else 0
        available = on_hand - reserved
        reorder_point = rng.randint(5, 60)

        if product.is_discontinued:
            stock_status = "discontinued"
        elif available == 0:
            stock_status = "out_of_stock"
        elif available <= reorder_point:
            stock_status = "low_stock"
        else:
            stock_status = "in_stock"

        rows.append(
            {
                "inventory_id": inventory_id,
                "product_id": product_id,
                "store_id": store_id,
                "quantity_on_hand": on_hand,
                "quantity_reserved": reserved,
                "quantity_available": available,
                "reorder_point": reorder_point,
                "reorder_quantity": rng.choice([25, 50, 75, 100, 150, 250]),
                "safety_stock": rng.randint(0, 45),
                "bin_location": (
                    f"A{rng.randint(1, 24):02d}-R{rng.randint(1, 12):02d}"
                    f"-S{rng.randint(1, 8):02d}"
                    if chance(rng, 0.85)
                    else None
                ),
                "last_counted_at": (
                    random_datetime(
                        rng, SIMULATION_NOW - timedelta(days=240), SIMULATION_NOW
                    )
                    if chance(rng, 0.88)
                    else None
                ),
                "last_restocked_at": (
                    random_datetime(
                        rng, SIMULATION_NOW - timedelta(days=120), SIMULATION_NOW
                    )
                    if chance(rng, 0.9)
                    else None
                ),
                "stock_status": stock_status,
            }
        )

    return rows


def generate_shipments(
    rng: random.Random,
    fake: Faker,
    count: int,
    orders: ReferencePool[OrderFact],
    stores: ReferencePool[StoreFact],
    customers: ReferencePool[CustomerFact],
) -> list[Row]:
    """Generate the ``shipments`` table.

    Shipments are only raised against orders that reached a dispatchable state,
    and every timestamp respects ``order_date <= shipped_at <= delivered_at``.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        orders: Pool of order keys.
        stores: Pool of store keys (nullable origin reference).
        customers: Pool of customer keys, used for destination postal codes.

    Returns:
        The generated rows.
    """
    if not orders:
        return []

    shippable = orders.subset(
        lambda _, fact: fact.order_status in {"shipped", "delivered", "refunded"}
    )
    if not shippable:
        shippable = orders

    order_ids = shippable.sample(rng, count)
    rows: list[Row] = []

    for shipment_id, order_id in enumerate(order_ids, start=1):
        order = orders.fact(order_id)
        if order.order_status == "delivered":
            status = weighted_choice(
                rng, (("delivered", 0.92), ("out_for_delivery", 0.05), ("exception", 0.03))
            )
        elif order.order_status == "refunded":
            status = weighted_choice(
                rng, (("returned", 0.55), ("delivered", 0.4), ("exception", 0.05))
            )
        else:
            status = weighted_choice(
                rng,
                (
                    ("in_transit", 0.52),
                    ("out_for_delivery", 0.22),
                    ("label_created", 0.18),
                    ("exception", 0.08),
                ),
            )

        shipped_at: datetime | None = None
        delivered_at: datetime | None = None
        estimated_delivery: date | None = None

        if status != "label_created":
            shipped_at = clamp_datetime(
                order.order_date + timedelta(seconds=rng.randint(3600, 5 * 86400))
            )
            estimated_delivery = (
                shipped_at + timedelta(days=rng.randint(1, 9))
            ).date()
            if status in {"delivered", "returned"}:
                delivered_at = clamp_datetime(
                    shipped_at + timedelta(seconds=rng.randint(43200, 12 * 86400))
                )
        elif chance(rng, 0.6):
            estimated_delivery = (
                order.order_date + timedelta(days=rng.randint(2, 12))
            ).date()

        customer = customers.fact(order.customer_id) if customers else None
        destination_postal = None
        if chance(rng, 0.95):
            destination_postal = (
                customer.postal_code
                if customer is not None and customer.postal_code
                else fake.postcode()
            )

        rows.append(
            {
                "shipment_id": shipment_id,
                "order_id": order_id,
                "carrier": weighted_choice(rng, SHIPMENT_CARRIERS),
                "tracking_number": (
                    fake.bothify("1Z####??########").upper()
                    if status != "label_created" or chance(rng, 0.4)
                    else None
                ),
                "shipment_status": status,
                "origin_store_id": (
                    stores.pick_optional(rng, null_rate=0.12) if stores else None
                ),
                "destination_postal_code": destination_postal,
                "shipped_at": shipped_at,
                "estimated_delivery_date": estimated_delivery,
                "delivered_at": delivered_at,
                "shipping_cost": random_decimal(rng, 2.75, 62.0, 2),
                "weight_kg": (
                    random_decimal(rng, 0.08, 32.0, 3) if chance(rng, 0.92) else None
                ),
                "is_expedited": chance(rng, 0.18),
            }
        )

    return rows


def generate_reviews(
    rng: random.Random,
    fake: Faker,
    count: int,
    products: ReferencePool[ProductFact],
    customers: ReferencePool[CustomerFact],
    orders: ReferencePool[OrderFact],
) -> list[Row]:
    """Generate the ``reviews`` table.

    Three quarters of reviews are tied to a real order; for those the author is
    the order's customer and ``submitted_at`` follows ``order_date``. The rest
    are unsolicited reviews with a null ``order_id``.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        products: Pool of product keys.
        customers: Pool of customer keys.
        orders: Pool of order keys (nullable reference).

    Returns:
        The generated rows.
    """
    if not products or not customers:
        return []

    delivered = orders.subset(
        lambda _, fact: fact.order_status in {"delivered", "shipped"}
    )
    linkable = delivered if delivered else orders

    rows: list[Row] = []
    for review_id in range(1, count + 1):
        order_id: int | None = None
        if linkable and chance(rng, 0.75):
            order_id = linkable.pick(rng)

        if order_id is not None:
            order = orders.fact(order_id)
            customer_id = order.customer_id
            submitted_at = clamp_datetime(
                order.order_date + timedelta(days=rng.randint(2, 75))
            )
        else:
            customer_id = customers.pick(rng)
            submitted_at = random_datetime(
                rng, SIMULATION_NOW - timedelta(days=730), SIMULATION_NOW
            )

        rating = (
            rng.choices([5, 4, 3, 2, 1], weights=[44, 27, 14, 8, 7], k=1)[0]
            if chance(rng, 0.96)
            else None
        )
        if rating is None:
            title_pool = REVIEW_TITLES_NEUTRAL
            sentiment_low, sentiment_high = -0.3, 0.4
        elif rating >= 4:
            title_pool = REVIEW_TITLES_POSITIVE
            sentiment_low, sentiment_high = 0.35, 0.995
        elif rating == 3:
            title_pool = REVIEW_TITLES_NEUTRAL
            sentiment_low, sentiment_high = -0.2, 0.35
        else:
            title_pool = REVIEW_TITLES_NEGATIVE
            sentiment_low, sentiment_high = -0.995, -0.1

        moderation_status = weighted_choice(
            rng, (("approved", 0.79), ("rejected", 0.13), ("pending", 0.08))
        )
        moderated_at = (
            clamp_datetime(submitted_at + timedelta(seconds=rng.randint(600, 259200)))
            if moderation_status != "pending"
            else None
        )

        rows.append(
            {
                "review_id": review_id,
                "product_id": products.pick(rng),
                "customer_id": customer_id,
                "order_id": order_id,
                "rating": rating,
                "title": rng.choice(title_pool) if chance(rng, 0.92) else None,
                "body": (
                    " ".join(fake.sentences(nb=rng.randint(1, 4)))
                    if chance(rng, 0.88)
                    else None
                ),
                "sentiment_score": (
                    random_decimal(rng, sentiment_low, sentiment_high, 3)
                    if chance(rng, 0.94)
                    else None
                ),
                "is_verified_purchase": order_id is not None,
                "helpful_votes": rng.choices(
                    [0, rng.randint(1, 9), rng.randint(10, 80), rng.randint(81, 420)],
                    weights=[34, 40, 20, 6],
                    k=1,
                )[0],
                "submitted_at": submitted_at,
                "moderated_at": moderated_at,
                "moderation_status": moderation_status,
            }
        )

    return rows


def generate_marketing(
    rng: random.Random,
    fake: Faker,
    count: int,
    employees: ReferencePool[EmployeeFact],
) -> list[Row]:
    """Generate the ``marketing`` table.

    Funnel measures respect ``conversions <= clicks <= impressions`` and spend
    never exceeds the approved budget.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        employees: Pool of employee keys (nullable owner reference).

    Returns:
        The generated rows.
    """
    marketers = employees.subset(
        lambda _, fact: fact.employment_status == "active"
    )
    owner_pool = marketers if marketers else employees

    rows: list[Row] = []
    for campaign_id in range(1, count + 1):
        channel = weighted_choice(rng, MARKETING_CHANNELS)
        start_date = random_date(rng, date(2024, 1, 1), SIMULATION_TODAY)
        end_date = (
            min(start_date + timedelta(days=rng.randint(7, 180)), date(2027, 6, 30))
            if chance(rng, 0.85)
            else None
        )

        budget = random_decimal(rng, 5000, 480000, 2)
        spend = money(budget * Decimal(str(round(rng.uniform(0.18, 1.0), 4))))
        impressions = rng.randint(20_000, 9_500_000)
        clicks = int(impressions * rng.uniform(0.004, 0.065))
        conversions = int(clicks * rng.uniform(0.008, 0.09))
        attributed_revenue = money(
            Decimal(conversions) * random_decimal(rng, 22.0, 190.0, 2)
        )

        has_age_target = chance(rng, 0.72)
        target_age_min = rng.choice([18, 21, 25, 30, 35, 45]) if has_age_target else None
        target_age_max = (
            target_age_min + rng.choice([9, 14, 19, 24, 34])
            if target_age_min is not None
            else None
        )

        rows.append(
            {
                "campaign_id": campaign_id,
                "campaign_name": (
                    f"{rng.choice(MARKETING_THEMES)} {start_date.year} - "
                    f"{channel.replace('_', ' ').title()} #{campaign_id:03d}"
                ),
                "channel": channel,
                "segment_name": (
                    rng.choice(MARKETING_SEGMENTS) if chance(rng, 0.82) else None
                ),
                "start_date": start_date,
                "end_date": end_date,
                "budget_amount": budget,
                "spend_amount": spend,
                "impressions": impressions,
                "clicks": clicks,
                "conversions": conversions,
                "attributed_revenue": attributed_revenue,
                "target_age_min": target_age_min,
                "target_age_max": target_age_max,
                "owner_employee_id": owner_pool.pick_optional(rng, null_rate=0.1),
            }
        )

    return rows


def generate_returns(
    rng: random.Random,
    fake: Faker,
    count: int,
    orders: ReferencePool[OrderFact],
    products: ReferencePool[ProductFact],
) -> list[Row]:
    """Generate the ``returns`` table.

    Every return points at a real order that was actually fulfilled, the RMA
    timeline runs ``order_date <= requested_at <= approved_at <= received_at``,
    and the refund never exceeds the value of the originating order.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        count: Number of rows to generate.
        orders: Pool of order keys.
        products: Pool of product keys.

    Returns:
        The generated rows.
    """
    if not orders or not products:
        return []

    returnable = orders.subset(
        lambda _, fact: fact.order_status in {"delivered", "shipped", "refunded"}
    )
    if not returnable:
        returnable = orders

    order_ids = returnable.sample(rng, count)
    rows: list[Row] = []

    for return_id, order_id in enumerate(order_ids, start=1):
        order = orders.fact(order_id)
        product_id = products.pick(rng)
        product = products.fact(product_id)

        quantity = rng.choices([1, 2, 3], weights=[80, 15, 5], k=1)[0]
        gross_value = min(money(product.unit_price * quantity), order.total_amount)
        reason = weighted_choice(rng, RETURN_REASONS)
        restocking_fee = (
            ZERO
            if reason in NON_RESTOCKING_REASONS or chance(rng, 0.62)
            else min(
                money(gross_value * Decimal(str(round(rng.uniform(0.05, 0.15), 4)))),
                gross_value,
            )
        )
        refund_amount = gross_value - restocking_fee

        status = weighted_choice(rng, RETURN_STATUSES)
        requested_at = clamp_datetime(
            order.order_date + timedelta(days=rng.randint(1, 45))
        )
        approved_at: datetime | None = None
        received_at: datetime | None = None
        if status not in {"requested", "rejected"}:
            approved_at = clamp_datetime(
                requested_at + timedelta(seconds=rng.randint(3600, 6 * 86400))
            )
            if status in {"received", "refunded"}:
                received_at = clamp_datetime(
                    approved_at + timedelta(seconds=rng.randint(86400, 15 * 86400))
                )

        condition_grade = (
            weighted_choice(rng, CONDITION_GRADES) if received_at is not None else None
        )
        if status == "rejected":
            refund_amount = ZERO
            restocking_fee = ZERO

        rows.append(
            {
                "return_id": return_id,
                "order_id": order_id,
                "product_id": product_id,
                "customer_id": order.customer_id,
                "return_reason": reason,
                "return_status": status,
                "quantity_returned": quantity,
                "refund_amount": refund_amount,
                "restocking_fee": restocking_fee,
                "requested_at": requested_at,
                "approved_at": approved_at,
                "received_at": received_at,
                "condition_grade": condition_grade,
                "is_resellable": (
                    condition_grade in RESELLABLE_GRADES
                    if condition_grade is not None
                    else False
                ),
            }
        )

    return rows


# --------------------------------------------------------------------------- #
# Cross-table derived measures
# --------------------------------------------------------------------------- #


def apply_derived_measures(dataset: Dataset) -> None:
    """Recompute measures that are functions of other tables, in place.

    * ``customers.lifetime_value`` becomes the sum of that customer's
      revenue-recognised order totals.
    * ``products.rating_avg`` becomes the mean approved review rating, and stays
      ``NULL`` until the SKU has five approved ratings, exactly as the column
      description promises.

    Args:
        dataset: All generated tables, mutated in place.
    """
    revenue_by_customer: dict[int, Decimal] = {}
    for order in dataset.get("orders", []):
        if order["order_status"] in REVENUE_STATUSES:
            key = int(order["customer_id"])
            revenue_by_customer[key] = revenue_by_customer.get(key, ZERO) + order[
                "total_amount"
            ]
    for customer in dataset.get("customers", []):
        customer["lifetime_value"] = money(
            revenue_by_customer.get(int(customer["customer_id"]), ZERO)
        )

    ratings_by_product: dict[int, list[int]] = {}
    for review in dataset.get("reviews", []):
        if review["moderation_status"] == "approved" and review["rating"] is not None:
            ratings_by_product.setdefault(int(review["product_id"]), []).append(
                int(review["rating"])
            )
    for product in dataset.get("products", []):
        ratings = ratings_by_product.get(int(product["product_id"]), [])
        product["rating_avg"] = (
            (Decimal(sum(ratings)) / Decimal(len(ratings))).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            if len(ratings) >= 5
            else None
        )


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #


def build_dataset(
    rng: random.Random, fake: Faker, counts: Mapping[str, int]
) -> Dataset:
    """Generate every table, parents before children.

    Args:
        rng: Seeded random source.
        fake: Seeded Faker instance.
        counts: Row count per table name.

    Returns:
        A mapping of table name to generated rows.
    """
    dataset: Dataset = {}

    LOGGER.info("Generating suppliers (%d rows)", counts["suppliers"])
    dataset["suppliers"], suppliers = generate_suppliers(
        rng, fake, counts["suppliers"]
    )

    LOGGER.info("Generating customers (%d rows)", counts["customers"])
    dataset["customers"], customers = generate_customers(
        rng, fake, counts["customers"]
    )

    LOGGER.info("Generating products (%d rows)", counts["products"])
    dataset["products"], products = generate_products(
        rng, fake, counts["products"], suppliers
    )

    # stores <-> employees are mutually referential; fix the store key range
    # first so both sides can be generated without a dangling reference.
    store_ids = list(range(1, counts["stores"] + 1))

    LOGGER.info("Generating employees (%d rows)", counts["employees"])
    dataset["employees"], employees = generate_employees(
        rng, fake, counts["employees"], store_ids
    )

    LOGGER.info("Generating stores (%d rows)", counts["stores"])
    dataset["stores"], stores = generate_stores(rng, fake, store_ids, employees)

    LOGGER.info("Generating orders (%d rows)", counts["orders"])
    dataset["orders"], orders = generate_orders(
        rng, fake, counts["orders"], customers, stores, employees
    )

    LOGGER.info("Generating payments (%d rows)", counts["payments"])
    dataset["payments"] = generate_payments(rng, fake, counts["payments"], orders)

    LOGGER.info("Generating inventory (%d rows)", counts["inventory"])
    dataset["inventory"] = generate_inventory(
        rng, fake, counts["inventory"], products, stores
    )

    LOGGER.info("Generating shipments (%d rows)", counts["shipments"])
    dataset["shipments"] = generate_shipments(
        rng, fake, counts["shipments"], orders, stores, customers
    )

    LOGGER.info("Generating reviews (%d rows)", counts["reviews"])
    dataset["reviews"] = generate_reviews(
        rng, fake, counts["reviews"], products, customers, orders
    )

    LOGGER.info("Generating marketing (%d rows)", counts["marketing"])
    dataset["marketing"] = generate_marketing(rng, fake, counts["marketing"], employees)

    LOGGER.info("Generating returns (%d rows)", counts["returns"])
    dataset["returns"] = generate_returns(
        rng, fake, counts["returns"], orders, products
    )

    apply_derived_measures(dataset)
    return dataset


def verify_referential_integrity(catalog: SchemaCatalog, dataset: Dataset) -> None:
    """Assert that every declared foreign key resolves to a parent row.

    This runs before anything is written, so a broken run fails loudly instead
    of producing plausible-looking but unusable CSVs.

    Args:
        catalog: Schema whose ``foreign_key`` declarations are authoritative.
        dataset: Generated tables.

    Raises:
        DataIntegrityError: If any foreign key value has no parent row.
    """
    keys: dict[str, set[Any]] = {}
    for table in catalog.tables:
        for column in table.columns:
            if column.primary_key:
                keys[f"{table.name}.{column.name}"] = {
                    row[column.name] for row in dataset.get(table.name, [])
                }

    for table in catalog.tables:
        for column in table.columns:
            if not column.foreign_key:
                continue
            parent = keys.get(column.foreign_key)
            if parent is None:
                raise DataIntegrityError(
                    f"{table.name}.{column.name} references unknown parent key "
                    f"{column.foreign_key!r}"
                )
            for index, row in enumerate(dataset.get(table.name, [])):
                value = row.get(column.name)
                if value is not None and value not in parent:
                    raise DataIntegrityError(
                        f"{table.name}.{column.name} row {index} references "
                        f"{column.foreign_key}={value!r}, which does not exist"
                    )


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def parse_row_overrides(
    values: Iterable[str] | None, valid_tables: Sequence[str]
) -> dict[str, int]:
    """Parse ``--rows table=count`` overrides.

    Accepts repeated flags and comma-separated groups, e.g.
    ``--rows customers=500 --rows orders=2000,returns=10``.

    Args:
        values: Raw ``--rows`` argument values.
        valid_tables: Table names accepted by the current schema.

    Returns:
        A mapping of table name to overridden row count.

    Raises:
        argparse.ArgumentTypeError: On malformed input, an unknown table, or a
            negative count.
    """
    overrides: dict[str, int] = {}
    for raw in values or []:
        for item in raw.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" not in item:
                raise argparse.ArgumentTypeError(
                    f"--rows expects table=count, got {item!r}"
                )
            table, _, count_text = item.partition("=")
            table = table.strip()
            if table not in valid_tables:
                raise argparse.ArgumentTypeError(
                    f"--rows: unknown table {table!r}; expected one of "
                    f"{', '.join(sorted(valid_tables))}"
                )
            try:
                count = int(count_text)
            except ValueError as exc:
                raise argparse.ArgumentTypeError(
                    f"--rows: {count_text!r} is not an integer"
                ) from exc
            if count < 0:
                raise argparse.ArgumentTypeError(
                    f"--rows: {table} count must be >= 0, got {count}"
                )
            overrides[table] = count
    return overrides


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A configured :class:`argparse.ArgumentParser`.
    """
    parser = argparse.ArgumentParser(
        prog="generate_synthetic_data.py",
        description=(
            "Generate deterministic synthetic RetailX CSVs that conform to "
            "metadata/schemas/v1.json."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python backend/scripts/generate_synthetic_data.py\n"
            "  python backend/scripts/generate_synthetic_data.py --seed 7\n"
            "  python backend/scripts/generate_synthetic_data.py "
            "--rows customers=200,orders=1000 --quiet\n"
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Random seed for reproducible output (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write the CSV files into (default: seed/data).",
    )
    parser.add_argument(
        "--rows",
        action="append",
        metavar="TABLE=COUNT",
        help=(
            "Override the row count for a table. Repeatable and comma-separable, "
            "e.g. --rows customers=500 --rows orders=2000."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress output; only warnings and errors are printed.",
    )
    return parser


def configure_logging(quiet: bool) -> None:
    """Configure module logging.

    Args:
        quiet: When ``True``, only warnings and errors are emitted.
    """
    logging.basicConfig(
        level=logging.WARNING if quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stdout,
        force=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point.

    Args:
        argv: Command-line arguments; defaults to ``sys.argv[1:]``.

    Returns:
        ``0`` on success, ``1`` when generation fails validation.
    """
    catalog = SchemaCatalog.load(SCHEMA_PATH)
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    configure_logging(args.quiet)

    try:
        overrides = parse_row_overrides(args.rows, catalog.table_names)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
        return 2  # pragma: no cover - parser.error raises SystemExit

    counts = dict(DEFAULT_ROW_COUNTS)
    counts.update(overrides)
    missing = [name for name in catalog.table_names if name not in counts]
    if missing:
        raise SystemExit(
            "No row count configured for table(s): " + ", ".join(sorted(missing))
        )

    # Determinism: seed the dedicated generator, the stdlib global RNG (so any
    # third-party code that reaches for it is pinned too) and Faker.
    rng = random.Random(args.seed)
    random.seed(args.seed)
    Faker.seed(args.seed)
    fake = Faker("en_US")
    fake.seed_instance(args.seed)

    LOGGER.info(
        "RetailX synthetic data | schema %s | seed %d | output %s",
        catalog.version,
        args.seed,
        args.output_dir,
    )

    try:
        dataset = build_dataset(rng, fake, counts)
        verify_referential_integrity(catalog, dataset)
        output_dir: Path = args.output_dir
        written: list[tuple[str, int, Path]] = []
        for table in catalog.tables:
            path = write_table(table, dataset[table.name], output_dir)
            written.append((table.name, len(dataset[table.name]), path))
    except DataIntegrityError as exc:
        LOGGER.error("Generation failed: %s", exc)
        return 1

    total_rows = sum(rows for _, rows, _ in written)
    for name, rows, path in written:
        LOGGER.info("  %-12s %6d rows -> %s", name, rows, path.name)
    LOGGER.info(
        "Wrote %d tables / %d rows to %s", len(written), total_rows, output_dir
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
