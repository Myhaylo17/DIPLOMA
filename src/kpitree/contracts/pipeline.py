"""Contracts of the ETL pipeline: bronze, silver, gold and data-quality tables, DQ rule catalog.

Derived from the generator contracts in :mod:`kpitree.contracts.schemas` wherever a table carries
the same columns, so no column is declared twice. Like ``schemas`` this module only declares
types and never touches storage (ADR-0010).

Layers (KB §2):
    * ``bronze``: raw rows appended per batch, plus lineage columns;
    * ``silver``: clean bookings, SCD2 dimensions, ``vehicle_days``;
    * ``gold``: dimensions, ``fact_bookings`` with the point-in-time tariff, ``gold_kpi_*``;
    * ``dq``: quarantine, warnings, alerts and the per-batch summary.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

import pyarrow as pa

from kpitree.contracts import schemas as s
from kpitree.contracts.schemas import DATE, MONEY, TS, Field, TableSpec, fields_of, make_spec

PIPELINE_SCHEMA_VERSION: Final[str] = "1.1.0"  # 1.1: rule R10

# --- data-quality rule catalog (KB §3.11) -------------------------------------------------


@dataclass(frozen=True)
class DqRule:
    """One rule of the DQ catalog.

    Attributes:
        code: ``R01`` ... ``R10``.
        name: Short machine name shown in the UI and stored in quarantine records.
        severity: ``error`` (quarantine), ``warning`` (passes with a flag) or ``alert``
            (business fact on gold, never a data error).
        description: What the rule checks, in terms of columns.
        title: The defect in plain words.
        checks: What the rule looks for, for a reader who does not know the columns.
        risk: Which indicator would be wrong, and how, without the rule.
        action: What happens to the row.
    """

    code: str
    name: str
    severity: str
    description: str
    title: str
    checks: str
    risk: str
    action: str


_QUARANTINED: Final[str] = (
    "Quarantined: left out of every total, kept with its reason and original record."
)

DQ_RULES: Final[tuple[DqRule, ...]] = (
    DqRule(
        "R01",
        "duplicate_booking_id",
        "error",
        "booking_id seen with a lower extract_seq among rows that pass every rule before it",
        "Same booking received twice",
        "The booking number already arrived earlier in the extract, in a valid record.",
        "Revenue and rented days would be counted twice.",
        "The first valid copy is used. This one is quarantined with its original record.",
    ),
    DqRule(
        "R02",
        "end_not_after_start",
        "error",
        "end_ts <= start_ts",
        "Return before pickup",
        "The return time is not later than the pickup time.",
        "Rented days would be zero or negative, which breaks Utilization and the price per day.",
        _QUARANTINED,
    ),
    DqRule(
        "R03",
        "vehicle_overlap",
        "error",
        "overlaps an earlier-booked rental of the vehicle",
        "One car rented twice at once",
        "A completed rental overlaps another completed rental of the same car.",
        "The same car-day would be sold twice, so Utilization could pass 100% and Revenue "
        "would be inflated.",
        "The rental booked later is quarantined with its original record.",
    ),
    DqRule(
        "R04",
        "no_tariff_on_booking_date",
        "error",
        "no tariff version on booking_date",
        "No tariff on the booking date",
        "No tariff version of this class and branch was valid when the car was booked.",
        "The price effect and the PIT audit would have no true rate to compare with.",
        _QUARANTINED,
    ),
    DqRule(
        "R05",
        "invalid_currency",
        "error",
        "currency is not the single valid code",
        "Wrong currency",
        "The amount is not in hryvnia, the only currency of the accounts.",
        "Foreign amounts would be added to Revenue as if they were hryvnias.",
        _QUARANTINED,
    ),
    DqRule(
        "R06",
        "vehicle_not_in_fleet",
        "error",
        "vehicle not in the fleet at start_ts (completed: for the whole rental, in its segment)",
        "Car not in the fleet",
        "The car was not in the fleet at pickup, was booked in another class or branch than its "
        "own, or left them before the return.",
        "Rented days without available days would push Utilization up.",
        _QUARANTINED,
    ),
    DqRule(
        "R07",
        "missing_mandatory_field",
        "error",
        "a mandatory field is null",
        "Required field is empty",
        "The car, the pickup time, the return time or the price is missing.",
        "The row could not be placed in time or valued, so Revenue and Utilization would "
        "silently miss it.",
        _QUARANTINED,
    ),
    DqRule(
        "R08",
        "price_off_tariff",
        "warning",
        "price_total outside the tariff x days band",
        "Price far from the tariff",
        "The booked amount is outside the band that the tariff and the allowed discount give.",
        "Average price and the price effect may include discounts nobody approved.",
        "Kept and flagged: a completed rental still counts in every total.",
    ),
    DqRule(
        "R09",
        "negative_segment_margin",
        "alert",
        "segment-month profit below zero",
        "Segment lost money in a month",
        "The costs of a class and branch were higher than its revenue in a month.",
        "None for the data: a loss is a business fact. Hiding it would overstate Profit.",
        "No row is touched. The month is only marked as an alert, counted on all data and not "
        "per batch.",
    ),
    DqRule(
        "R10",
        "negative_price",
        "error",
        "price_total < 0",
        "Negative price",
        "The booked amount is below zero.",
        "Revenue and the average price would be lowered by an amount no rental can earn.",
        _QUARANTINED,
    ),
)
DQ_RULES_BY_CODE: Final[dict[str, DqRule]] = {r.code: r for r in DQ_RULES}

# Error rules are applied in this order; a row is quarantined by the first rule it fails and is
# not seen by later rules. The order goes from row-local checks to checks against other rows, so
# a row is never blamed for a conflict with a row that is itself defective: a corrected resend of a
# defective booking is not a duplicate (R01), and a defective rental blocks no car (R03).
ERROR_RULE_ORDER: Final[tuple[str, ...]] = (
    "R07",
    "R10",
    "R02",
    "R05",
    "R04",
    "R06",
    "R01",
    "R03",
)

# --- bronze -------------------------------------------------------------------------------

LINEAGE_FIELDS: Final[list[Field]] = [
    ("_batch_id", pa.string(), False, "ETL batch that appended the row to bronze."),
    ("_ingested_at", TS, False, "Wall-clock time of ingestion (not part of content hashes)."),
    ("_source_file", pa.string(), False, "Raw file the row came from, relative to the data dir."),
    ("_row_hash", pa.string(), False, "SHA-256 of the source columns (idempotent appends)."),
]


def bronze_of(spec: TableSpec) -> TableSpec:
    """Bronze contract of a raw table: its columns plus the lineage columns."""
    return make_spec(
        f"bronze_{spec.name}",
        "bronze",
        f"{spec.grain}, appended once per batch",
        fields_of(spec) + LINEAGE_FIELDS,
        spec.key,
        volatile=("_ingested_at",),
    )


BRONZE_TABLES: Final[tuple[TableSpec, ...]] = tuple(bronze_of(t) for t in s.RAW_TABLES)
BRONZE_BY_SOURCE: Final[dict[str, TableSpec]] = {
    raw.name: bronze for raw, bronze in zip(s.RAW_TABLES, BRONZE_TABLES, strict=True)
}

# --- silver -------------------------------------------------------------------------------

_MANDATORY = {"vehicle_id", "start_ts", "end_ts", "price_total"}


def _non_null(fields: list[Field], names: set[str]) -> list[Field]:
    return [(n, t, False if n in names else null, d) for n, t, null, d in fields]


SILVER_BOOKINGS = make_spec(
    "silver_bookings",
    "silver",
    "one row per accepted booking (bronze minus quarantine)",
    [
        *_non_null(fields_of(s.BOOKINGS), _MANDATORY),
        ("booking_date", DATE, False, "Local date (Europe/Kyiv) of booking_ts; PIT join key."),
        ("pickup_date", DATE, False, "Local date (Europe/Kyiv) of start_ts."),
        ("billing_days", pa.int32(), False, "Rental days billed: round((end - start) / 24 h)."),
        ("dq_warning", pa.string(), True, "R08 if the price is outside the tariff band."),
        ("_batch_id", pa.string(), False, "Bronze batch of the row."),
    ],
    ("booking_id",),
)


def _renamed(spec: TableSpec, name: str, layer: str, grain: str) -> TableSpec:
    return make_spec(name, layer, grain, fields_of(spec), spec.key)


DIM_TARIFFS = _renamed(
    s.TARIFF_VERSIONS_TRUE, "dim_tariffs", "silver", "one tariff version (SCD2, from snapshots)"
)
DIM_COST_RULES = _renamed(
    s.COST_VERSIONS_TRUE, "dim_cost_rules", "silver", "one cost-rule version (SCD2, snapshots)"
)
DIM_FLEET = _renamed(
    s.FLEET_VERSIONS_TRUE, "dim_fleet", "silver", "one vehicle membership interval (SCD2, events)"
)
SILVER_MAINTENANCE = _renamed(
    s.MAINTENANCE, "silver_maintenance", "silver", "one maintenance window (deduplicated)"
)

VEHICLE_DAYS = make_spec(
    "vehicle_days",
    "silver",
    "one row per vehicle x local day x fleet version the vehicle was in the fleet",
    [
        ("vehicle_id", pa.int64(), False, "Vehicle."),
        ("date", DATE, False, "Local calendar day (Europe/Kyiv)."),
        ("fleet_version", pa.int32(), False, "dim_fleet version covering this part of the day."),
        ("class_id", pa.string(), False, "Class of the fleet version."),
        ("branch_id", pa.string(), False, "Branch of the fleet version."),
        ("day_hours", pa.float64(), False, "Length of the local day: 23, 24 or 25 (DST)."),
        ("fleet_hours", pa.float64(), False, "Hours of the day in the fleet under this version."),
        ("maintenance_hours", pa.float64(), False, "Of those, hours in maintenance."),
        ("in_service", pa.bool_(), False, "fleet_hours > maintenance_hours."),
        ("available_days", pa.float64(), False, "(fleet - maintenance hours) / day_hours."),
        ("rented_hours", pa.float64(), False, "Hours occupied by completed rentals."),
        ("rented_days", pa.float64(), False, "rented_hours / day_hours."),
        ("pickups", pa.int32(), False, "Completed rentals starting on this vehicle-day."),
        ("prorated_revenue", MONEY, False, "Revenue of completed rentals falling on this day."),
    ],
    ("vehicle_id", "date", "fleet_version"),
)

# --- gold ---------------------------------------------------------------------------------

DIM_DATE = make_spec(
    "dim_date",
    "gold",
    "one local calendar day",
    [
        ("date", DATE, False, "Local calendar day (Europe/Kyiv)."),
        ("period", DATE, False, "First day of the month."),
        ("year", pa.int32(), False, "Calendar year."),
        ("quarter", pa.int32(), False, "Quarter 1-4."),
        ("month", pa.int32(), False, "Month 1-12."),
        ("iso_year", pa.int32(), False, "ISO-8601 week-numbering year."),
        ("iso_week", pa.int32(), False, "ISO-8601 week 1-53."),
        ("day_of_week", pa.int32(), False, "ISO day of week, 1 = Monday."),
        ("is_weekend", pa.bool_(), False, "Saturday or Sunday."),
        ("day_start_utc", TS, False, "Local midnight in UTC (inclusive)."),
        ("day_end_utc", TS, False, "Next local midnight in UTC (exclusive)."),
        ("day_hours", pa.float64(), False, "23, 24 or 25."),
    ],
    ("date",),
)
GOLD_DIM_CLASS = _renamed(s.DIM_CLASS, "dim_class", "gold", "one vehicle class")
GOLD_DIM_BRANCH = _renamed(s.DIM_BRANCH, "dim_branch", "gold", "one branch")

FACT_BOOKINGS = make_spec(
    "fact_bookings",
    "gold",
    "one accepted booking with its point-in-time tariff",
    [
        *fields_of(SILVER_BOOKINGS),
        ("tariff_version", pa.int32(), False, "dim_tariffs version valid on booking_date (PIT)."),
        ("tariff_price_per_day", MONEY, False, "Price per day of that version."),
    ],
    ("booking_id",),
)

_KPI_MEASURES: Final[list[Field]] = [
    ("fleet_count", pa.float64(), False, "Vehicles in the fleet (mean over the days)."),
    ("available_days", pa.float64(), False, "In-service vehicle-days (A)."),
    ("rented_days", pa.float64(), False, "Rented vehicle-days, prorated by day."),
    ("bookings_count", pa.int64(), False, "Completed bookings with pickup in the period."),
    ("cancelled_count", pa.int64(), False, "Cancelled and no-show bookings, pickup in period."),
    ("revenue", MONEY, False, "Recognized revenue, prorated by day."),
    ("variable_costs", MONEY, False, "Per-rental cost on pickup day + maintenance % x revenue."),
    ("fixed_costs", MONEY, False, "(dpu + overhead) x available vehicle-days."),
    ("profit", MONEY, False, "revenue - variable_costs - fixed_costs (may be negative)."),
]

GOLD_KPI_DAILY = make_spec(
    "gold_kpi_daily",
    "gold",
    "one (local day, class, branch) with fleet or bookings",
    [
        ("date", DATE, False, "Local calendar day."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        *_KPI_MEASURES,
    ],
    ("date", "class_id", "branch_id"),
)
GOLD_KPI_AGG = make_spec(
    "gold_kpi_agg",
    "gold",
    "one (month, class, branch); complete months up to the data as-of date only",
    [
        ("period", DATE, False, "First day of the month (Europe/Kyiv)."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        *_KPI_MEASURES,
    ],
    ("period", "class_id", "branch_id"),
)

# --- data quality -------------------------------------------------------------------------

QUARANTINE_RECORDS = make_spec(
    "quarantine_records",
    "dq",
    "one rejected source row",
    [
        ("batch_id", pa.string(), False, "Bronze batch of the rejected row."),
        ("detected_batch_id", pa.string(), False, "Batch whose DQ run rejected it first."),
        ("source_table", pa.string(), False, "Raw table of the row."),
        ("extract_seq", pa.int64(), False, "Watermark of the row."),
        ("booking_id", pa.int64(), False, "booking_id of the row."),
        ("rule_code", pa.string(), False, "First error rule the row failed."),
        ("rule_name", pa.string(), False, "Machine name of the rule."),
        ("severity", pa.string(), False, "Always error."),
        ("reason", pa.string(), False, "Human-readable reason with the offending values."),
        ("raw_payload", pa.string(), False, "The source row as JSON (UTC timestamps)."),
        ("detected_at", TS, False, "Wall-clock time of the DQ run (not hashed)."),
    ],
    ("source_table", "extract_seq"),
    volatile=("detected_at",),
)
DQ_WARNINGS = make_spec(
    "dq_warnings",
    "dq",
    "one accepted row flagged by a warning rule",
    [
        ("batch_id", pa.string(), False, "Bronze batch of the row."),
        ("source_table", pa.string(), False, "Raw table of the row."),
        ("extract_seq", pa.int64(), False, "Watermark of the row."),
        ("booking_id", pa.int64(), False, "booking_id of the row."),
        ("rule_code", pa.string(), False, "Warning rule (R08)."),
        ("severity", pa.string(), False, "Always warning."),
        ("reason", pa.string(), False, "Human-readable reason."),
        ("expected_amount", MONEY, False, "tariff_price_per_day x billing_days."),
        ("actual_amount", MONEY, False, "price_total."),
        ("deviation", pa.float64(), False, "actual / expected - 1."),
    ],
    ("source_table", "extract_seq"),
)
DQ_ALERTS = make_spec(
    "dq_alerts",
    "dq",
    "one segment-month with negative profit (business fact, not a data error)",
    [
        ("period", DATE, False, "Month."),
        ("class_id", pa.string(), False, "Vehicle class."),
        ("branch_id", pa.string(), False, "Branch."),
        ("rule_code", pa.string(), False, "Alert rule (R09)."),
        ("severity", pa.string(), False, "Always alert."),
        ("revenue", MONEY, False, "Revenue of the segment-month."),
        ("profit", MONEY, False, "Profit of the segment-month (< 0)."),
        ("margin", pa.float64(), True, "profit / revenue; null if revenue is 0."),
    ],
    ("period", "class_id", "branch_id"),
)
DQ_BATCH_SUMMARY = make_spec(
    "dq_batch_summary",
    "dq",
    "one bronze batch of bookings, as judged by the latest DQ run",
    [
        ("batch_id", pa.string(), False, "Batch."),
        ("rows_in", pa.int64(), False, "Booking rows the batch appended to bronze."),
        ("rows_ok", pa.int64(), False, "Of those, accepted into silver."),
        ("rows_warned", pa.int64(), False, "Of the accepted, flagged by a warning rule."),
        ("rows_quarantined", pa.int64(), False, "Of those, quarantined."),
        ("health_score", pa.float64(), True, "1 - quarantined / rows_in; null if rows_in = 0."),
    ],
    ("batch_id",),
)

ETL_META = make_spec(
    "etl_meta",
    "gold",
    "one fact about the published data (run id, as-of date, content hashes)",
    [
        ("key", pa.string(), False, "Name of the fact."),
        ("value", pa.string(), False, "Value (JSON for structured values)."),
    ],
    ("key",),
)

SILVER_TABLES: Final[tuple[TableSpec, ...]] = (
    SILVER_BOOKINGS,
    DIM_TARIFFS,
    DIM_COST_RULES,
    DIM_FLEET,
    SILVER_MAINTENANCE,
    VEHICLE_DAYS,
)
GOLD_TABLES: Final[tuple[TableSpec, ...]] = (
    DIM_DATE,
    GOLD_DIM_CLASS,
    GOLD_DIM_BRANCH,
    FACT_BOOKINGS,
    GOLD_KPI_DAILY,
    GOLD_KPI_AGG,
    ETL_META,
)
DQ_TABLES: Final[tuple[TableSpec, ...]] = (
    QUARANTINE_RECORDS,
    DQ_WARNINGS,
    DQ_ALERTS,
    DQ_BATCH_SUMMARY,
)
PIPELINE_TABLES: Final[tuple[TableSpec, ...]] = (
    BRONZE_TABLES + SILVER_TABLES + GOLD_TABLES + DQ_TABLES
)


def pipeline_schema_hash() -> str:
    """Stable SHA-256 over the pipeline tables and the DQ rule catalog."""
    digest = hashlib.sha256(PIPELINE_SCHEMA_VERSION.encode())
    for table in PIPELINE_TABLES:
        digest.update(f"{table.layer}.{table.name}".encode())
        for field in table.schema:
            digest.update(f"{field.name}:{field.type}:{field.nullable}".encode())
    for rule in DQ_RULES:
        digest.update(f"{rule.code}:{rule.name}:{rule.severity}".encode())
    return digest.hexdigest()
