"""Overview page service: KPI cards, weekly curve, utilisation-vs-margin matrix, headline.

Everything is computed from the profile's ``overview`` section and the gold tables; no domain
name is hard-coded. The headline is a template over the decomposition of the chosen metric (no
LLM, KB §5). Quadrants split at the median of each axis over the segments (A-026).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

import duckdb

from kpitree.common.errors import ConfigError, RequestError
from kpitree.metrics.decomposition import (
    DecompositionRequest,
    DecompositionResult,
    _align,
    _fetch,
    decompose,
)
from kpitree.metrics.models import Catalog, KpiDef, Quadrants, split_term
from kpitree.metrics.sql import (
    Bucket,
    Period,
    Query,
    check_coverage,
    coverage_query,
    grain_for,
    segment_measures_query,
    series_query,
)

Segment = tuple[str, ...]


def kpi_value(kpi: KpiDef, measures: Mapping[str, float]) -> float | None:
    """Signed sum of the numerator terms, divided by the denominator terms if there are any.

    Returns ``None`` for a ratio with a zero denominator.
    """

    def total(terms: Sequence[str]) -> float:
        out = 0.0
        for t in terms:
            sign, name = split_term(t)
            out += sign * measures[name]
        return out

    num = total(kpi.numerator)
    if kpi.denominator is None:
        return num
    den = total(kpi.denominator)
    return num / den if den != 0 else None


def kpi_measures(kpi: KpiDef) -> set[str]:
    """Measures a KPI reads."""
    return {split_term(t)[1] for t in [*kpi.numerator, *(kpi.denominator or [])]}


@dataclass(frozen=True)
class KpiCard:
    """A KPI over the two periods with its sparkline (comparison period)."""

    kpi: KpiDef
    base: float | None
    comparison: float | None
    sparkline: tuple[tuple[date, float | None], ...]

    @property
    def change(self) -> float | None:
        """``comparison - base`` (``None`` if either is undefined)."""
        if self.base is None or self.comparison is None:
            return None
        return self.comparison - self.base

    @property
    def change_pct(self) -> float | None:
        """Change relative to ``|base|`` (``None`` if undefined or the base is 0)."""
        c = self.change
        return None if c is None or not self.base else c / abs(self.base)


@dataclass(frozen=True)
class WeekPoint:
    """One week of the P0 vs P1 curve (index counted from each period's start).

    ``base_days`` and ``comparison_days`` are the days the week has in each period (a last week
    can be partial)."""

    index: int
    base: float | None
    comparison: float | None
    base_days: int
    comparison_days: int


@dataclass(frozen=True)
class MatrixPoint:
    """A segment of the matrix in the comparison period."""

    segment: Segment
    x: float | None
    y: float | None
    size: float
    size_share: float
    quadrant: str | None


@dataclass(frozen=True)
class TopDrop:
    """The segment with the largest drop of the headline metric and its main factor.

    ``factor`` is ``entry_exit`` when the drop comes mostly from a segment that left.
    """

    segment: Segment
    change: float
    factor: str
    factor_effect: float


@dataclass(frozen=True)
class OverviewResult:
    """Overview of two periods."""

    profile: str
    metric: str
    base: Period
    comparison: Period
    dimensions: tuple[str, ...]
    kpis: tuple[KpiCard, ...]
    weekly: tuple[WeekPoint, ...]
    matrix: tuple[MatrixPoint, ...]
    thresholds: tuple[float, float] | None
    headline_change: float
    headline_pct: float | None
    top_drop: TopDrop | None
    decomposition: DecompositionResult
    queries: tuple[tuple[str, Query], ...]


def _floats(values: Sequence[object]) -> list[float]:
    return [float(v) for v in values]  # type: ignore[arg-type]


def _quadrant(q: Quadrants, x: float, y: float, tx: float, ty: float) -> str:
    """Quadrant name: an axis is high at or above its median."""
    if x >= tx:
        return q.high_high if y >= ty else q.high_low
    return q.low_high if y >= ty else q.low_low


def main_cause(
    factors: Sequence[str], effects: Sequence[float], entry_exit: float
) -> tuple[str, float]:
    """The part of a drop with the most negative effect: a factor or ``entry_exit``.

    Both are compared together: a segment without sales in one period can have factor effects of
    its fixed costs next to a large entry/exit term.
    """
    parts = [*zip(factors, (float(e) for e in effects), strict=True), ("entry_exit", entry_exit)]
    return min(parts, key=lambda p: p[1])


def metric_terms(catalog: Catalog, metric: str) -> list[tuple[int, str]]:
    """``(sign, measure)`` of a metric: itself for a product metric, its terms for a sum."""
    return [(sign, spec.measure) for spec, sign in catalog.components(metric)]


def overview(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    metric: str,
    base: Period,
    comparison: Period,
    filters: Mapping[str, Sequence[str]],
) -> OverviewResult:
    """Cards, weekly curve, matrix and headline numbers.

    Raises:
        ConfigError: if the profile has no ``overview`` section or no such metric.
        RequestError: for a bad filter or a period outside the data.
    """
    ov = catalog.profile.overview
    if ov is None:
        raise ConfigError("profile has no overview section", profile=catalog.profile.id)
    catalog.metric(metric)
    periods = (base, comparison)
    grain, table = grain_for(catalog, periods)
    cov = coverage_query(table)
    first, last = _fetch(con, cov)[0]
    check_coverage(grain, first, last, periods)

    needed = sorted({m for k in ov.kpis for m in kpi_measures(k)})
    seg_q = segment_measures_query(catalog, needed, periods, filters, table)
    segments, (m0, m1) = _align(_fetch(con, seg_q), len(catalog.profile.segment_by), needed)
    queries: list[tuple[str, Query]] = [("coverage", cov), ("segment_measures", seg_q)]

    def totals(m: dict[str, list[object]]) -> dict[str, float]:
        return {k: sum(_floats(v)) for k, v in m.items()}

    t0, t1 = totals(m0), totals(m1)  # type: ignore[arg-type]

    # sparklines: daily values of the comparison period (monthly points without a daily table)
    spark_bucket: Bucket = "day" if catalog.profile.source.daily is not None else "month"
    spark_q = series_query(catalog, needed, comparison, filters, spark_bucket)
    spark_rows = _fetch(con, spark_q)
    queries.append(("sparkline_series", spark_q))
    cards = []
    for kpi in ov.kpis:
        spark = []
        for row in spark_rows:
            day_measures = dict(zip(needed, _floats(row[1:]), strict=True))
            spark.append((row[0], kpi_value(kpi, day_measures)))
        cards.append(KpiCard(kpi, kpi_value(kpi, t0), kpi_value(kpi, t1), tuple(spark)))

    # weekly curve of the chosen metric, P0 against P1
    terms = metric_terms(catalog, metric)
    weekly: list[WeekPoint] = []
    if catalog.profile.source.daily is not None:
        week_measures = sorted({m for _, m in terms})
        series = []
        for p in periods:
            q = series_query(catalog, week_measures, p, filters, "week")
            queries.append(("weekly_base" if p is base else "weekly_comparison", q))
            rows = _fetch(con, q)
            series.append(
                {
                    int(r[0]): sum(sign * float(r[1 + week_measures.index(m)]) for sign, m in terms)
                    for r in rows
                }
            )
        for i in range(max((len(range(0, p.days, 7)) for p in periods), default=0)):
            days = [max(0, min(7, p.days - 7 * i)) for p in periods]
            weekly.append(WeekPoint(i, series[0].get(i), series[1].get(i), days[0], days[1]))

    # matrix over the comparison period
    matrix: list[MatrixPoint] = []
    thresholds: tuple[float, float] | None = None
    if ov.matrix is not None:
        by_id = {k.id: k for k in ov.kpis}
        mx, my, ms = by_id[ov.matrix.x], by_id[ov.matrix.y], by_id[ov.matrix.size]
        rows = []
        for i, seg in enumerate(segments):
            cell = {k: float(v[i]) for k, v in m1.items()}
            rows.append((seg, kpi_value(mx, cell), kpi_value(my, cell), kpi_value(ms, cell) or 0.0))
        defined = [r for r in rows if r[1] is not None and r[2] is not None and r[3] > 0]
        # A single segment is its own median: every one would land in the best quadrant.
        if len(defined) > 1:
            thresholds = (
                median(r[1] for r in defined if r[1] is not None),
                median(r[2] for r in defined if r[2] is not None),
            )
        whole = sum(r[3] for r in rows)
        for seg, x, y, size in rows:
            ok = thresholds is not None and x is not None and y is not None and size > 0
            matrix.append(
                MatrixPoint(
                    segment=seg,
                    x=x,
                    y=y,
                    size=size,
                    size_share=size / whole if whole > 0 else 0.0,
                    quadrant=_quadrant(ov.matrix.quadrants, x, y, *thresholds)
                    if ok and thresholds is not None and x is not None and y is not None
                    else None,
                )
            )

    # headline: the decomposition of the chosen metric and its largest drop
    dec = decompose(con, catalog, DecompositionRequest(metric, base, comparison, filters))
    queries.extend(
        [("decomposition_coverage", dec.queries[0]), ("decomposition_segments", dec.queries[1])]
    )
    r = dec.result
    top: TopDrop | None = None
    if len(dec.segments):
        change = r.v1 - r.v0
        i = int(change.argmin())
        if change[i] < 0:
            cause, effect = main_cause(r.factors, r.effects[i], float(r.entry_exit[i]))
            top = TopDrop(dec.segments[i], float(change[i]), cause, effect)
    base_total = float(r.v0.sum())
    return OverviewResult(
        profile=catalog.profile.id,
        metric=metric,
        base=base,
        comparison=comparison,
        dimensions=tuple(catalog.profile.segment_by),
        kpis=tuple(cards),
        weekly=tuple(weekly),
        matrix=tuple(matrix),
        thresholds=thresholds,
        headline_change=r.total_change,
        headline_pct=r.total_change / abs(base_total) if base_total else None,
        top_drop=top,
        decomposition=dec,
        queries=tuple(queries),
    )


def week_start(period: Period, index: int) -> date:
    """First date of week ``index`` of a period."""
    return period.start + timedelta(days=7 * index)


__all__ = [
    "KpiCard",
    "MatrixPoint",
    "OverviewResult",
    "RequestError",
    "TopDrop",
    "WeekPoint",
    "kpi_measures",
    "kpi_value",
    "main_cause",
    "metric_terms",
    "overview",
    "week_start",
]
