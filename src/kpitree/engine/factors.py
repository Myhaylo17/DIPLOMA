"""Factors of a product metric as ratios of additive measures (KB §1.1, §4.1).

A factor is ``numerator / denominator`` where each term is a measure summed either within the
segment (``segment``) or over all segments of the period (``total``). For the car-rental revenue

    A = sum A_i,  U = sum R_i / sum A_i,  S_i = R_i / sum R_i,  P_i = Rev_i / R_i,
    A * U * S_i * P_i = Rev_i,

so the product telescopes to the segment measure. :func:`check_telescopes` verifies that
symbolically when a profile is loaded, :func:`factor_matrix` evaluates the factors and
:func:`decompose_product` checks that they reproduce the measure before running LMDI.

A ratio whose denominator is zero is never divided. :func:`factor_matrix` writes 0; for the
decomposition such a ratio is undefined and takes the segment's value from the other period (0 if
it is undefined there too). A segment without rentals has no ``P_i`` or ``c_i``, so only its share
``S_i = 0`` moves; a selection without any rentals has no shares ``S_i`` either, so only the total
moves (``U``, or the volume ``N``). Either way the product still equals the measure, because the
zero denominator measure is also the numerator of another factor.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import EngineError
from kpitree.engine.lmdi import (
    RESIDUAL_RTOL,
    Array,
    Decomposition,
    ZeroMode,
    decompose,
    segment_values,
)

Scope = Literal["segment", "total"]
# Measures may arrive as Decimal (money from DuckDB); they become float64 here, inside the engine.
Values = Array | Sequence[Decimal] | Sequence[float]


@dataclass(frozen=True)
class Term:
    """A measure summed within the segment or over all segments."""

    measure: str
    scope: Scope


@dataclass(frozen=True)
class FactorSpec:
    """``numerator / denominator``; a missing denominator means 1."""

    id: str
    numerator: Term
    denominator: Term | None = None


@dataclass(frozen=True)
class ProductSpec:
    """A metric whose segment value is the product of ``factors`` and equals ``measure``."""

    metric: str
    measure: str
    factors: tuple[FactorSpec, ...]

    @property
    def factor_ids(self) -> tuple[str, ...]:
        """Factor ids in declared order."""
        return tuple(f.id for f in self.factors)

    @property
    def measures(self) -> frozenset[str]:
        """Every measure the factors and the target refer to."""
        names = {self.measure}
        for f in self.factors:
            names.add(f.numerator.measure)
            if f.denominator is not None:
                names.add(f.denominator.measure)
        return frozenset(names)


def check_telescopes(spec: ProductSpec) -> None:
    """Check symbolically that ``prod_k factor_k`` reduces to ``spec.measure`` per segment.

    Every (measure, scope) term counts +1 in a numerator and -1 in a denominator; the product
    telescopes when only ``(spec.measure, segment)`` is left, with power 1.

    Raises:
        EngineError: if the factors do not telescope or factor ids repeat.
    """
    if len(set(spec.factor_ids)) != len(spec.factor_ids) or not spec.factors:
        raise EngineError("factor ids must be unique and non-empty", metric=spec.metric)
    power: Counter[tuple[str, str]] = Counter()
    for f in spec.factors:
        power[(f.numerator.measure, f.numerator.scope)] += 1
        if f.denominator is not None:
            power[(f.denominator.measure, f.denominator.scope)] -= 1
    left = {term: p for term, p in power.items() if p != 0}
    if left != {(spec.measure, "segment"): 1}:
        raise EngineError(
            "factors do not telescope to the metric's measure",
            metric=spec.metric,
            measure=spec.measure,
            left=sorted(left.items()),
        )


def _term(values: Mapping[str, Values], term: Term) -> Array:
    if term.measure not in values:
        raise EngineError("measure missing", measure=term.measure)
    v = np.asarray(values[term.measure], dtype=np.float64)
    if term.scope == "total":
        return np.full_like(v, v.sum())
    return v


def factor_matrix(spec: ProductSpec, values: Mapping[str, Values]) -> Array:
    """Factor values of one period, shape ``(segments, factors)``; ``x / 0`` is set to 0.

    Args:
        spec: The metric.
        values: Segment values of every measure in ``spec.measures`` (same segment order).

    Raises:
        EngineError: if a measure is missing, not finite, or segments differ in length.
    """
    lengths = {np.asarray(values[m], dtype=np.float64).shape for m in spec.measures if m in values}
    if len(lengths) > 1:
        raise EngineError("measures differ in length", metric=spec.metric)
    columns = []
    for f in spec.factors:
        num = _term(values, f.numerator)
        if not np.all(np.isfinite(num)):
            raise EngineError("measure is not finite", measure=f.numerator.measure)
        if f.denominator is None:
            columns.append(num)
            continue
        den = _term(values, f.denominator)
        columns.append(np.divide(num, den, out=np.zeros_like(num), where=den != 0))
    return np.stack(columns, axis=1)


def _check_reproduces(
    spec: ProductSpec, values: Mapping[str, Values], x: Array, period: str
) -> None:
    target = np.asarray(values[spec.measure], dtype=np.float64)
    got = segment_values(x)
    tolerance = RESIDUAL_RTOL * max(float(np.abs(target).sum()), 1.0)
    bad = np.flatnonzero(np.abs(got - target) > tolerance)
    if bad.size:
        i = int(bad[0])
        raise EngineError(
            "factors do not reproduce the measure (e.g. a value with a zero denominator)",
            metric=spec.metric,
            period=period,
            segment_index=i,
            measure=float(target[i]),
            product=float(got[i]),
        )


def factor_inputs(
    spec: ProductSpec, base: Mapping[str, Values], comparison: Mapping[str, Values]
) -> tuple[Array, Array]:
    """Factor matrices ``(x0, x1)`` of two periods, ready for any decomposition method.

    ``x[i, k]`` is factor ``k`` of segment ``i`` with ``prod_k x[i, k] = V_i`` (the factors
    telescope, checked here). A ratio with a zero denominator is undefined, not
    zero: it takes the other period's value (see :func:`_fill_undefined`). All methods
    (LMDI, Laspeyres, Paasche, Shapley, sequential) are fed the same matrices, so their
    effects are comparable.

    Raises:
        EngineError: if the factors do not telescope or do not reproduce the measure, or the
            periods list different segments.
    """
    check_telescopes(spec)
    x0, x1 = factor_matrix(spec, base), factor_matrix(spec, comparison)
    if x0.shape != x1.shape:
        raise EngineError("periods list different segments", metric=spec.metric)
    _check_reproduces(spec, base, x0, "base")
    _check_reproduces(spec, comparison, x1, "comparison")
    return _fill_undefined(spec, base, comparison, x0, x1)


def decompose_product(
    spec: ProductSpec,
    base: Mapping[str, Values],
    comparison: Mapping[str, Values],
    mode: ZeroMode = "entry_exit",
) -> Decomposition:
    """LMDI-I of one product metric from the segment measures of two periods.

    Both periods must list the same segments in the same order (zeros for a segment that is
    absent in a period).

    Raises:
        EngineError: if the factors do not telescope or do not reproduce the measure.
    """
    x0, x1 = factor_inputs(spec, base, comparison)
    return decompose(x0, x1, spec.factor_ids, mode)


def undefined(spec: ProductSpec, values: Mapping[str, Values]) -> NDArray[np.bool_]:
    """Cells whose ratio has a zero denominator.

    ``P_i`` where the segment sold nothing (``R_i = 0``), ``S_i`` of every segment where the whole
    selection sold nothing (``sum R_i = 0``).
    """
    columns = []
    for f in spec.factors:
        if f.denominator is None:
            columns.append(np.zeros(len(np.asarray(values[f.numerator.measure])), dtype=bool))
        else:
            columns.append(_term(values, f.denominator) == 0)
    return np.stack(columns, axis=1)


def _fill_undefined(
    spec: ProductSpec,
    base: Mapping[str, Values],
    comparison: Mapping[str, Values],
    x0: Array,
    x1: Array,
) -> tuple[Array, Array]:
    """Give an undefined ratio the segment's value from the other period (0 if undefined there).

    ``P_i = Rev_i / R_i`` of a segment without rentals is undefined, not zero. Writing 0 would make
    the delta mode substitute delta for it and attribute part of an entering segment's revenue to
    price. With the other period's price the factor does not move, so the change goes to the
    factor that did (``S_i``). The same holds for ``S_i`` in a period without any rentals: a share
    of nothing is undefined, and the change belongs to the total. The product is unchanged:
    the factors telescope, so the zero denominator measure is also the numerator of another
    factor, which is 0.
    """
    u0, u1 = undefined(spec, base), undefined(spec, comparison)
    y0 = np.where(u0, np.where(u1, 0.0, x1), x0)
    y1 = np.where(u1, np.where(u0, 0.0, x0), x1)
    return y0, y1


def by_id(specs: Sequence[FactorSpec]) -> dict[str, FactorSpec]:
    """Index factor specs by id."""
    return {f.id: f for f in specs}
