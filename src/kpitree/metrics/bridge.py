"""Factor bridge over months: one LMDI decomposition per month of a range (ADR-0020, F3).

``bridge(con, catalog, request)`` reads the monthly measures of the whole range with one query and
decomposes every month against its base month: the month before (``mom``) or the same month of
the year before (``yoy``). Each step is exactly the two-period decomposition of that pair
(:func:`kpitree.metrics.decomposition.decompose`), with the same segments, zero handling and zero
residual.

In ``mom`` mode the steps form a chain, so their changes add up to ``V_last - V_first``. The
summed effect of a factor is a *chained* effect: it follows the path through every month and
differs in general from a single decomposition of the two end points (chaining and non-chaining
analysis, Ang 2005). In ``yoy`` mode the steps overlap, so they have no meaningful sum.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import duckdb
import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import RequestError
from kpitree.engine.composite import Component, CompositeDecomposition, combine
from kpitree.engine.factors import decompose_product
from kpitree.engine.lmdi import Array, ZeroMode
from kpitree.metrics.decomposition import Notice, _length_factor
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import (
    Period,
    Query,
    check_coverage,
    coverage_query,
    segment_series_query,
)

StepMode = Literal["mom", "yoy"]
LAG: Mapping[StepMode, int] = {"mom": 1, "yoy": 12}
MAX_STEPS = 36


@dataclass(frozen=True)
class BridgeRequest:
    """What to decompose: ``period`` holds the comparison months, whole months only."""

    metric: str
    period: Period
    step: StepMode = "mom"
    filters: Mapping[str, Sequence[str]] = field(default_factory=dict)
    zero_mode: ZeroMode = "entry_exit"


@dataclass(frozen=True)
class BridgeStep:
    """One month against its base month."""

    base: Period
    comparison: Period
    result: CompositeDecomposition


@dataclass(frozen=True)
class BridgeTotals:
    """Sums over a chain, in the unit of the metric.

    ``residual`` is ``(comparison - base)`` minus all effects and the entry/exit term.
    """

    base: float
    comparison: float
    effects: Mapping[str, float]
    entry_exit: float
    residual: float

    @property
    def change(self) -> float:
        """``V_last - V_first``."""
        return self.comparison - self.base


@dataclass(frozen=True)
class BridgeResult:
    """Steps in order of time.

    Attributes:
        profile: Profile id.
        request: The request.
        table: Name of the monthly table.
        factors: Factor ids in the order of the metric.
        steps: One entry per month that has its base month in the data.
        omitted: Months of the range without a base month.
        totals: Sums of the chain; ``None`` for ``yoy`` and without steps.
        notices: Remarks on the whole bridge.
        queries: Coverage and series query.
    """

    profile: str
    request: BridgeRequest
    table: str
    factors: tuple[str, ...]
    steps: tuple[BridgeStep, ...]
    omitted: tuple[date, ...]
    totals: BridgeTotals | None
    notices: tuple[Notice, ...]
    queries: tuple[Query, ...]


def shift_month(first: date, months: int) -> date:
    """The first of the month ``months`` later (earlier if negative)."""
    k = first.year * 12 + first.month - 1 + months
    return date(k // 12, k % 12 + 1, 1)


def months_of(period: Period) -> list[date]:
    """First days of the months of a whole-month period."""
    n = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month
    return [shift_month(period.start, i) for i in range(n)]


@dataclass(frozen=True)
class _MonthTable:
    """The measures of a range as float64, converted once for all steps.

    Attributes:
        measures: Names, in the order of the last axis of ``values``.
        position: Row of a month that has data.
        values: Shape (months, segments, measures), segments in sorted order, 0 without a row.
        present: Shape (months, segments): the segment has a row in the month.
    """

    measures: tuple[str, ...]
    position: Mapping[date, int]
    values: Array
    present: NDArray[np.bool_]

    @classmethod
    def of(
        cls, rows: Sequence[tuple[Any, ...]], n_dims: int, measures: Sequence[str]
    ) -> _MonthTable:
        """From the rows ``month, <segment dims>, <measures>`` of a series query."""
        position = {m: i for i, m in enumerate(sorted({r[0] for r in rows}))}
        keys = [r[1 : 1 + n_dims] for r in rows]
        names = {k: tuple(str(v) for v in k) for k in set(keys)}
        column = {s: i for i, s in enumerate(sorted(set(names.values())))}
        at = ([position[r[0]] for r in rows], [column[names[k]] for k in keys])
        values = np.zeros((len(position), len(column), len(measures)))
        present = np.zeros(values.shape[:2], dtype=bool)
        if rows:
            values[at] = np.array([r[1 + n_dims :] for r in rows], dtype=np.float64)
            present[at] = True
        return cls(tuple(measures), position, values, present)

    def pair(self, base: date, comparison: date) -> tuple[dict[str, Array], dict[str, Array]]:
        """Measures of two months over the segments that have a row in either of them.

        The segments and their order are those of ``decompose`` for the two months, so the sums of
        the engine see the same numbers in the same order.
        """
        months = [self.position.get(m) for m in (base, comparison)]
        found = [m for m in months if m is not None]
        used = np.flatnonzero(self.present[found].any(axis=0))

        def month(at: int | None) -> dict[str, Array]:
            if at is None:
                return {m: np.zeros(used.size) for m in self.measures}
            return {m: self.values[at, used, j] for j, m in enumerate(self.measures)}

        return month(months[0]), month(months[1])


def _totals(steps: Sequence[BridgeStep], factors: Sequence[str]) -> BridgeTotals:
    base = float(steps[0].result.v0.sum())
    comparison = float(steps[-1].result.v1.sum())
    effects = {
        f: float(sum(s.result.factor_totals[j] for s in steps)) for j, f in enumerate(factors)
    }
    entry_exit = float(sum(s.result.entry_exit.sum() for s in steps))
    residual = comparison - base - sum(effects.values()) - entry_exit
    return BridgeTotals(base, comparison, effects, entry_exit, residual)


def bridge(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: BridgeRequest
) -> BridgeResult:
    """Decompose every month of ``request.period`` against its base month.

    Raises:
        ConfigError: if the metric is not in the profile.
        RequestError: for a range that is not whole months, lies outside the data or has more
            than :data:`MAX_STEPS` months, and for a bad filter.
        EngineError: if the data do not satisfy the factor identities.
    """
    catalog.metric(request.metric)
    if not request.period.whole_months:
        raise RequestError("a bridge needs whole months", start=request.period.start)
    months = months_of(request.period)
    if len(months) > MAX_STEPS:
        raise RequestError("too many months for a bridge", months=len(months), limit=MAX_STEPS)
    table = catalog.profile.source.monthly
    cov = coverage_query(table)
    first, last = con.execute(cov.sql, dict(cov.params)).fetchall()[0]
    check_coverage("monthly", first, last, [request.period])
    lag = LAG[request.step]
    pairs = [(shift_month(m, -lag), m) for m in months]
    omitted = tuple(m for b, m in pairs if b < first)
    pairs = [(b, m) for b, m in pairs if b >= first]

    measures = catalog.measures_of(request.metric)
    read = Period(pairs[0][0] if pairs else request.period.start, request.period.end)
    query = segment_series_query(catalog, measures, read, request.filters)
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    by_month = _MonthTable.of(rows, len(catalog.profile.segment_by), measures)
    specs = catalog.components(request.metric)
    steps = []
    for b, m in pairs:
        m0, m1 = by_month.pair(b, m)
        components = [
            Component(spec.metric, sign, decompose_product(spec, m0, m1, request.zero_mode))
            for spec, sign in specs
        ]
        steps.append(
            BridgeStep(Period.month(b), Period.month(m), combine(request.metric, components))
        )

    factors = tuple(dict.fromkeys(f.id for spec, _ in specs for f in spec.factors))
    notices = []
    if omitted:
        notices.append(
            Notice(
                "months_omitted",
                "Months without a base month in the data are left out.",
                {"months": [m.isoformat() for m in omitted]},
            )
        )
    empty = [m for m in sorted({m for pair in pairs for m in pair}) if m not in by_month.position]
    if empty:
        notices.append(
            Notice(
                "months_without_rows",
                "Months without rows for these filters count as zero: their change is entry/exit.",
                {"months": [m.isoformat() for m in empty]},
            )
        )
    if any(s.base.days != s.comparison.days for s in steps):
        notices.append(
            Notice(
                "period_length_mismatch",
                "Months differ in length; the difference in days is part of the "
                f"{_length_factor(catalog, request.metric)} effect.",
            )
        )
    return BridgeResult(
        profile=catalog.profile.id,
        request=request,
        table=table.table,
        factors=factors,
        steps=tuple(steps),
        omitted=omitted,
        totals=_totals(steps, factors) if steps and request.step == "mom" else None,
        notices=tuple(notices),
        queries=(cov, query),
    )
