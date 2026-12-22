"""SQL generated from a profile (ADR-0007): identifiers from the allow-list, values bound.

Every query is a :class:`Query` whose text never contains a request value; ``render()`` prints
the text with the parameters listed separately for the Explain drawer.

Period routing: a period is half-open ``[start, end)`` in business dates. When both periods
start and end on the 1st of a month they are read from the profile's monthly table (complete
months only); any other range is read from the daily table. The monthly table is the sum of the
daily one (gold), so a whole-month range gives the same sums from either.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from kpitree.common.errors import ConfigError, RequestError
from kpitree.common.sql import ident
from kpitree.metrics.models import Catalog, TableSource, VersionedRate, VersionedRateAudit

Grain = Literal["monthly", "daily"]
# Sums are exact and independent of row order: doubles are summed as decimals (ADR-0013).
_SUM = "sum(CAST({col} AS DECIMAL(38, 12)))"


@dataclass(frozen=True)
class Period:
    """Half-open range of business dates ``[start, end)``."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise RequestError("a period must end after it starts", start=self.start, end=self.end)

    @property
    def days(self) -> int:
        """Number of calendar days."""
        return (self.end - self.start).days

    @property
    def whole_months(self) -> bool:
        """Starts and ends on the 1st of a month."""
        return self.start.day == 1 and self.end.day == 1

    @classmethod
    def month(cls, first: date) -> Period:
        """The calendar month starting at ``first``."""
        if first.day != 1:
            raise RequestError("a month starts on the 1st", start=first)
        nxt = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        return cls(first, nxt)


@dataclass(frozen=True)
class Query:
    """SQL text and its bound parameters."""

    sql: str
    params: Mapping[str, object] = field(default_factory=dict)

    def render(self) -> str:
        """Text for the Explain drawer: the SQL, then the parameters as JSON."""
        shown = {k: v.isoformat() if isinstance(v, date) else v for k, v in self.params.items()}
        return f"{self.sql}\n-- parameters: {json.dumps(shown, sort_keys=True, default=str)}"


def grain_for(catalog: Catalog, periods: Sequence[Period]) -> tuple[Grain, TableSource]:
    """Monthly table when every period is whole months, else the daily table.

    Raises:
        RequestError: if a daily range is asked for and the profile has no daily table.
    """
    source = catalog.profile.source
    if all(p.whole_months for p in periods):
        return "monthly", source.monthly
    if source.daily is None:
        raise RequestError("this profile has whole-month data only", profile=catalog.profile.id)
    return "daily", source.daily


def coverage_query(table: TableSource) -> Query:
    """First and last time value of a table."""
    t = ident(table.time_column)
    return Query(f"SELECT min({t}) AS first, max({t}) AS last FROM {ident(table.table)}")


def check_coverage(
    grain: Grain, first: date | None, last: date | None, periods: Sequence[Period]
) -> None:
    """Every period lies inside the table's data.

    For the monthly table ``last`` is the first day of the last complete month.

    Raises:
        RequestError: if a period starts before the data or ends after it.
    """
    if first is None or last is None:
        raise RequestError("the source table is empty", grain=grain)
    end = Period.month(last).end if grain == "monthly" else last + timedelta(days=1)
    for p in periods:
        if p.start < first or p.end > end:
            raise RequestError(
                "period is outside the data",
                grain=grain,
                start=p.start,
                end=p.end,
                data_from=first,
                data_to_exclusive=end,
            )


def _filters(
    catalog: Catalog, filters: Mapping[str, Sequence[str]], prefix: str = ""
) -> tuple[list[str], dict[str, object]]:
    """``list_contains($f_dim, column)`` per filtered dimension.

    Raises:
        RequestError: for an unknown dimension or an empty value list.
    """
    clauses: list[str] = []
    params: dict[str, object] = {}
    for dim in sorted(filters):
        if dim not in catalog.profile.dimensions:
            raise RequestError("unknown filter dimension", dimension=dim)
        values = list(filters[dim])
        if not values or not all(isinstance(v, str) for v in values):
            raise RequestError("a filter needs one or more string values", dimension=dim)
        name = f"f_{dim}"
        clauses.append(
            f"list_contains(${name}, {prefix}{ident(catalog.profile.dimensions[dim].column)})"
        )
        params[name] = sorted(set(values))
    return clauses, params


