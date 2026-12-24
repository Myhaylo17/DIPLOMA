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
from kpitree.metrics.models import (
    AuditDef,
    Catalog,
    TableSource,
    VersionedAttributionAudit,
    VersionedCostAudit,
    VersionedRate,
    VersionedRateAudit,
)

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
        if (first.year, first.month) == (date.max.year, 12):
            raise RequestError("the month is outside the calendar", start=first)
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
    catalog: Catalog, filters: Mapping[str, Sequence[str]], prefix: str = "", side: str = ""
) -> tuple[list[str], dict[str, object]]:
    """``list_contains($f_dim, column)`` per filtered dimension.

    ``prefix`` qualifies the column with a table alias; ``side`` names a copy of the column
    (``pit_`` or ``now_``).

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
        column = ident(side + catalog.profile.dimensions[dim].column)
        clauses.append(f"list_contains(${name}, {prefix}{column})")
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


def _audit(catalog: Catalog, audit_id: str) -> AuditDef:
    p = catalog.profile
    if audit_id not in p.audit:
        raise RequestError("unknown audit", profile=p.id, audit=audit_id)
    return p.audit[audit_id]


def audit_query(
    catalog: Catalog,
    audit_id: str,
    period: Period,
    filters: Mapping[str, Sequence[str]],
    *,
    at_record_date: bool = False,
) -> Query:
    """PIT and naive valuation per month and key.

    Columns of every kind: ``month, <keys>, quantity, pit, naive, unmatched_quantity``. A key
    without a naive value has ``naive`` NULL and its quantity is reported.

    * ``versioned_rate``: ``pit = sum(quantity x rate of the version valid on the business
      date)`` (stored on the fact), ``naive = sum(quantity x rate of the current version)``.
    * ``versioned_cost``: ``pit = revenue - stored costs``, ``naive = revenue - costs of the
      current rule``; then ``pit_<component>, naive_<component>`` for every component.
    * ``versioned_attribution``: the same facts, ``pit`` by the keys they carry and ``naive``
      by the keys of the entity's last version; filters apply to the key of each side, and
      ``quantity`` is that of the PIT side.

    ``at_record_date`` (cost audits only) rebuilds ``naive`` with the version valid on each
    day instead of the current one. It must then equal ``pit``: this is how the rebuilt
    formula is checked against the ETL.

    Raises:
        RequestError: if the profile has no such audit, or for a bad filter.
    """
    a = _audit(catalog, audit_id)
    if isinstance(a, VersionedCostAudit):
        return _cost_audit_query(catalog, a, period, filters, at_record_date=at_record_date)
    if isinstance(a, VersionedAttributionAudit):
        return _attribution_audit_query(catalog, a, period, filters)
    return _rate_audit_query(catalog, a, period, filters)


def _rate_audit_query(
    catalog: Catalog,
    a: VersionedRateAudit,
    period: Period,
    filters: Mapping[str, Sequence[str]],
) -> Query:
    p = catalog.profile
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


def _rate_sum(prefix: str, rate_columns: Sequence[str]) -> str:
    return " + ".join(f"{prefix}{ident(c)}" for c in rate_columns)


def _cost_audit_query(
    catalog: Catalog,
    a: VersionedCostAudit,
    period: Period,
    filters: Mapping[str, Sequence[str]],
    *,
    at_record_date: bool,
) -> Query:
    p = catalog.profile
    cols = {k: ident(p.dimensions[k].column) for k in a.keys}
    keys = ", ".join(f"f.{c} AS {ident(k)}" for k, c in cols.items())
    names = ", ".join(ident(k) for k in cols)
    on = " AND ".join(f"v.{c} = f.{c}" for c in cols.values())
    d = f"f.{ident(a.date_column)}"
    version = (
        f"{d} >= v.{ident(a.valid_from_column)} AND {d} < v.{ident(a.valid_to_column)}"
        if at_record_date
        else f"v.{ident(a.current_column)}"
    )
    stored, rebuilt = [], []
    for c in a.components:
        stored.append(f"f.{ident(c.stored_column)} AS {ident(f'pit_{c.id}')}")
        # Cents per term and row, the rounding of the ETL (etl/sql/gold.sql).
        terms = " + ".join(
            f"round(CAST(f.{ident(term.base_column)} AS DECIMAL(18, 6))"
            f" * ({_rate_sum('v.', term.rate_columns)}), 2)"
            for term in c.terms
        )
        rebuilt.append(f"{terms} AS {ident(f'naive_{c.id}')}")
    pit_costs = " - ".join(ident(f"pit_{c.id}") for c in a.components)
    naive_costs = " - ".join(ident(f"naive_{c.id}") for c in a.components)
    parts = ",\n       ".join(
        f"sum({ident(f'{side}_{c.id}')}) AS {ident(f'{side}_{c.id}')}"
        for c in a.components
        for side in ("pit", "naive")
    )
    where, params = _filters(catalog, filters, prefix="f.")
    conds = [f"{d} >= $start", f"{d} < $end", *where]
    params |= {"start": period.start, "end": period.end}
    columns = ",\n         ".join([*stored, *rebuilt])
    sql = (
        "WITH rows AS (\n"
        f"  SELECT CAST(date_trunc('month', {d}) AS DATE) AS month, {keys},\n"
        f"         CAST(f.{ident(a.quantity_column)} AS DECIMAL(38, 12)) AS quantity,\n"
        f"         f.{ident(a.revenue_column)} AS revenue,\n"
        f"         v.{ident(a.version_column)} IS NULL AS unmatched,\n"
        f"         {columns}\n"
        f"  FROM {ident(a.actual_table)} f\n"
        f"  LEFT JOIN {ident(a.versions_table)} v ON {on} AND {version}\n"
        f"  WHERE {' AND '.join(conds)}\n"
        ")\n"
        f"SELECT month, {names},\n"
        "       sum(quantity) AS quantity,\n"
        f"       sum(revenue - {pit_costs}) AS pit,\n"
        f"       sum(revenue - {naive_costs}) AS naive,\n"
        "       sum(CASE WHEN unmatched THEN quantity ELSE 0 END) AS unmatched_quantity,\n"
        f"       {parts}\n"
        "FROM rows\nGROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)


def _attribution_facts(
    catalog: Catalog, a: VersionedAttributionAudit, period: Period
) -> tuple[str, dict[str, object]]:
    """CTEs ``latest`` (last keys per entity) and ``facts`` (each fact with both keys).

    ``facts`` holds every key column twice, as ``pit_<column>`` and ``now_<column>``.
    """
    p = catalog.profile
    names = [p.dimensions[k].column for k in a.keys]
    columns = [ident(c) for c in names]
    entity, version = ident(a.entity_column), ident(a.version_column)
    d = f"f.{ident(a.date_column)}"
    conds = [f"{d} >= $start", f"{d} < $end"]
    params: dict[str, object] = {"start": period.start, "end": period.end}
    if a.row_filter is not None:
        conds.append(f"f.{ident(a.row_filter.column)} = $row_value")
        params["row_value"] = a.row_filter.equals
    pit = ", ".join(f"f.{ident(c)} AS {ident(f'pit_{c}')}" for c in names)
    now = ", ".join(f"l.{ident(c)} AS {ident(f'now_{c}')}" for c in names)
    sql = (
        "WITH latest AS (\n"
        f"  SELECT {entity}, {', '.join(columns)}\n"
        f"  FROM {ident(a.versions_table)}\n"
        f"  QUALIFY row_number() OVER (PARTITION BY {entity} ORDER BY {version} DESC) = 1\n"
        "), facts AS (\n"
        f"  SELECT CAST(date_trunc('month', {d}) AS DATE) AS month, {d} AS day,\n"
        f"         f.{entity} AS entity, l.{entity} IS NOT NULL AS matched, {pit}, {now},\n"
        f"         CAST(f.{ident(a.value_column)} AS DECIMAL(38, 2)) AS value,\n"
        f"         CAST(f.{ident(a.quantity_column)} AS DECIMAL(38, 12)) AS quantity\n"
        f"  FROM {ident(a.fact_table)} f\n"
        f"  LEFT JOIN latest l ON l.{entity} = f.{entity}\n"
        f"  WHERE {' AND '.join(conds)}\n"
        ")"
    )
    return sql, params


def _attribution_audit_query(
    catalog: Catalog,
    a: VersionedAttributionAudit,
    period: Period,
    filters: Mapping[str, Sequence[str]],
) -> Query:
    p = catalog.profile
    facts, params = _attribution_facts(catalog, a, period)
    names = [p.dimensions[k].column for k in a.keys]
    pit_keys = ", ".join(f"{ident(f'pit_{c}')} AS {ident(c)}" for c in names)
    now_keys = ", ".join(f"{ident(f'now_{c}')} AS {ident(c)}" for c in names)
    out = ", ".join(f"{ident(c)} AS {ident(k)}" for k, c in zip(a.keys, names, strict=True))
    where, fparams = _filters(catalog, filters)
    params |= fparams
    sql = (
        f"{facts}, sides AS (\n"
        f"  SELECT month, {pit_keys}, value AS pit, NULL AS naive, quantity,\n"
        "         CASE WHEN matched THEN 0 ELSE quantity END AS unmatched\n"
        "  FROM facts\n"
        "  UNION ALL\n"
        f"  SELECT month, {now_keys}, 0 AS pit, value AS naive, 0, 0\n"
        "  FROM facts WHERE matched\n"
        ")\n"
        f"SELECT month, {out}, sum(quantity) AS quantity, sum(pit) AS pit, sum(naive) AS naive,\n"
        "       sum(unmatched) AS unmatched_quantity\n"
        "FROM sides\n"
        + (f"WHERE {' AND '.join(where)}\n" if where else "")
        + "GROUP BY ALL\nORDER BY ALL"
    )
    return Query(sql, params)


def audit_moves_query(
    catalog: Catalog, audit_id: str, period: Period, filters: Mapping[str, Sequence[str]]
) -> Query:
    """Entities whose facts carry other keys than their last version (``versioned_attribution``).

    Columns: ``entity, <keys>, <current keys>, first_day, last_day, records, quantity, value``,
    largest value first. A filter keeps a move when either its old or its current key passes.

    Raises:
        RequestError: if the profile has no such audit, or it is not an attribution audit.
    """
    a = _audit(catalog, audit_id)
    if not isinstance(a, VersionedAttributionAudit):
        raise RequestError("this audit has no moves", audit=audit_id)
    p = catalog.profile
    facts, params = _attribution_facts(catalog, a, period)
    names = [p.dimensions[k].column for k in a.keys]
    pit = [ident(f"pit_{c}") for c in names]
    now = [ident(f"now_{c}") for c in names]
    changed = " OR ".join(f"{old} <> {new}" for old, new in zip(pit, now, strict=True))
    conds = ["matched", f"({changed})"]
    if filters:
        old, fparams = _filters(catalog, filters, side="pit_")
        new, _ = _filters(catalog, filters, side="now_")
        params |= fparams
        conds.append(f"(({' AND '.join(old)}) OR ({' AND '.join(new)}))")
    group = ", ".join(["entity", *pit, *now])
    sql = (
        f"{facts}\n"
        f"SELECT {group}, min(day) AS first_day, max(day) AS last_day, count(*) AS records,\n"
        "       sum(quantity) AS quantity, sum(value) AS value\n"
        "FROM facts\n"
        f"WHERE {' AND '.join(conds)}\n"
        f"GROUP BY {group}\n"
        f"ORDER BY value DESC, {group}"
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
    """Versions of the audited table with what each one priced in ``period``.

    Columns: ``<keys>, version, <rates>, valid_from, valid_to, is_current, records, quantity``;
    one rate for ``versioned_rate``, one per cost term for ``versioned_cost``. A version that
    priced nothing in the period is kept (zeros). The join is point-in-time:
    ``date >= valid_from AND date < valid_to``.

    Raises:
        RequestError: for an unknown audit, one without versioned rates, or a bad filter.
    """
    a = _audit(catalog, audit_id)
    if isinstance(a, VersionedAttributionAudit):
        raise RequestError("this audit has no version timeline", audit=audit_id)
    p = catalog.profile
    cols = {k: ident(p.dimensions[k].column) for k in a.keys}
    keys = ", ".join(f"v.{c} AS {ident(k)}" for k, c in cols.items())
    on = " AND ".join(f"f.{c} = v.{c}" for c in cols.values())
    d = f"f.{ident(a.date_column)}"
    qty = f"CAST(f.{ident(a.quantity_column)} AS DECIMAL(38, 12))"
    joins = [on, f"{d} >= v.{ident(a.valid_from_column)}", f"{d} < v.{ident(a.valid_to_column)}"]
    joins += [f"{d} >= $start", f"{d} < $end"]
    params: dict[str, object] = {"start": period.start, "end": period.end}
    if isinstance(a, VersionedCostAudit):
        table = a.actual_table
        rates = ", ".join(
            f"{_rate_sum('v.', term.rate_columns)} AS {ident(f'rate_{term.id}')}"
            for term in a.terms
        )
        records = f"coalesce(sum(f.{ident(a.count_column)}), 0)"
    else:
        table = a.fact_table
        rates = f"v.{ident(a.rate_column)} AS rate"
        records = f"count({d})"
        if a.row_filter is not None:
            joins.append(f"f.{ident(a.row_filter.column)} = $row_value")
            params["row_value"] = a.row_filter.equals
    where, fparams = _filters(catalog, filters, prefix="v.")
    params |= fparams
    sql = (
        f"SELECT {keys}, v.{ident(a.version_column)} AS version,\n"
        f"       {rates}, v.{ident(a.valid_from_column)} AS valid_from,\n"
        f"       v.{ident(a.valid_to_column)} AS valid_to,\n"
        f"       v.{ident(a.current_column)} AS is_current,\n"
        f"       {records} AS records, coalesce(sum({qty}), 0) AS quantity\n"
        f"FROM {ident(a.versions_table)} v\n"
        f"LEFT JOIN {ident(table)} f ON {' AND '.join(joins)}\n"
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
