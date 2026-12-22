"""Arrow schemas for every table the generator emits (single source of truth).

Generator, ETL and tests import these; nothing else declares a column. Pandera and Pydantic
models are derived from these schemas in later phases. This module only declares types, it
never reads or writes files (ADR-0010).

Conventions (CLAUDE.md, ADR-0001):
    * ids ``int64``; codes (``class_id``, ``branch_id``, ``currency``) ``string``;
    * money ``decimal128(12,2)``, shares of money ``decimal128(7,4)``;
    * dates ``date32``; timestamps ``timestamp[us, UTC]``; never naive, never float money.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import pyarrow as pa

SCHEMA_VERSION: Final[str] = "1.0.0"

TS: Final[pa.DataType] = pa.timestamp("us", tz="UTC")
MONEY: Final[pa.DataType] = pa.decimal128(12, 2)
FRACTION: Final[pa.DataType] = pa.decimal128(7, 4)
DATE: Final[pa.DataType] = pa.date32()

# Domain vocabularies shared by generator, ETL and quality.
STATUSES: Final[tuple[str, ...]] = ("completed", "cancelled", "no_show")
FLEET_EVENT_TYPES: Final[tuple[str, ...]] = ("added", "removed", "transferred", "reclassified")
VALID_CURRENCY: Final[str] = "UAH"
OPEN_ENDED_DATE: Final[str] = "9999-12-31"
RULE_CODES: Final[tuple[str, ...]] = ("R01", "R02", "R03", "R04", "R05", "R06", "R07")


@dataclass(frozen=True)
class TableSpec:
    """A table contract: Arrow schema plus documentation for the data dictionary.

    Attributes:
        name: Table name (also the directory or file stem).
        layer: ``raw`` (source extract) or ``truth`` (ground-truth bundle).
        grain: One-line description of a row.
        schema: Arrow schema.
        columns: Column documentation, in schema order.
        key: Natural key columns (canonical ordering for content hashes).
        volatile: Columns excluded from content hashes (wall-clock values such as
            ``_ingested_at``); everything else must be deterministic.
    """

    name: str
    layer: str
    grain: str
    schema: pa.Schema
    columns: dict[str, str]
    key: tuple[str, ...]
    volatile: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        missing = set(self.schema.names) ^ set(self.columns)
        if missing:
            raise ValueError(f"{self.name}: schema and column docs differ on {sorted(missing)}")
        if not set(self.volatile) <= set(self.schema.names):
            raise ValueError(f"{self.name}: unknown volatile columns {self.volatile}")

    @property
    def hashed_schema(self) -> pa.Schema:
        """Schema of the columns that enter the content hash (all but ``volatile``)."""
        return pa.schema([f for f in self.schema if f.name not in self.volatile])


Field = tuple[str, pa.DataType, bool, str]


def make_spec(
    name: str,
    layer: str,
    grain: str,
    fields: list[Field],
    key: tuple[str, ...],
    volatile: tuple[str, ...] = (),
) -> TableSpec:
    """Build a :class:`TableSpec` from ``(name, type, nullable, doc)`` tuples."""
    schema = pa.schema([pa.field(n, t, nullable=null) for n, t, null, _ in fields])
    return TableSpec(name, layer, grain, schema, {n: doc for n, _, _, doc in fields}, key, volatile)


def fields_of(spec: TableSpec) -> list[Field]:
    """The ``(name, type, nullable, doc)`` tuples of a spec, to derive related tables."""
    return [(f.name, f.type, f.nullable, spec.columns[f.name]) for f in spec.schema]


_spec = make_spec


BOOKINGS = _spec(
    "bookings",
    "raw",
    "one row per booking version exported by the booking system",
    [
        ("extract_seq", pa.int64(), False, "Monotone export watermark (gaps allowed)."),
        ("extract_ts", TS, False, "Export time (nightly batch after the pickup day)."),
        ("booking_id", pa.int64(), False, "Booking id; duplicates are defect R01."),
        ("vehicle_id", pa.int64(), True, "Vehicle; null is defect R07."),
        ("class_id", pa.string(), False, "Vehicle class at pickup."),
        ("branch_id", pa.string(), False, "Pickup branch."),
        ("booking_ts", TS, False, "When the booking was made (UTC)."),
        ("start_ts", TS, True, "Pickup time (UTC); null is defect R07."),
        ("end_ts", TS, True, "Return time (UTC); null is defect R07."),
        ("status", pa.string(), False, "completed, cancelled or no_show."),
        ("cancelled_ts", TS, True, "Cancellation time; only for status=cancelled."),
        ("price_total", MONEY, True, "Booked amount in `currency`; null is defect R07."),
        ("currency", pa.string(), False, "ISO code; anything but UAH is defect R05."),
    ],
    ("extract_seq",),
)

TARIFF_SNAPSHOTS = _spec(
    "tariff_snapshots",
    "raw",
    "one row per (day, class, branch): the full current tariff table",
    [
        ("snapshot_date", DATE, False, "Date of the daily full snapshot (Europe/Kyiv)."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("price_per_day", MONEY, False, "Tariff valid on snapshot_date."),
        ("currency", pa.string(), False, "ISO currency code."),
    ],
    ("snapshot_date", "class_id", "branch_id"),
)

COST_RULE_SNAPSHOTS = _spec(
    "cost_rule_snapshots",
    "raw",
    "one row per (day, class, branch): the full current cost-rule table",
    [
        ("snapshot_date", DATE, False, "Date of the daily full snapshot (Europe/Kyiv)."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("dpu_per_day", MONEY, False, "Depreciation per available vehicle-day (A-001)."),
        ("fixed_daily_overhead", MONEY, False, "Overhead per available vehicle-day."),
        ("variable_cost_per_rental", MONEY, False, "Cost per rental (cleaning, admin)."),
        ("maintenance_pct", FRACTION, False, "Maintenance as a share of rental revenue."),
    ],
    ("snapshot_date", "class_id", "branch_id"),
)

FLEET_EVENTS = _spec(
    "fleet_events",
    "raw",
    "one row per fleet event",
    [
        ("event_id", pa.int64(), False, "Event id, increasing in time."),
        ("vehicle_id", pa.int64(), False, "Vehicle."),
        ("event_ts", TS, False, "When the event took effect (UTC)."),
        ("event_type", pa.string(), False, "added, removed, transferred or reclassified."),
        ("class_id", pa.string(), False, "Class after the event (last class for removed)."),
        ("branch_id", pa.string(), False, "Branch after the event (last branch for removed)."),
    ],
    ("event_id",),
)

MAINTENANCE = _spec(
    "maintenance",
    "raw",
    "one row per maintenance window",
    [
        ("vehicle_id", pa.int64(), False, "Vehicle out of service."),
        ("start_ts", TS, False, "Start of the window (UTC)."),
        ("end_ts", TS, False, "End of the window (UTC)."),
    ],
    ("vehicle_id", "start_ts"),
)

DIM_CLASS = _spec(
    "dim_class",
    "raw",
    "one row per vehicle class",
    [
        ("class_id", pa.string(), False, "Class code."),
        ("class_name", pa.string(), False, "Display name."),
    ],
    ("class_id",),
)

DIM_BRANCH = _spec(
    "dim_branch",
    "raw",
    "one row per branch",
    [
        ("branch_id", pa.string(), False, "Branch code."),
        ("branch_name", pa.string(), False, "Display name."),
        ("city", pa.string(), False, "City."),
        ("branch_type", pa.string(), False, "airport, city_center, station or suburban."),
        ("price_factor", pa.float64(), False, "Tariff multiplier of the branch type (assumed)."),
        ("demand_factor", pa.float64(), False, "Demand multiplier of the branch type (assumed)."),
    ],
    ("branch_id",),
)

TARIFF_VERSIONS_TRUE = _spec(
    "tariff_versions_true",
    "truth",
    "one row per tariff version (SCD2) as planted",
    [
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("version", pa.int32(), False, "1-based version number within the segment."),
        ("price_per_day", MONEY, False, "Tariff of this version."),
        ("valid_from", DATE, False, "First day (inclusive)."),
        ("valid_to", DATE, False, "First day after the version (exclusive); 9999-12-31 if open."),
        ("is_current", pa.bool_(), False, "True for the last version."),
    ],
    ("class_id", "branch_id", "version"),
)

COST_VERSIONS_TRUE = _spec(
    "cost_versions_true",
    "truth",
    "one row per cost-rule version (SCD2) as planted",
    [
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("version", pa.int32(), False, "1-based version number within the segment."),
        ("dpu_per_day", MONEY, False, "Depreciation per available vehicle-day."),
        ("fixed_daily_overhead", MONEY, False, "Overhead per available vehicle-day."),
        ("variable_cost_per_rental", MONEY, False, "Cost per rental."),
        ("maintenance_pct", FRACTION, False, "Maintenance share of revenue."),
        ("valid_from", DATE, False, "First day (inclusive)."),
        ("valid_to", DATE, False, "First day after the version (exclusive); 9999-12-31 if open."),
        ("is_current", pa.bool_(), False, "True for the last version."),
    ],
    ("class_id", "branch_id", "version"),
)

FLEET_VERSIONS_TRUE = _spec(
    "fleet_versions_true",
    "truth",
    "one row per (vehicle, segment membership) interval (SCD2)",
    [
        ("vehicle_id", pa.int64(), False, "Vehicle."),
        ("version", pa.int32(), False, "1-based version number within the vehicle."),
        ("class_id", pa.string(), False, "Class during the interval."),
        ("branch_id", pa.string(), False, "Branch during the interval."),
        ("added_on", DATE, False, "Local date the vehicle joined the fleet."),
        ("removed_on", DATE, True, "Local date the vehicle left; null while in the fleet."),
        ("valid_from", TS, False, "Interval start (UTC, inclusive)."),
        ("valid_to", TS, False, "Interval end (UTC, exclusive); 9999-12-31 if open."),
        ("is_current", pa.bool_(), False, "True for the last version."),
    ],
    ("vehicle_id", "version"),
)

DEFECTS = _spec(
    "defects",
    "truth",
    "one row per injected defect row in the raw bookings extract",
    [
        ("booking_id", pa.int64(), False, "booking_id of the defect row."),
        ("extract_seq", pa.int64(), False, "extract_seq of the defect row."),
        ("rule_code", pa.string(), False, "DQ rule the row must trip (R01..R07)."),
        ("description", pa.string(), False, "What was injected."),
        ("source_booking_id", pa.int64(), False, "Clean booking the defect was derived from."),
    ],
    ("extract_seq",),
)

EXPECTED_GOLD = _spec(
    "expected_gold",
    "truth",
    "noise-free expectation per (month, class, branch) from fluid mode",
    [
        ("period", DATE, False, "First day of the month (Europe/Kyiv)."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("fleet_count", pa.float64(), False, "Mean vehicles in the fleet during the month."),
        ("available_days", pa.float64(), False, "Expected in-service vehicle-days."),
        ("rented_days", pa.float64(), False, "Expected rented vehicle-days (prorated by day)."),
        ("requests", pa.float64(), False, "Expected gross rental requests (pickup in month)."),
        ("bookings_count", pa.float64(), False, "Expected completed bookings (pickup in month)."),
        ("cancelled_count", pa.float64(), False, "Expected cancelled and no-show bookings."),
        ("lost_demand", pa.float64(), False, "Expected requests lost: no vehicle free."),
        ("revenue", MONEY, False, "Expected recognized revenue (prorated by day)."),
        ("variable_costs", MONEY, False, "Per-rental cost plus maintenance share of revenue."),
        ("fixed_costs", MONEY, False, "(dpu + overhead) x available vehicle-days."),
        ("profit", MONEY, False, "revenue - variable_costs - fixed_costs (may be negative)."),
    ],
    ("period", "class_id", "branch_id"),
)

RAW_TABLES: Final[tuple[TableSpec, ...]] = (
    BOOKINGS,
    TARIFF_SNAPSHOTS,
    COST_RULE_SNAPSHOTS,
    FLEET_EVENTS,
    MAINTENANCE,
    DIM_CLASS,
    DIM_BRANCH,
)
TRUTH_TABLES: Final[tuple[TableSpec, ...]] = (
    BOOKINGS.__class__(
        name="bookings_clean",
        layer="truth",
        grain="one row per clean booking (the raw schema, defect rows removed)",
        schema=BOOKINGS.schema,
        columns=BOOKINGS.columns,
        key=("booking_id",),
    ),
    TARIFF_VERSIONS_TRUE,
    COST_VERSIONS_TRUE,
    FLEET_VERSIONS_TRUE,
    DEFECTS,
    EXPECTED_GOLD,
)
ALL_TABLES: Final[tuple[TableSpec, ...]] = RAW_TABLES + TRUTH_TABLES
TABLES_BY_NAME: Final[dict[str, TableSpec]] = {t.name: t for t in ALL_TABLES}


def schema_hash() -> str:
    """Stable SHA-256 over the generator tables (raw and truth): names, columns, types, nulls.

    Pipeline tables (bronze, silver, gold, DQ) have their own version and hash in
    :mod:`kpitree.contracts.pipeline`, so extending the pipeline never invalidates a generated
    run.
    """
    import hashlib

    digest = hashlib.sha256(SCHEMA_VERSION.encode())
    for table in ALL_TABLES:
        digest.update(table.name.encode())
        for field in table.schema:
            digest.update(f"{field.name}:{field.type}:{field.nullable}".encode())
    return digest.hexdigest()