def segment_measures_query(
    catalog: Catalog,
    measures: Sequence[str],
    periods: Sequence[Period],
    filters: Mapping[str, Sequence[str]],
    table: TableSource,
) -> Query:
    """Measures per segment for each period: ``period_index, <segment dims>, <measures>``.

    One ``SELECT`` per period joined by ``UNION ALL`` (periods may overlap).
    """
    p = catalog.profile
    unknown = [m for m in measures if m not in p.source.measures]
    if unknown:
        raise ConfigError("measures without a column", measures=unknown)
    dims = [f"{ident(p.dimensions[d].column)} AS {ident(d)}" for d in p.segment_by]
    sums = [f"{_SUM.format(col=ident(p.source.measures[m]))} AS {ident(m)}" for m in measures]
    where, params = _filters(catalog, filters)
    t = ident(table.time_column)
    parts = []
    for i, _ in enumerate(periods):
        conds = [f"{t} >= $start_{i}", f"{t} < $end_{i}", *where]
        parts.append(
            f"SELECT {i} AS period_index, {', '.join(dims)}, {', '.join(sums)}\n"
            f"FROM {ident(table.table)}\nWHERE {' AND '.join(conds)}\nGROUP BY ALL"
        )
    for i, period in enumerate(periods):
        params[f"start_{i}"] = period.start
        params[f"end_{i}"] = period.end
    keys = ", ".join(["period_index", *(ident(d) for d in p.segment_by)])
    return Query("\nUNION ALL\n".join(parts) + f"\nORDER BY {keys}", params)


