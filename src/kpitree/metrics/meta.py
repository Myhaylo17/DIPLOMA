"""Profile metadata the API shows: data span, dimension values and the KPI tree (KB §5)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb

from kpitree.common.errors import RequestError
from kpitree.common.sql import ident
from kpitree.metrics.models import Catalog, ProductMetric, SumMetric
from kpitree.metrics.sql import Period, coverage_query


@dataclass(frozen=True)
class DataSpan:
    """Dates the profile's tables cover.

    Attributes:
        first_month: First day of the first complete month.
        last_month: First day of the last complete month.
        first_day: First date of the daily table (``None`` without one).
        last_day: Last date of the daily table (``None`` without one).
    """

    first_month: date
    last_month: date
    first_day: date | None
    last_day: date | None

    @property
    def months_end(self) -> date:
        """Exclusive end of the complete months."""
        return Period.month(self.last_month).end


def data_span(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> DataSpan:
    """First and last dates of the monthly (and daily) table.

    Raises:
        RequestError: if the monthly table is empty.
    """
    q = coverage_query(catalog.profile.source.monthly)
    first, last = con.execute(q.sql).fetchall()[0]
    if first is None or last is None:
        raise RequestError("the source table is empty")
    d_first = d_last = None
    daily = catalog.profile.source.daily
    if daily is not None:
        d_first, d_last = con.execute(coverage_query(daily).sql).fetchall()[0]
    return DataSpan(first, last, d_first, d_last)


def latest_complete_month(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> date:
    """First day of the last complete month of the monthly table."""
    return data_span(con, catalog).last_month


def dimension_values(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> dict[str, list[str]]:
    """Distinct values of every dimension in the monthly table (sorted)."""
    table = ident(catalog.profile.source.monthly.table)
    out: dict[str, list[str]] = {}
    for dim_id, dim in catalog.profile.dimensions.items():
        rows = con.execute(
            f"SELECT DISTINCT {ident(dim.column)} FROM {table} ORDER BY 1"
        ).fetchall()
        out[dim_id] = [str(r[0]) for r in rows]
    return out


@dataclass(frozen=True)
class TreeNode:
    """A node of the KPI tree: a metric, or a factor of a product metric.

    Attributes:
        id: Metric id, or ``<metric>.<factor>`` for a factor.
        label: Display label from the registry.
        parent: Parent node id (``None`` for a root).
        kind: ``metric`` or ``factor``.
        metric: Metric the node belongs to (itself for a metric node).
        sign: ``-1`` for a term that is subtracted from its parent metric, else ``1``.
        formula: Text of the definition.
    """

    id: str
    label: str
    parent: str | None
    kind: str
    metric: str
    sign: int
    formula: str


def _term_text(measure: str, scope: str) -> str:
    return measure if scope == "segment" else f"Σ {measure}"


def factor_formula(catalog: Catalog, factor_id: str) -> str:
    """``U = Σ rented_days / Σ available_days`` (Σ: sum over all segments of the period)."""
    reg = catalog.registry
    f = reg.factors[factor_id]
    text = _term_text(reg.measure_name(f.numerator.measure), f.numerator.scope)
    if f.denominator is not None:
        name = reg.measure_name(f.denominator.measure)
        text += f" / {_term_text(name, f.denominator.scope)}"
    return f"{f.symbol} = {text}"


def metric_formula(catalog: Catalog, metric_id: str) -> str:
    """Product metrics ``revenue = A · U · S_i · P_i``; sums ``profit = revenue - costs``."""
    m = catalog.metric(metric_id)
    if isinstance(m, ProductMetric):
        symbols = " · ".join(catalog.registry.factors[f].symbol for f in m.factors)
        return f"{metric_id} = {symbols}"
    parts = []
    for i, t in enumerate(m.terms):
        sign = "+" if t.sign == 1 else "-"
        parts.append(f"{sign} {t.metric}" if i else (t.metric if t.sign == 1 else f"- {t.metric}"))
    return f"{metric_id} = " + " ".join(parts)


def metric_tree(catalog: Catalog) -> list[TreeNode]:
    """Trees of every top-level metric (one not used as a term of another), roots first."""
    reg = catalog.registry
    nodes: list[TreeNode] = []
    used = {
        t.metric
        for m in catalog.profile.metrics.values()
        if isinstance(m, SumMetric)
        for t in m.terms
    }

    def add_metric(mid: str, parent: str | None, sign: int) -> None:
        m = catalog.metric(mid)
        nodes.append(
            TreeNode(
                mid,
                reg.metrics[mid].label,
                parent,
                "metric",
                mid,
                sign,
                metric_formula(catalog, mid),
            )
        )
        if isinstance(m, SumMetric):
            for t in m.terms:
                add_metric(t.metric, mid, t.sign)
            return
        for fid in m.factors:
            nodes.append(
                TreeNode(
                    f"{mid}.{fid}",
                    reg.factors[fid].label,
                    mid,
                    "factor",
                    mid,
                    1,
                    factor_formula(catalog, fid),
                )
            )

    for mid in catalog.profile.metrics:
        if mid not in used:
            add_metric(mid, None, 1)
    return nodes
