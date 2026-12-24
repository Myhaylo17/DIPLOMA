"""Change drivers: which factor moved a metric most, and in which part of the business (F2).

A ranking over a finished decomposition, without a new query. For a factor ``f`` and a dimension
``d`` the effect of a value ``v`` is

    E(v, f) = Σ effect[s, f] over the segments s with s[d] = v.

LMDI is additive over segments, so ``Σ_v E(v, f)`` equals the factor total. Values are ranked by
``|E|`` (ties by value) and their shares use the gross movement ``Σ_v |E(v, f)|``, which stays
defined when rises and falls offset each other and the total is near zero.

The ranking is an accounting split of the change, not evidence of a cause.

A factor with one value for the whole selection (capacity, utilization, volume) gets no ranking of
values: its effect in a segment only follows the size of the segment (A-053).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from kpitree.metrics.decomposition import DecompositionResult

TOP_VALUES = 3
# Effects below this share of the decomposed magnitude are float64 rounding (it stays near 1e-15).
# The residual tolerance (1e-9) would be too coarse here: it hides cents, and the values of a group
# would no longer add up to the factor.
NOISE_RTOL = 1e-12
ENTRY_EXIT = "entry_exit"


@dataclass(frozen=True)
class DriverValue:
    """One value of a dimension: its effect and its share of the gross movement."""

    value: str
    effect: float
    share: float


@dataclass(frozen=True)
class DriverGroup:
    """All values of one dimension that moved a factor, largest first.

    Attributes:
        dimension: Dimension id.
        values: Ranked values with a non-zero effect.
        rises: Sum of the positive effects.
        falls: Sum of the negative effects (zero or negative).
    """

    dimension: str
    values: tuple[DriverValue, ...]
    rises: float
    falls: float

    @property
    def top(self) -> tuple[DriverValue, ...]:
        """The largest :data:`TOP_VALUES` values."""
        return self.values[:TOP_VALUES]

    @property
    def other(self) -> float | None:
        """Net effect of the values after the top ones (``None`` when there are none)."""
        rest = self.values[TOP_VALUES:]
        return sum(v.effect for v in rest) if rest else None


@dataclass(frozen=True)
class Driver:
    """A factor (or the entry/exit term) with its total effect and its ranked groups.

    ``shared``: the factor has one value for the whole selection, so there are no groups.
    """

    id: str
    effect: float
    groups: tuple[DriverGroup, ...]
    shared: bool = False


def rank_values(effects: Mapping[str, float], dimension: str, tolerance: float) -> DriverGroup:
    """Rank the values of one dimension; effects up to ``tolerance`` are float noise."""
    moved = {v: e for v, e in effects.items() if abs(e) > tolerance}
    gross = sum(abs(e) for e in moved.values())
    ranked = sorted(moved.items(), key=lambda item: (-abs(item[1]), item[0]))
    return DriverGroup(
        dimension=dimension,
        values=tuple(DriverValue(v, e, abs(e) / gross) for v, e in ranked),
        rises=sum(e for e in moved.values() if e > 0),
        falls=sum(e for e in moved.values() if e < 0),
    )


def rank_drivers(res: DecompositionResult, shared: Collection[str]) -> tuple[Driver, ...]:
    """Factors by the absolute size of their total effect, the entry/exit term last.

    ``shared`` names the factors that must not be ranked by value (``Catalog.shared_factors``).

    A factor that moved nothing is left out. A dimension with one value in the selection has
    nothing to rank and gives no group.
    """
    r = res.result
    tolerance = NOISE_RTOL * r.scale
    tables = {d: res.by_dimension(d) for d in res.dimensions}
    totals = dict(zip(r.factors, (float(t) for t in r.factor_totals), strict=True))
    order = sorted(totals, key=lambda f: (-abs(totals[f]), r.factors.index(f)))
    totals[ENTRY_EXIT] = float(r.entry_exit.sum())
    out = []
    for fid in (*order, ENTRY_EXIT):
        ranked = {
            d: rank_values({v: row[fid] for v, row in table.items()}, d, tolerance)
            for d, table in tables.items()
        }
        if abs(totals[fid]) <= tolerance and not any(g.values for g in ranked.values()):
            continue
        one_value = fid in shared
        groups = tuple(
            g for d, g in ranked.items() if len(tables[d]) > 1 and g.values and not one_value
        )
        out.append(Driver(fid, totals[fid], groups, one_value))
    return tuple(out)