def audit_query(
    catalog: Catalog, audit_id: str, period: Period, filters: Mapping[str, Sequence[str]]
) -> Query:
    """PIT and naive valuation per month and key.

    Columns: ``month, <keys>, quantity, pit, naive, unmatched_quantity``; a key without a
    current version has no naive value (``naive`` NULL) and its quantity is reported.

    ``pit = sum(quantity x rate of the version valid on the business date)`` (stored on the
    fact) and ``naive = sum(quantity x rate of the current version)``.

    Raises:
        RequestError: if the profile has no such audit.
    """
    p = catalog.profile
    if audit_id not in p.audit:
        raise RequestError("unknown audit", profile=p.id, audit=audit_id)
    a: VersionedRateAudit = p.audit[audit_id]
    cols = {k: ident(p.dimensions[k].column) for k in a.keys}
    keys = ", ".join(f"f.{c} AS {ident(k)}" for k, c in cols.items())
    on = " AND ".join(f"v.{c} = f.{c}" for c in cols.values())
    qty = f"CAST(f.{ident(a.quantity_column)} AS DECIMAL(38, 12))"
    d = f"f.{ident(a.date_column)}"
    where, params = _filters(catalog, filters, prefix="f.")
    conds = [f"{d} >= $start", f"{d} < $end", *where]
    if a.row_filter is not None:
        conds.append(f"f.{ident(a.row_filter.column)} = $row_value")
        params["row_value"] = a.row_filter.equals
    params |= {"start": period.start, "end": period.end}
    sql = (
        f"SELECT CAST(date_trunc('month', {d}) AS DATE) AS month, {keys},\n"
        f"       sum({qty}) AS quantity,\n"
        f"       sum({qty} * f.{ident(a.pit_rate_column)}) AS pit,\n"
        f"       sum({qty} * v.{ident(a.rate_column)}) AS naive,\n"
        f"       sum(CASE WHEN v.{ident(a.rate_column)} IS NULL THEN {qty} ELSE 0 END)"
        " AS unmatched_quantity\n"
        f"FROM {ident(a.fact_table)} f\n"
        f"LEFT JOIN {ident(a.versions_table)} v ON {on} AND v.{ident(a.current_column)}\n"
        f"WHERE {' AND '.join(conds)}\n"
        f"GROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)


def segment_series_query(
    catalog: Catalog,
    measures: Sequence[str],
    period: Period,
    filters: Mapping[str, Sequence[str]],
) -> Query:
    """Measures per month and segment from the monthly table: ``month, <segment dims>, ...``.

    Raises:
        ConfigError: for a measure without a column.
        RequestError: if the period is not whole months, or for a bad filter.
    """
    if not period.whole_months:
        raise RequestError("a monthly series needs whole months", start=period.start)
    p = catalog.profile
    unknown = [m for m in measures if m not in p.source.measures]
    if unknown:
        raise ConfigError("measures without a column", measures=unknown)
    table = p.source.monthly
    t = ident(table.time_column)
    dims = [f"{ident(p.dimensions[d].column)} AS {ident(d)}" for d in p.segment_by]
    sums = [f"{_SUM.format(col=ident(p.source.measures[m]))} AS {ident(m)}" for m in measures]
    where, params = _filters(catalog, filters)
    conds = [f"{t} >= $start", f"{t} < $end", *where]
    params |= {"start": period.start, "end": period.end}
    sql = (
        f"SELECT {t} AS month, {', '.join(dims)}, {', '.join(sums)}\n"
        f"FROM {ident(table.table)}\nWHERE {' AND '.join(conds)}\nGROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)


def monthly_rate_query(catalog: Catalog, rate: VersionedRate, period: Period) -> Query:
    """Daily point-in-time rate of a versioned table, averaged per month and key.

    Every day ``d`` of the period takes the version with ``valid_from <= d < valid_to``; the
    month value is the mean over its days that have a version. Columns: ``month, <keys>, rate``.
    """
    p = catalog.profile
    cols = {k: ident(p.dimensions[k].column) for k in rate.keys}
    keys = ", ".join(f"v.{c} AS {ident(k)}" for k, c in cols.items())
    r = f"CAST(v.{ident(rate.rate_column)} AS DECIMAL(38, 12))"
    vf, vt = ident(rate.valid_from_column), ident(rate.valid_to_column)
    sql = (
        "WITH days AS (\n"
        "  SELECT CAST(range AS DATE) AS day\n"
        "  FROM range(CAST($start AS TIMESTAMP), CAST($end AS TIMESTAMP), INTERVAL 1 DAY))\n"
        f"SELECT CAST(date_trunc('month', d.day) AS DATE) AS month, {keys},\n"
        f"       CAST(sum({r}) / count(*) AS DOUBLE) AS rate\n"
        f"FROM days d JOIN {ident(rate.table)} v\n"
        f"  ON d.day >= v.{vf} AND d.day < v.{vt}\n"
        "GROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, {"start": period.start, "end": period.end})


def audit_timeline_query(
    catalog: Catalog, audit_id: str, period: Period, filters: Mapping[str, Sequence[str]]
) -> Query:
    """Versions of the audited table with the bookings each one priced in ``period``.

    Columns: ``<keys>, version, rate, valid_from, valid_to, is_current, bookings, quantity``. A
    version without bookings in the period is kept (zeros). The join is point-in-time:
    ``date >= valid_from AND date < valid_to``.

    Raises:
        RequestError: if the profile has no such audit, or for a bad filter.
    """
    p = catalog.profile
    if audit_id not in p.audit:
        raise RequestError("unknown audit", profile=p.id, audit=audit_id)
    a: VersionedRateAudit = p.audit[audit_id]
    cols = {k: ident(p.dimensions[k].column) for k in a.keys}
    keys = ", ".join(f"v.{c} AS {ident(k)}" for k, c in cols.items())
    on = " AND ".join(f"f.{c} = v.{c}" for c in cols.values())
    d = f"f.{ident(a.date_column)}"
    qty = f"CAST(f.{ident(a.quantity_column)} AS DECIMAL(38, 12))"
    joins = [on, f"{d} >= v.{ident(a.valid_from_column)}", f"{d} < v.{ident(a.valid_to_column)}"]
    joins += [f"{d} >= $start", f"{d} < $end"]
    params: dict[str, object] = {"start": period.start, "end": period.end}
    if a.row_filter is not None:
        joins.append(f"f.{ident(a.row_filter.column)} = $row_value")
        params["row_value"] = a.row_filter.equals
    where, fparams = _filters(catalog, filters, prefix="v.")
    params |= fparams
    sql = (
        f"SELECT {keys}, v.{ident(a.version_column)} AS version,\n"
        f"       v.{ident(a.rate_column)} AS rate, v.{ident(a.valid_from_column)} AS valid_from,\n"
        f"       v.{ident(a.valid_to_column)} AS valid_to,\n"
        f"       v.{ident(a.current_column)} AS is_current,\n"
        f"       count({d}) AS bookings, coalesce(sum({qty}), 0) AS quantity\n"
        f"FROM {ident(a.versions_table)} v\n"
        f"LEFT JOIN {ident(a.fact_table)} f ON {' AND '.join(joins)}\n"
        + (f"WHERE {' AND '.join(where)}\n" if where else "")
        + "GROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)


Bucket = Literal["day", "week", "month"]


def series_query(
    catalog: Catalog,
    measures: Sequence[str],
    period: Period,
    filters: Mapping[str, Sequence[str]],
    bucket: Bucket,
) -> Query:
    """Measures summed per time bucket over all segments: ``bucket, <measures>``.

    ``day`` and ``week`` read the daily table (a week is 7 days counted from ``period.start``;
    ``bucket`` is its 0-based index); ``month`` reads the monthly table (``bucket`` is the
    month). Sums are exact (decimal).

    Raises:
        ConfigError: for a measure without a column.
        RequestError: for a bad filter, or ``day``/``week`` on a profile without a daily table.
    """
    p = catalog.profile
    unknown = [m for m in measures if m not in p.source.measures]
    if unknown:
        raise ConfigError("measures without a column", measures=unknown)
    if bucket == "month":
        table = p.source.monthly
    elif p.source.daily is None:
        raise RequestError("this profile has whole-month data only", profile=p.id)
    else:
        table = p.source.daily
    t = ident(table.time_column)
    key = t
    if bucket == "week":
        key = f"CAST(floor(date_diff('day', CAST($start AS DATE), {t}) / 7) AS INTEGER)"
    sums = [f"{_SUM.format(col=ident(p.source.measures[m]))} AS {ident(m)}" for m in measures]
    where, params = _filters(catalog, filters)
    conds = [f"{t} >= $start", f"{t} < $end", *where]
    params |= {"start": period.start, "end": period.end}
    sql = (
        f"SELECT {key} AS bucket, {', '.join(sums)}\n"
        f"FROM {ident(table.table)}\nWHERE {' AND '.join(conds)}\nGROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)
