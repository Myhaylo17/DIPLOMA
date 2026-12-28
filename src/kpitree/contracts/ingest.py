"""Declarative description of a flat booking file, its data-quality rules and its tables.

A profile with an ``ingest`` section is loaded by :mod:`kpitree.etl.flat`: one CSV with one row
per booking (start date, number of units, price per unit, cancellation flag). No domain name is
known here; columns, segments and rules all come from the profile YAML (ADR-0019).

The profile refers to a source column by its normalized header (:mod:`kpitree.etl.headers`) or by
a name of its own from ``column_mapping``. A name of :data:`INTERNAL_NAMES` always means the
loader's own column: a source column with such a header is called ``<name>_src``.

Like the other contracts this module only declares types and never touches storage (ADR-0010).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Final, Literal

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from kpitree.common.values import DateFormat, Decimal
from kpitree.contracts.pipeline import (
    DQ_BATCH_SUMMARY,
    ETL_META,
    LINEAGE_FIELDS,
    QUARANTINE_RECORDS,
    DqRule,
)
from kpitree.contracts.schemas import DATE, MONEY, TableSpec, make_spec
from kpitree.contracts.schemas import Field as TableField

Column = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)]
# Fields the adapter derives from the source columns; rules may test them by these names.
# `stated_value` is the amount or the unit price as the file gives it, `price_total` the value of
# the row; it is empty when the row is worth more than the money type can hold.
DERIVED_FIELDS: Final[tuple[str, ...]] = (
    "event_date",
    "units",
    "unit_price",
    "cancelled",
    "stated_value",
    "price_total",
)
# A header as the file has it; spaces around it do not matter.
Header = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# Ending of a source column whose own name is an internal one.
SOURCE_SUFFIX: Final = "_src"
Operator = Literal["is_null", "lt", "le", "eq", "ge", "gt", "outside"]
SYMBOLS: Final[dict[str, str]] = {"lt": "<", "le": "<=", "eq": "=", "ge": ">=", "gt": ">"}


# Columns the loader adds to the source columns and segments of its tables.
_SEQ: Final[TableField] = (
    "extract_seq",
    pa.int64(),
    False,
    "Position of the row in the source file (from 1).",
)
_BOOKING: Final[list[TableField]] = [
    ("start_date", DATE, False, "First day of the booking."),
    ("booked_date", DATE, True, "Start date minus the lead time, if the file has it."),
    ("units", pa.int64(), False, "Number of units (sum of the unit columns)."),
    ("unit_price", MONEY, False, "Price of one unit."),
    ("price_total", MONEY, False, "units x unit_price."),
    ("cancelled", pa.bool_(), False, "Cancelled bookings earn nothing."),
]
_DAY: Final[TableField] = ("date", DATE, False, "Calendar day.")
_MONTH: Final[TableField] = ("period", DATE, False, "First day of the month.")
_MEASURES: Final[list[TableField]] = [
    ("units_sold", pa.int64(), False, "Units of kept bookings on the day."),
    ("bookings_count", pa.int64(), False, "Kept bookings starting on the day."),
    ("cancelled_count", pa.int64(), False, "Cancelled bookings starting on the day."),
    ("revenue", MONEY, False, "units x unit price of kept bookings, spread by day."),
]
_ALERT: Final[TableField] = ("rule_code", pa.string(), False, "Alert rule.")
# Every name the loader uses itself next to source columns or segments. The working names of
# etl/sql/flat.sql and the lineage columns start with an underscore, which no `Column` can.
INTERNAL_NAMES: Final[frozenset[str]] = frozenset(DERIVED_FIELDS) | {
    f[0] for f in [_SEQ, *_BOOKING, _DAY, _MONTH, *_MEASURES, _ALERT]
}


_OTHER: Final = re.compile(r"[^a-z0-9]+")


def source_name(name: str) -> str:
    """Name of the source column ``name``: ``units`` of the file is ``units_src`` here."""
    return f"{name}{SOURCE_SUFFIX}" if name in INTERNAL_NAMES else name


def normalize(header: str) -> str:
    """The name of a header the profile does not map; empty if it has no Latin letter or digit.

    Lower case; every run of other characters than ``a-z0-9`` becomes one ``_``, none at the ends
    (this drops a BOM and spaces); ``col_`` before a leading digit; ``_src`` after an internal name.
    """
    name = _OTHER.sub("_", header.lower()).strip("_")
    return source_name(f"col_{name}" if name[:1].isdigit() else name)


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

    def as_rule(self, rows: str = "bookings") -> DqRule:
        """Catalog entry shown in the UI; ``rows`` is what the text calls the records."""
        what = "every column equals an earlier row" if self.when is None else self.when.text()
        if not self.include_cancelled:
            what += f" (kept {rows} only)"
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


class EventDate(_Strict):
    """One column that holds the date, in a stated format; a time of day after it is ignored."""

    column: Column
    format: DateFormat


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
    """``ingest`` section of a profile: how to read one flat file with one row per event.

    Value of a kept row = ``amount``, or ``units x unit_price``. With ``spread: daily`` it is
    spread evenly over the units (one unit per day from the start date, a stay), so the daily
    values add up to the row exactly. With ``spread: none`` everything is booked on the row's date
    (a sale).

    ``column_mapping`` gives a header a name of the profile's choice (``{name: header}``). Every
    other header is normalized (:func:`normalize`).

    ``lenient`` reads values as people write them (:mod:`kpitree.common.values`): blanks around a
    value do not count, numbers may group thousands and use the separator ``decimal``, the words of
    ``cancelled`` are compared in lower case, and a number of units with a fraction is unreadable
    instead of rounded. Without it a number has to be a plain SQL literal.
    """

    kind: Literal["flat_bookings"]
    source_table: Column
    delimiter: Literal[",", ";", "\t", "|"] = ","
    lenient: bool = False
    decimal: Decimal = "."
    column_mapping: dict[Column, Header] = {}
    arrival: ArrivalDate | EventDate
    units: list[Column] = []  # none: every row is one unit
    unit_price: Column | None = None
    amount: Column | None = None  # value of the whole row, instead of a unit price
    lead_time: Column | None = None  # days between the booking and the start
    cancelled: CancelFlag | None = None  # none: every row counts
    spread: Literal["daily", "none"] = "daily"
    dimensions: dict[Column, Column]  # gold column -> source column
    rules: list[FlatRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _value(self) -> FlatIngest:
        if (self.unit_price is None) == (self.amount is None):
            raise ValueError("give either `unit_price` or `amount`")
        if self.amount is not None and self.spread == "daily":
            raise ValueError("`amount` cannot be spread over days without a rest: use a unit price")
        if self.decimal == "," and not self.lenient:
            raise ValueError("a decimal comma needs `lenient: true`")
        return self

    @model_validator(mode="after")
    def _rules(self) -> FlatIngest:
        codes = [r.code for r in self.rules]
        if len(set(codes)) != len(codes):
            raise ValueError("rule codes must be distinct")
        return self

    @model_validator(mode="after")
    def _no_internal_names(self) -> FlatIngest:
        taken = sorted(INTERNAL_NAMES & {*self.source_columns, *self.column_mapping})
        if taken:
            raise ValueError(
                f"{taken} are names the loader uses itself. A source column with such a header is "
                f"called {[source_name(n) for n in taken]}; or give it a name in `column_mapping`"
            )
        segments = sorted(INTERNAL_NAMES & set(self.dimensions))
        if segments:
            raise ValueError(f"dimensions {segments} are names the loader uses itself; rename them")
        return self

    @model_validator(mode="after")
    def _mapping(self) -> FlatIngest:
        unused = sorted(set(self.column_mapping) - set(self.source_columns))
        if unused:
            raise ValueError(f"column_mapping: nothing in the ingest section uses {unused}")
        headers = list(self.column_mapping.values())
        shared = sorted({h for h in headers if headers.count(h) > 1})
        if shared:
            raise ValueError(f"column_mapping: two names for the same header {shared}")
        return self

    @property
    def source_columns(self) -> tuple[str, ...]:
        """Every source column the pipeline reads, in the order of first use."""
        names = [
            *self.date_columns,
            *self.units,
            self.value_column,
            *([self.lead_time] if self.lead_time else []),
            *([self.cancelled.column] if self.cancelled else []),
            *self.dimensions.values(),
        ]
        for rule in self.rules:
            if rule.when is not None:
                names += [f for f in rule.when.fields if f not in DERIVED_FIELDS]
        return tuple(dict.fromkeys(names))

    @property
    def date_columns(self) -> tuple[str, ...]:
        """The columns the date is made of."""
        a = self.arrival
        return (a.column,) if isinstance(a, EventDate) else (a.year, a.month, a.day)

    @property
    def value_column(self) -> str:
        """The column with the money: the amount or the unit price."""
        column = self.amount or self.unit_price
        assert column is not None  # checked when the section is validated
        return column

    @property
    def dq_rules(self) -> tuple[DqRule, ...]:
        """The rule catalog, in the order error rules are applied in."""
        rows = "bookings" if self.spread == "daily" else "rows"
        return tuple(r.as_rule(rows) for r in self.rules)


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


# What the tables hold when a row is booked on its own date (`spread: none`).
_BOOKED_ON_DATE: Final[dict[str, str]] = {
    "start_date": "Date of the row.",
    "booked_date": "Empty: the file has no lead time.",
    "units": "Number of units; 1 when the file has no quantity.",
    "unit_price": "Price of one unit.",
    "price_total": "Value of the row.",
    "cancelled": "Cancelled rows earn nothing.",
    "units_sold": "Units of kept rows on the day.",
    "bookings_count": "Kept rows on the day.",
    "cancelled_count": "Cancelled rows on the day.",
    "revenue": "Value of kept rows, booked on their date.",
}


def _described(fields: list[TableField], ingest: FlatIngest) -> list[TableField]:
    if ingest.spread == "daily":
        return fields
    return [(n, t, null, _BOOKED_ON_DATE.get(n, text)) for n, t, null, text in fields]


def flat_tables(ingest: FlatIngest) -> FlatTables:
    """Table contracts of one flat source."""
    booking, measures = _described(_BOOKING, ingest), _described(_MEASURES, ingest)
    row = "booking" if ingest.spread == "daily" else "row"
    source = [
        (c, pa.string(), True, "As in the source file (empty, NULL and NA are null).")
        for c in ingest.source_columns
    ]
    dims = [
        (gold, pa.string(), False, f"Segment dimension, source column {column}.")
        for gold, column in ingest.dimensions.items()
    ]
    dim_names = tuple(ingest.dimensions)
    name = ingest.source_table
    return FlatTables(
        raw=make_spec(
            name,
            "raw",
            "one row per booking in the source file (the columns the pipeline reads)"
            if ingest.spread == "daily"
            else "one row of the source file (the columns the pipeline reads)",
            [_SEQ, *source],
            ("extract_seq",),
        ),
        bronze=make_spec(
            f"bronze_{name}",
            "bronze",
            "the columns the pipeline reads plus lineage; _row_hash covers the whole row",
            [_SEQ, *source, *LINEAGE_FIELDS],
            ("extract_seq",),
            volatile=("_ingested_at",),
        ),
        silver=make_spec(
            "silver_bookings",
            "silver",
            f"one accepted {row}",
            [_SEQ, *dims, *booking],
            ("extract_seq",),
        ),
        daily=make_spec(
            "gold_kpi_daily",
            "gold",
            "one (day, segment) with units or starting bookings"
            if ingest.spread == "daily"
            else "one (day, segment) with rows",
            [_DAY, *dims, *measures],
            ("date", *dim_names),
        ),
        monthly=make_spec(
            "gold_kpi_agg",
            "gold",
            "one (month, segment); complete months only",
            [_MONTH, *dims, *measures],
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
                _ALERT,
            ],
            ("period", *dim_names, "rule_code"),
        ),
    )
