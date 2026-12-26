"""Decomposition service: segment measures from gold, factors and LMDI from the engine.

``decompose(con, catalog, request)`` reads the measures of both periods with one generated
query, aligns the segments of the two periods (a segment missing in a period has zeros, which
the engine treats as entry or exit), decomposes every product component with LMDI-I and
combines them with their signs (profit = revenue - variable costs - fixed costs, KB §4.1).

Periods of different length are allowed: the factor that is a total over the period (capacity
``A``, or the volume ``N`` of a profile without capacity) counts days, so the length difference is
part of its effect (KB §4.1). The result then carries the warning
``period_length_mismatch`` instead of failing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import duckdb

from kpitree.engine.composite import Component, CompositeDecomposition, combine
from kpitree.engine.factors import decompose_product
from kpitree.engine.lmdi import ZeroMode
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import (
    Grain,
    Period,
    Query,
    check_coverage,
    coverage_query,
    grain_for,
    segment_measures_query,
)

Segment = tuple[str, ...]
#: Measure id to its value per segment, in the order of the segments.
SegmentMeasures = Mapping[str, Sequence[Decimal]]


@dataclass(frozen=True)
class Notice:
    """A non-fatal remark on a result."""

    code: str
    message: str
    context: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class DecompositionRequest:
    """What to decompose (abstract keys only, KB §5)."""

    metric: str
    base: Period
    comparison: Period
    filters: Mapping[str, Sequence[str]] = field(default_factory=dict)
    zero_mode: ZeroMode = "entry_exit"


@dataclass(frozen=True)
class DecompositionResult:
    """Decomposition of one metric between two periods.

    Attributes:
        profile: Profile id.
        request: The request.
        grain: ``monthly`` or ``daily`` table used.
        table: Name of that table.
        dimensions: Segment dimension ids, the order of each segment tuple.
        segments: Segment keys in row order of the decomposition.
        result: Signed decomposition (a product metric has one component).
        notices: Warnings such as ``period_length_mismatch``.
        queries: Executed queries, printable for the Explain drawer.
        measures: What was read for the base and the comparison period (empty when the
            decomposition was not made from a table).
    """

    profile: str
    request: DecompositionRequest
    grain: Grain
    table: str
    dimensions: tuple[str, ...]
    segments: tuple[Segment, ...]
    result: CompositeDecomposition
    notices: tuple[Notice, ...]
    queries: tuple[Query, ...]
    measures: tuple[SegmentMeasures, SegmentMeasures] = field(default=({}, {}), repr=False)

    def by_dimension(self, dimension: str) -> dict[str, dict[str, float]]:
        """Effects summed by one dimension's values (additivity of LMDI over segments).

        Returns:
            ``{value: {factor id: effect, ..., "entry_exit": x, "base": v0, "comparison": v1}}``.
        """
        k = self.dimensions.index(dimension)
        out: dict[str, dict[str, float]] = {}
        r = self.result
        for i, seg in enumerate(self.segments):
            row = out.setdefault(
                seg[k], dict.fromkeys((*r.factors, "entry_exit", "base", "comparison"), 0.0)
            )
            for j, f in enumerate(r.factors):
                row[f] += float(r.effects[i, j])
            row["entry_exit"] += float(r.entry_exit[i])
            row["base"] += float(r.v0[i])
            row["comparison"] += float(r.v1[i])
        return dict(sorted(out.items()))


def _fetch(con: duckdb.DuckDBPyConnection, query: Query) -> list[tuple[Any, ...]]:
    return con.execute(query.sql, dict(query.params)).fetchall()


def _length_factor(catalog: Catalog, metric: str) -> str:
    """Name of the factor that grows with the number of days: the one that is not a ratio."""
    for spec, _ in catalog.components(metric):
        for f in spec.factors:
            if f.denominator is None:
                return catalog.registry.factors[f.id].label
    return "first factor"


def _align(
    rows: Sequence[tuple[Any, ...]], n_dims: int, measures: Sequence[str]
) -> tuple[tuple[Segment, ...], list[dict[str, list[Decimal]]]]:
    """Segment keys (sorted union of both periods) and measures per period, zeros if absent."""
    keyed: dict[tuple[int, Segment], tuple[Any, ...]] = {}
    for row in rows:
        keyed[(int(row[0]), tuple(str(v) for v in row[1 : 1 + n_dims]))] = row[1 + n_dims :]
    segments = tuple(sorted({seg for _, seg in keyed}))
    zero = (Decimal(0),) * len(measures)
    periods = []
    for p in (0, 1):
        vals = [keyed.get((p, seg), zero) for seg in segments]
        periods.append({m: [Decimal(v[j]) for v in vals] for j, m in enumerate(measures)})
    return segments, periods


def decompose(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: DecompositionRequest
) -> DecompositionResult:
    """Decompose ``request.metric`` between the base and the comparison period.

    Raises:
        ConfigError: if the metric is not in the profile.
        RequestError: for an unknown filter, an empty filter or a period outside the data.
        EngineError: if the data do not satisfy the factor identities.
    """
    catalog.metric(request.metric)
    periods = (request.base, request.comparison)
    grain, table = grain_for(catalog, periods)
    cov = coverage_query(table)
    first, last = _fetch(con, cov)[0]
    check_coverage(grain, first, last, periods)
    measures = catalog.measures_of(request.metric)
    query = segment_measures_query(catalog, measures, periods, request.filters, table)
    segments, (m0, m1) = _align(_fetch(con, query), len(catalog.profile.segment_by), measures)
    components = [
        Component(spec.metric, sign, decompose_product(spec, m0, m1, request.zero_mode))
        for spec, sign in catalog.components(request.metric)
    ]
    notices = []
    if request.base.days != request.comparison.days:
        notices.append(
            Notice(
                "period_length_mismatch",
                "Periods differ in length; the difference in days is part of the "
                f"{_length_factor(catalog, request.metric)} effect.",
                {"base_days": request.base.days, "comparison_days": request.comparison.days},
            )
        )
    if not segments:
        notices.append(Notice("no_data", "No rows match the periods and filters."))
    return DecompositionResult(
        profile=catalog.profile.id,
        request=request,
        grain=grain,
        table=table.table,
        dimensions=tuple(catalog.profile.segment_by),
        segments=segments,
        result=combine(request.metric, components),
        notices=tuple(notices),
        queries=(cov, query),
        measures=(m0, m1),
    )
