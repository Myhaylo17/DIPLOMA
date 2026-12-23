"""Point-in-time versus naive valuation (KB §4.4 experiment E2, PIT audit page).

For each cell (e.g. class x month) the value is computed twice: with the version that was valid
on the business date (point in time, the truth) and with the current version (the naive join
to the latest snapshot). The distortion of the naive method is

    d = naive - pit,   d% = d / |pit|  (undefined when pit = 0),

in the unit of the value (UAH). The absolute value matters for a value that can be negative,
such as profit: ``d%`` then has the sign of ``d``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import EngineError
from kpitree.engine.factors import Values
from kpitree.engine.lmdi import Array


@dataclass(frozen=True)
class AuditComparison:
    """PIT and naive values per cell and their difference."""

    pit: Array
    naive: Array

    @property
    def difference(self) -> Array:
        """``naive - pit`` per cell."""
        out: Array = self.naive - self.pit
        return out

    @property
    def relative(self) -> Array:
        """``(naive - pit) / |pit|`` per cell; NaN where ``pit = 0``."""
        out: Array = np.full_like(self.pit, np.nan)
        np.divide(self.difference, np.abs(self.pit), out=out, where=self.pit != 0)
        return out

    @property
    def total_pit(self) -> float:
        """Sum of PIT values."""
        return float(self.pit.sum())

    @property
    def total_naive(self) -> float:
        """Sum of naive values."""
        return float(self.naive.sum())

    @property
    def total_difference(self) -> float:
        """``sum naive - sum pit``."""
        return self.total_naive - self.total_pit

    @property
    def total_relative(self) -> float | None:
        """Total difference relative to the PIT total (``None`` when that is 0)."""
        total = abs(self.total_pit)
        return self.total_difference / total if total != 0 else None

    def top(self, n: int) -> NDArray[np.intp]:
        """Indices of the ``n`` cells with the largest ``|naive - pit|`` (stable for ties)."""
        order: NDArray[np.intp] = np.argsort(-np.abs(self.difference), kind="stable")
        return order[:n]


def compare(pit: Values, naive: Values) -> AuditComparison:
    """Pair PIT and naive values cell by cell (Decimal money becomes float64 here).

    Raises:
        EngineError: if the arrays differ in shape or are not finite.
    """
    pit = np.asarray(pit, dtype=np.float64)
    naive = np.asarray(naive, dtype=np.float64)
    if pit.shape != naive.shape or pit.ndim != 1:
        raise EngineError("PIT and naive values must be 1-D with equal length")
    if not (np.all(np.isfinite(pit)) and np.all(np.isfinite(naive))):
        raise EngineError("audit values must be finite")
    return AuditComparison(pit=pit, naive=naive)
