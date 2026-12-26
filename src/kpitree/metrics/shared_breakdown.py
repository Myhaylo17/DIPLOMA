"""Values of the measures behind the shared factors, per value of one dimension (A-053).

A shared factor has one value for the whole selection, so the decomposition cannot say where its
effect sits. The totals it is made of can still be read per value: for every distinct measure ``M``
that the shared factors of a metric use, ``p0 = sum M(P0)`` and ``p1 = sum M(P1)`` over the
segments of each value of one dimension. Measures are additive, so the rows add up to the total,
which is the number the factor is computed from. This describes the measure next to the effect; it
is not a split of the effect.

The measures are those the decomposition has already read; nothing is queried again.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from kpitree.metrics.decomposition import DecompositionResult
from kpitree.metrics.models import Catalog


@dataclass(frozen=True)
class Change:
    """A measure in both periods, in the unit of the measure."""

    p0: Decimal
    p1: Decimal

    @property
    def delta(self) -> Decimal:
        """``p1 - p0``."""
        return self.p1 - self.p0

    @property
    def delta_pct(self) -> Decimal | None:
        """``delta / p0`` as a fraction; ``None`` when ``p0`` is 0."""
        return self.delta / self.p0 if self.p0 else None


@dataclass(frozen=True)
class BreakdownRow:
    """The measure of one value of the dimension."""

    value: str
    label: str
    change: Change


@dataclass(frozen=True)
class SharedBreakdown:
    """One measure of the shared factors over the values of one dimension.

    Attributes:
        measure: Measure id.
        factors: Shared factors of the metric that use the measure.
        dimension: Dimension id of the rows.
        rows: Largest absolute change first, then by value.
        total: The whole selection (the sum of the rows).
    """

    measure: str
    factors: tuple[str, ...]
    dimension: str
    rows: tuple[BreakdownRow, ...]
    total: Change


def breakdown_dimension(catalog: Catalog) -> str:
    """The first organizational segment dimension of the profile, or else its first one."""
    p = catalog.profile
    return next(
        (d for d in p.segment_by if p.dimensions[d].kind == "organizational"), p.segment_by[0]
    )


def _factors_by_measure(catalog: Catalog, factors: Sequence[str]) -> dict[str, tuple[str, ...]]:
    """Measures of the shared factors among ``factors`` and who uses them.

    A factor without a denominator is a total by itself (the size of the selection), so its
    measure comes first; the others follow in factor order.
    """
    definitions = catalog.registry.factors
    shared = [f for f in factors if f in catalog.shared_factors]
    found: dict[str, list[str]] = {}
    for fid in sorted(shared, key=lambda f: definitions[f].denominator is not None):
        terms = (definitions[fid].numerator, definitions[fid].denominator)
        for measure in dict.fromkeys(t.measure for t in terms if t is not None):
            found.setdefault(measure, []).append(fid)
    return {measure: tuple(users) for measure, users in found.items()}


def _rows(
    catalog: Catalog,
    dimension: str,
    values: Sequence[str],
    base: Sequence[Decimal],
    comparison: Sequence[Decimal],
) -> tuple[BreakdownRow, ...]:
    """Sums per value; ``values`` names the value of every segment."""
    sums: dict[str, tuple[Decimal, Decimal]] = {}
    for value, v0, v1 in zip(values, base, comparison, strict=True):
        s0, s1 = sums.get(value, (Decimal(0), Decimal(0)))
        sums[value] = (s0 + v0, s1 + v1)
    names = catalog.profile.dimensions[dimension].value_labels
    rows = [BreakdownRow(v, names.get(v, v), Change(*s)) for v, s in sums.items()]
    return tuple(sorted(rows, key=lambda r: (-abs(r.change.delta), r.value)))


def shared_breakdown(catalog: Catalog, res: DecompositionResult) -> tuple[SharedBreakdown, ...]:
    """One breakdown per distinct measure of the metric's shared factors.

    Empty when the metric has no shared factor.
    """
    dimension = breakdown_dimension(catalog)
    position = res.dimensions.index(dimension)
    values = [segment[position] for segment in res.segments]
    base, comparison = res.measures
    return tuple(
        SharedBreakdown(
            measure=measure,
            factors=factors,
            dimension=dimension,
            rows=_rows(catalog, dimension, values, base[measure], comparison[measure]),
            total=Change(sum(base[measure], Decimal(0)), sum(comparison[measure], Decimal(0))),
        )
        for measure, factors in _factors_by_measure(catalog, res.result.factors).items()
    )
