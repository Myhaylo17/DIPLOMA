"""Declarative description of a flat booking file, its data-quality rules and its tables.

A profile with an ``ingest`` section is loaded by :mod:`kpitree.etl.flat`: one CSV with one row
per booking (start date, number of units, price per unit, cancellation flag). No domain name is
known here; columns, segments and rules all come from the profile YAML (ADR-0019).

Like the other contracts this module only declares types and never touches storage (ADR-0010).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Final, Literal

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from kpitree.contracts.pipeline import (
    DQ_BATCH_SUMMARY,
    ETL_META,
    LINEAGE_FIELDS,
    QUARANTINE_RECORDS,
    DqRule,
)
from kpitree.contracts.schemas import DATE, MONEY, TableSpec, make_spec

Column = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)]
# Fields the adapter derives from the source columns; rules may test them by these names.
DERIVED_FIELDS: Final[tuple[str, ...]] = ("event_date", "units", "unit_price", "cancelled")
Operator = Literal["is_null", "lt", "le", "eq", "ge", "gt", "outside"]
SYMBOLS: Final[dict[str, str]] = {"lt": "<", "le": "<=", "eq": "=", "ge": ">=", "gt": ">"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Condition(_Strict):
    """A test on one row.

    ``is_null``: any field is empty. ``outside``: ``event_date`` lies before the first or after the
    last day of ``range``. Otherwise the sum of the fields against ``value``.
    """

    fields: list[Column] = Field(min_length=1)
    op: Operator
    value: float | None = None
    range: tuple[date, date] | None = None  # first and last day, both allowed

    @model_validator(mode="after")
    def _operands(self) -> Condition:
        if (self.range is None) == (self.op == "outside"):
            raise ValueError("`outside` needs a range of two dates, other tests take none")
        if (self.value is None) != (self.op in ("is_null", "outside")):
            raise ValueError("a comparison needs a value, is_null and outside take none")
        if self.op == "outside" and self.fields != ["event_date"]:
            raise ValueError("`outside` tests event_date")
        if self.value is not None and {"event_date", "cancelled"} & set(self.fields):
            raise ValueError("event_date and cancelled are not numbers")
        if self.range is not None and self.range[0] > self.range[1]:
            raise ValueError("the range must start before it ends")
        return self

    def text(self) -> str:
        """``a + b = 0`` or ``a or b is empty``."""
        if self.op == "is_null":
            return f"{' or '.join(self.fields)} is empty"
        if self.range is not None:
            return f"{self.fields[0]} outside {self.range[0]}..{self.range[1]}"
        return f"{' + '.join(self.fields)} {SYMBOLS[self.op]} {self.value:g}"


class FlatRule(_Strict):
    """One data-quality rule: a condition on the row, or an exact copy of an earlier row."""

    code: Annotated[str, StringConstraints(pattern=r"^[A-Z]\d{2}$")]
    name: Column
    severity: Literal["error", "warning"]
    when: Condition | None = None
    duplicate: bool = False
    include_cancelled: bool = True
    title: str
    checks: str
    risk: str
    action: str

    @model_validator(mode="after")
    def _one_test(self) -> FlatRule:
        if (self.when is None) != self.duplicate:
            raise ValueError(f"rule {self.code}: give either `when` or `duplicate: true`")
        if self.duplicate and self.severity != "warning":
            raise ValueError(f"rule {self.code}: a copy can only be flagged, not rejected")
        return self

    def as_rule(self) -> DqRule:
        """Catalog entry shown in the UI."""
        what = "every column equals an earlier row" if self.when is None else self.when.text()
        if not self.include_cancelled:
            what += " (kept bookings only)"
        return DqRule(
            self.code,
            self.name,
            self.severity,
            what,
            self.title,
            self.checks,
            self.risk,
            self.action,
        )


class ArrivalDate(_Strict):
    """Columns that hold the start date; the month is a name or a number."""

    year: Column
    month: Column
    day: Column


class CancelFlag(_Strict):
    """Which texts of ``column`` mean cancelled and which mean kept (spaces around are ignored).

    Any other text is unknown: the derived field ``cancelled`` is then empty, and a rule has to
    reject the row. Guessing would count a cancelled booking as sold.
    """

    column: Column
    cancelled: list[str] = Field(min_length=1)
    kept: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _distinct(self) -> CancelFlag:
        if set(self.cancelled) & set(self.kept):
            raise ValueError("a flag value cannot mean both cancelled and kept")
        return self


class FlatIngest(_Strict):
    """``ingest`` section of a profile: how to read one flat booking file.

    Value of a kept booking = ``units x unit_price``, spread evenly over its units (one unit per
    day from the start date), so the daily values add up to the booking exactly.
    """

    kind: Literal["flat_bookings"]
    source_table: Column
    delimiter: Literal[",", ";", "\t", "|"] = ","
    arrival: ArrivalDate
    units: list[Column] = Field(min_length=1)
    unit_price: Column
    lead_time: Column | None = None  # days between the booking and the start
    cancelled: CancelFlag
    dimensions: dict[Column, Column]  # gold column -> source column
    rules: list[FlatRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _rules(self) -> FlatIngest:
        codes = [r.code for r in self.rules]
        if len(set(codes)) != len(codes):
            raise ValueError("rule codes must be distinct")
        return self

    @property
    def source_columns(self) -> tuple[str, ...]:
        """Every source column the pipeline reads, in the order of first use."""
        names = [
            self.arrival.year,
            self.arrival.month,
            self.arrival.day,
            *self.units,
            self.unit_price,
            *([self.lead_time] if self.lead_time else []),
            self.cancelled.column,
            *self.dimensions.values(),
        ]
        for rule in self.rules:
            if rule.when is not None:
                names += [f for f in rule.when.fields if f not in DERIVED_FIELDS]
        return tuple(dict.fromkeys(names))

    @property
    def dq_rules(self) -> tuple[DqRule, ...]:
        """The rule catalog, in the order error rules are applied in."""
        return tuple(r.as_rule() for r in self.rules)


@dataclass(frozen=True)
class FlatTables:
    """Tables the flat pipeline writes, derived from the ``ingest`` section."""

    raw: TableSpec
    bronze: TableSpec
    silver: TableSpec
    daily: TableSpec
    monthly: TableSpec
    warnings: TableSpec
    alerts: TableSpec

    @property
    def served(self) -> tuple[TableSpec, ...]:
        """Tables of the published database."""
        return (
            self.daily,
            self.monthly,
            QUARANTINE_RECORDS,
            self.warnings,
            self.alerts,
            DQ_BATCH_SUMMARY,
            ETL_META,
        )


_WARNINGS = make_spec(
    "dq_warnings",
    "dq",
    "one accepted row flagged by one warning rule",
    [
        ("batch_id", pa.string(), False, "Bronze batch of the row."),
        ("source_table", pa.string(), False, "Source file of the row."),
        ("extract_seq", pa.int64(), False, "Position of the row in the source file."),
        ("booking_id", pa.int64(), False, "Same as extract_seq: the source has no booking id."),
        ("rule_code", pa.string(), False, "Warning rule."),
        ("severity", pa.string(), False, "Always warning."),
        ("reason", pa.string(), False, "Human-readable reason."),
    ],
    ("source_table", "extract_seq", "rule_code"),
)


def flat_tables(ingest: FlatIngest) -> FlatTables:
    """Table contracts of one flat source."""
    source = [
        (c, pa.string(), True, "As in the source file (empty, NULL and NA are null).")
        for c in ingest.source_columns
    ]
    seq = ("extract_seq", pa.int64(), False, "Position of the row in the source file (from 1).")
    dims = [
        (gold, pa.string(), False, f"Segment dimension, source column {column}.")
        for gold, column in ingest.dimensions.items()
    ]
    dim_names = tuple(ingest.dimensions)
    measures = [
        ("units_sold", pa.int64(), False, "Units of kept bookings on the day."),
        ("bookings_count", pa.int64(), False, "Kept bookings starting on the day."),
        ("cancelled_count", pa.int64(), False, "Cancelled bookings starting on the day."),
        ("revenue", MONEY, False, "units x unit price of kept bookings, spread by day."),
    ]
    name = ingest.source_table
    return FlatTables(
        raw=make_spec(
            name,
            "raw",
            "one row per booking in the source file (the columns the pipeline reads)",
            [seq, *source],
            ("extract_seq",),
        ),
        bronze=make_spec(
            f"bronze_{name}",
            "bronze",
            "the columns the pipeline reads plus lineage; _row_hash covers the whole row",
            [seq, *source, *LINEAGE_FIELDS],
            ("extract_seq",),
            volatile=("_ingested_at",),
        ),
        silver=make_spec(
            "silver_bookings",
            "silver",
            "one accepted booking",
            [
                seq,
                *dims,
                ("start_date", DATE, False, "First day of the booking."),
                ("booked_date", DATE, True, "Start date minus the lead time, if the file has it."),
                ("units", pa.int64(), False, "Number of units (sum of the unit columns)."),
                ("unit_price", MONEY, False, "Price of one unit."),
                ("price_total", MONEY, False, "units x unit_price."),
                ("cancelled", pa.bool_(), False, "Cancelled bookings earn nothing."),
            ],
            ("extract_seq",),
        ),
        daily=make_spec(
            "gold_kpi_daily",
            "gold",
            "one (day, segment) with units or starting bookings",
            [("date", DATE, False, "Calendar day."), *dims, *measures],
            ("date", *dim_names),
        ),
        monthly=make_spec(
            "gold_kpi_agg",
            "gold",
            "one (month, segment); complete months only",
            [("period", DATE, False, "First day of the month."), *dims, *measures],
            ("period", *dim_names),
        ),
        warnings=_WARNINGS,
        alerts=make_spec(
            "dq_alerts",
            "dq",
            "business alerts on gold (none for a source without costs)",
            [
                ("period", DATE, False, "Month."),
                *dims,
                ("rule_code", pa.string(), False, "Alert rule."),
            ],
            ("period", *dim_names, "rule_code"),
        ),
    )
