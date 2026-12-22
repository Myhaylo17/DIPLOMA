"""Live comparison of decomposition methods on the same data (KB §4.2, Methods Lab).

Every method is fed the factor matrices of :func:`kpitree.engine.factors.factor_inputs`, so the
effects differ only by the method. An additive metric (profit) is the signed sum of its product
components, as in :mod:`kpitree.engine.composite`; the residual of a method is then the signed sum
of the component residuals.

The order spread (how much an effect changes when the factor order changes, over all ``k!``
orders; 24 for four factors) is measured per component, relative to that component's scale; for
an additive metric the largest component value is reported.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

import duckdb
import numpy as np

from kpitree.engine import baselines
from kpitree.engine.baselines import Method
from kpitree.engine.factors import ProductSpec, factor_inputs
from kpitree.engine.lmdi import Array
from kpitree.metrics.decomposition import (
    DecompositionRequest,
    Notice,
    _align,
    _fetch,
)
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import (
    Period,
    Query,
    check_coverage,
    coverage_query,
    grain_for,
    segment_measures_query,
)

Segment = tuple[str, ...]
METHOD_LABELS: Mapping[Method, str] = {
    "lmdi": "LMDI-I (entry/exit)",
    "lmdi_delta": "LMDI-I (δ = 1e-10)",
    "laspeyres": "Laspeyres",
    "paasche": "Paasche",
    "shapley": "Shapley",
    "sequential": "Sequential substitution",
}


@dataclass(frozen=True)
class MethodRow:
    """One method's attribution of the change.

    Attributes:
        method: Method id.
        effects: Factor id to effect summed over segments (signed for additive metrics).
        entry_exit: Change not attributed to factors (LMDI with zeros only).
        residual: Change minus effects and entry/exit.
        relative_residual: ``|residual| / scale``.
        order_spread: Largest change of an effect over all factor orders, relative to scale.
        permutations: Number of factor orders tried (largest over the components).
        elapsed_us: Wall time of the method over all components, microseconds.
    """

    method: Method
    effects: Mapping[str, float]
    entry_exit: float
    residual: float
    relative_residual: float
    order_spread: float
    permutations: int
    elapsed_us: float


@dataclass(frozen=True)
class ComparisonResult:
    """All methods on one request (``table`` is the gold table that was read)."""

    profile: str
    request: DecompositionRequest
    table: str
    segments: tuple[Segment, ...]
    total_change: float
    base_value: float
    comparison_value: float
    factors: tuple[str, ...]
    rows: tuple[MethodRow, ...]
    notices: tuple[Notice, ...]
    queries: tuple[Query, ...]


def compare_methods(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: DecompositionRequest
) -> ComparisonResult:
    """Run every method on ``request.metric`` between the two periods.

    ``request.zero_mode`` is not used: both LMDI modes are listed.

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
    components = catalog.components(request.metric)
    inputs = (
        [(spec, sign, *factor_inputs(spec, m0, m1)) for spec, sign in components]
        if segments
        else []
    )
    ids: list[str] = []
    for spec, _, _, _ in inputs:
        ids += [f for f in spec.factor_ids if f not in ids]
    v0 = sum((sign * _values(spec, m0) for spec, sign in components), np.zeros(len(segments)))
    v1 = sum((sign * _values(spec, m1) for spec, sign in components), np.zeros(len(segments)))
    rows = tuple(
        _row(method, inputs, ids, float(v1.sum() - v0.sum())) for method in baselines.METHODS
    )
    notices = []
    if not segments:
        notices.append(Notice("no_data", "No rows match the periods and filters."))
    return ComparisonResult(
        profile=catalog.profile.id,
        request=request,
        table=table.table,
        segments=segments,
        total_change=float(v1.sum() - v0.sum()),
        base_value=float(v0.sum()),
        comparison_value=float(v1.sum()),
        factors=tuple(ids),
        rows=rows,
        notices=tuple(notices),
        queries=(cov, query),
    )


def _values(spec: ProductSpec, measures: Mapping[str, Sequence[Decimal]]) -> Array:
    return np.array([float(v) for v in measures[spec.measure]], dtype=np.float64)


def _row(
    method: Method,
    inputs: Sequence[tuple[ProductSpec, int, Array, Array]],
    ids: Sequence[str],
    total_change: float,
) -> MethodRow:
    effects = dict.fromkeys(ids, 0.0)
    entry_exit = 0.0
    scale = 0.0
    spread = 0.0
    perms = 1
    elapsed = 0.0
    for spec, sign, x0, x1 in inputs:
        factor_ids = spec.factor_ids
        result, seconds = baselines.timed(method, x0, x1, factor_ids)
        elapsed += seconds
        for k, f in enumerate(factor_ids):
            effects[f] += sign * float(result.effects[:, k].sum())
        entry_exit += sign * float(result.entry_exit.sum())
        scale += result.scale
        spread = max(spread, baselines.order_spread(x0, x1, factor_ids, method))
        perms = max(perms, math.factorial(len(factor_ids)))
    residual = total_change - sum(effects.values()) - entry_exit
    return MethodRow(
        method=method,
        effects=effects,
        entry_exit=entry_exit,
        residual=residual,
        relative_residual=abs(residual) / scale if scale > 0 else 0.0,
        order_spread=spread,
        permutations=perms,
        elapsed_us=elapsed * 1e6,
    )


__all__ = [
    "METHOD_FORMULAS",
    "METHOD_LABELS",
    "ComparisonResult",
    "MethodRow",
    "Period",
    "compare_methods",
]

METHOD_FORMULAS: Mapping[Method, str] = {
    "lmdi": "effect_ik = L(V_i^1, V_i^0) · ln(x_ik^1 / x_ik^0), L(a, b) = (a - b) / (ln a - ln b); "
    "segments with a zero value go to the entry/exit term (Ang 2005, LMDI-I)",
    "lmdi_delta": "LMDI-I with zeros replaced by δ = 1e-10 and the result rescaled so that "
    "the residual is exactly zero",
    "laspeyres": "effect_ik = V_i(x_ik^1, others at P0) - V_i^0: "
    "one factor changes, the others stay at P0",
    "paasche": "effect_ik = V_i^1 - V_i(x_ik^0, others at P1): "
    "one factor is undone, the others stay at P1",
    "shapley": "effect_ik = average over all orders of the marginal change of V_i when factor k "
    "moves from P0 to P1 (exact subset formula)",
    "sequential": "factors move from P0 to P1 one after another in the declared order; "
    "the effect of a factor depends on that order",
}
