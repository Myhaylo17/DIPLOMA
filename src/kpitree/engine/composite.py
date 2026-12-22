"""Additive combination of product decompositions (KB §4.1 profit level).

``Profit = Revenue - VariableCosts - FixedCosts``. Profit can be negative or change sign, so it is
never decomposed with logarithms. Each component is a non-negative product metric with its own
LMDI; the profit effect of a factor is the signed sum of its effects in the components

    dProfit_k = sum_c sign_c * dC_k,

and the entry/exit terms add the same way. Every component has zero residual, so the profit
residual is zero too. Factors with the same id in several components (``capacity``) are summed;
factors with different ids stay apart (``demand_mix`` of rented days and ``fleet_mix`` of
available days), so the waterfall shows demand structure and fleet structure separately.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from kpitree.common.errors import EngineError
from kpitree.engine.lmdi import Array, Decomposition

Sign = Literal[1, -1]


@dataclass(frozen=True)
class Component:
    """One signed term of an additive metric and its decomposition."""

    metric: str
    sign: Sign
    decomposition: Decomposition


@dataclass(frozen=True)
class CompositeDecomposition:
    """Decomposition of ``sum_c sign_c * C``.

    Attributes:
        metric: The additive metric.
        components: Signed components with their own decompositions.
        factors: Union of component factor ids in first-seen order.
        effects: Signed effect per segment and factor, shape ``(segments, factors)``.
        entry_exit: Signed entry/exit change per segment.
        v0: Signed segment values in the base period.
        v1: Signed segment values in the comparison period.
    """

    metric: str
    components: tuple[Component, ...]
    factors: tuple[str, ...]
    effects: Array
    entry_exit: Array
    v0: Array
    v1: Array

    @property
    def total_change(self) -> float:
        """Change of the additive metric."""
        return float(self.v1.sum() - self.v0.sum())

    @property
    def factor_totals(self) -> Array:
        """Effect of each factor summed over segments."""
        out: Array = self.effects.sum(axis=0)
        return out

    @property
    def residual(self) -> float:
        """Change minus factor effects and entry/exit."""
        return self.total_change - float(self.effects.sum() + self.entry_exit.sum())

    @property
    def scale(self) -> float:
        """Sum of the component scales (the magnitudes that were decomposed)."""
        return float(sum(c.decomposition.scale for c in self.components))

    @property
    def relative_residual(self) -> float:
        """``|residual| / scale`` (0 when everything is zero)."""
        return abs(self.residual) / self.scale if self.scale > 0 else 0.0


def combine(metric: str, components: Sequence[Component]) -> CompositeDecomposition:
    """Signed sum of component decompositions over the same segments.

    Raises:
        EngineError: if there are no components, or they cover different segments.
    """
    if not components:
        raise EngineError("an additive metric needs components", metric=metric)
    n = components[0].decomposition.v0.shape[0]
    if any(c.decomposition.v0.shape[0] != n for c in components):
        raise EngineError("components cover different segments", metric=metric)
    ids: list[str] = []
    for c in components:
        ids += [f for f in c.decomposition.factors if f not in ids]
    effects = np.zeros((n, len(ids)))
    entry_exit, v0, v1 = np.zeros(n), np.zeros(n), np.zeros(n)
    for c in components:
        d = c.decomposition
        for k, f in enumerate(d.factors):
            effects[:, ids.index(f)] += c.sign * d.effects[:, k]
        entry_exit += c.sign * d.entry_exit
        v0 += c.sign * d.v0
        v1 += c.sign * d.v1
    return CompositeDecomposition(
        metric=metric,
        components=tuple(components),
        factors=tuple(ids),
        effects=effects,
        entry_exit=entry_exit,
        v0=v0,
        v1=v1,
    )
