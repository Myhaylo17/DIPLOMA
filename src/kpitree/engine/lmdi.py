"""Additive LMDI-I decomposition of a segment-summed product of factors.

The value of segment ``i`` in a period is ``V_i = prod_k x_{i,k}`` and the aggregate is
``V = sum_i V_i``. LMDI-I (Ang 2005, "The LMDI approach to decomposition analysis: a practical
guide", Energy Policy 33) attributes the change ``dV = V^T - V^0`` to factor ``k`` as

    dV_k = sum_i L(V_i^T, V_i^0) * ln(x_{i,k}^T / x_{i,k}^0),
    L(a, b) = (a - b) / (ln a - ln b),  L(a, a) = a,

which is exact: ``sum_k dV_k = dV`` (zero residual) and independent of the order of factors.

Logarithms need every factor to keep a non-zero value of the same sign in both periods. Two
modes handle segments that do not (KB §4.2):

* ``entry_exit`` (default): such a segment (it appears, disappears or a factor changes sign) is
  not decomposed; its whole change ``V_i^T - V_i^0`` is reported in ``entry_exit``.
* ``delta``: zeros are replaced by ``DELTA = 1e-10`` and the segment is decomposed with the
  substituted values (Ang & Liu 2007). The substitution moves ``V_i`` by ``O(delta)``, so the
  segment's effects are then scaled by ``dV_i / dV_i'`` (actual over substituted change; the
  factor differs from 1 by ``O(delta)``) and add up to the actual change exactly. As
  ``delta -> 0`` the unscaled effects converge to the same split, so the scaling only removes
  the substitution error. A sign change cannot be handled by a substitution and goes to
  ``entry_exit``, as does a segment whose substituted change has the wrong sign (``|V_i|``
  below ``O(delta)``).

Negative values are allowed when a factor keeps its sign: for ``a, b`` of the same sign the log
mean generalises to ``(a - b) / (ln|a| - ln|b|)``, which keeps the identity exact.

Units: every effect is in the unit of ``V`` (e.g. UAH for revenue).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import EngineError

Array = NDArray[np.float64]
ZeroMode = Literal["entry_exit", "delta"]
ZERO_MODES: tuple[ZeroMode, ...] = ("entry_exit", "delta")
DELTA = 1e-10
# Residual tolerance relative to sum_i |V_i^0| + |V_i^T| (KB §4.4, E3 target). float64 rounding of
# a product of a few factors and one logarithm stays near 1e-15; 1e-9 leaves room for sums over
# many segments and money in the billions.
RESIDUAL_RTOL = 1e-9
# Below this |b/a - 1| the closed form of the log mean loses digits; a Taylor series is exact
# to float64 there (the next term is 19 x^4 / 720 < 3e-18).
_SERIES_BELOW = 1e-4


def log_mean(a: Array, b: Array) -> Array:
    """Logarithmic mean ``L(a, b)`` of arrays whose elements are non-zero with equal signs.

    ``L(a, b) = (a - b) / (ln|a| - ln|b|)`` and ``L(a, a) = a``; for ``b = a (1 + x)``,
    ``L = a x / ln(1 + x)``. It is evaluated as ``(b - a) / (ln|b| - ln|a|)`` for ``|x| > 0.5``,
    as ``a x / log1p(x)`` for ``1e-4 <= |x| <= 0.5`` (where ``x = b/a - 1`` is exact) and with the
    series ``a (1 + x/2 - x^2/12 + x^3/24)`` for ``|x| < 1e-4``.

    Raises:
        EngineError: if a pair contains a zero or has different signs.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if np.any(a * b <= 0) or not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
        raise EngineError("log mean needs finite non-zero values of equal sign")
    with np.errstate(over="ignore", under="ignore"):
        x = b / a - 1.0  # exact for 0.5 <= b/a <= 2 (Sterbenz), where log1p keeps every digit
    small = np.abs(x) < _SERIES_BELOW
    mid = (np.abs(x) <= 0.5) & ~small
    far = np.abs(x) > 0.5
    out: Array = np.empty_like(a)
    xs = x[small]
    out[small] = a[small] * (1.0 + xs / 2.0 - xs**2 / 12.0 + xs**3 / 24.0)
    out[mid] = a[mid] * x[mid] / np.log1p(x[mid])
    # far apart: from the logarithms of each value, which cannot over- or underflow
    out[far] = (b[far] - a[far]) / (np.log(np.abs(b[far])) - np.log(np.abs(a[far])))
    return out


def _log_ratio(a: Array, b: Array) -> Array:
    """``ln(a / b)`` for same-sign values: from the ratio (best near 1) unless it over- or
    underflows, then as ``ln|a| - ln|b|``."""
    with np.errstate(over="ignore", under="ignore"):
        q = a / b
    tiny = np.finfo(np.float64).tiny
    usable = np.isfinite(q) & (q >= tiny)
    direct = np.log(np.where(usable, q, 1.0))
    split = np.log(np.abs(a)) - np.log(np.abs(b))
    out: Array = np.where(usable, direct, split)
    return out


@dataclass(frozen=True)
class Decomposition:
    """Result of :func:`decompose` for one metric.

    Attributes:
        factors: Factor ids, in the column order of ``effects``.
        mode: Zero mode used.
        v0: Segment values in the base period (from the inputs, not substituted).
        v1: Segment values in the comparison period.
        effects: Effect of factor ``k`` in segment ``i``, shape ``(segments, factors)``.
        entry_exit: Change of segments that were not decomposed, shape ``(segments,)``.
        decomposed: Whether segment ``i`` was decomposed by factors.
    """

    factors: tuple[str, ...]
    mode: ZeroMode
    v0: Array
    v1: Array
    effects: Array
    entry_exit: Array
    decomposed: NDArray[np.bool_]

    @property
    def total_change(self) -> float:
        """``sum_i V_i^T - sum_i V_i^0``."""
        return float(self.v1.sum() - self.v0.sum())

    @property
    def factor_totals(self) -> Array:
        """Effect of each factor summed over segments."""
        out: Array = self.effects.sum(axis=0)
        return out

    @property
    def explained(self) -> float:
        """Sum of all factor effects and the entry/exit term."""
        return float(self.effects.sum() + self.entry_exit.sum())

    @property
    def residual(self) -> float:
        """``dV`` minus the explained change (zero up to float64 rounding in ``entry_exit``)."""
        return self.total_change - self.explained

    @property
    def scale(self) -> float:
        """``sum_i |V_i^0| + |V_i^T|``: the magnitude residuals are measured against."""
        return float(np.abs(self.v0).sum() + np.abs(self.v1).sum())

    @property
    def relative_residual(self) -> float:
        """``|residual| / scale`` (0 when everything is zero)."""
        return abs(self.residual) / self.scale if self.scale > 0 else 0.0


def segment_values(x: Array) -> Array:
    """``V_i = prod_k x_{i,k}`` for a ``(segments, factors)`` matrix."""
    out: Array = np.prod(x, axis=1)
    return out


def _check(x0: Array, x1: Array, factors: Sequence[str]) -> tuple[Array, Array]:
    x0 = np.asarray(x0, dtype=np.float64)
    x1 = np.asarray(x1, dtype=np.float64)
    if x0.ndim != 2 or x0.shape != x1.shape:
        raise EngineError(
            "factor matrices must be 2-D with equal shapes", shapes=(x0.shape, x1.shape)
        )
    if x0.shape[1] != len(factors) or len(set(factors)) != len(factors) or not factors:
        raise EngineError("one unique factor id per column is required", factors=tuple(factors))
    if not (np.all(np.isfinite(x0)) and np.all(np.isfinite(x1))):
        raise EngineError("factor values must be finite")
    return x0, x1


def decompose(
    x0: Array, x1: Array, factors: Sequence[str], mode: ZeroMode = "entry_exit"
) -> Decomposition:
    """LMDI-I decomposition of ``sum_i prod_k x_{i,k}`` between two periods.

    Args:
        x0: Factor values in the base period, shape ``(segments, factors)``.
        x1: Factor values in the comparison period, same shape and segment order.
        factors: Factor ids for the columns.
        mode: ``entry_exit`` or ``delta`` (see the module docstring).

    Returns:
        Effects per segment and factor, the entry/exit term and the segment values.

    Raises:
        EngineError: on malformed input or an unknown mode.
    """
    if mode not in ZERO_MODES:
        raise EngineError("unknown zero mode", mode=mode)
    x0, x1 = _check(x0, x1, factors)
    v0, v1 = segment_values(x0), segment_values(x1)
    if mode == "delta":
        y0 = np.where(x0 == 0.0, DELTA, x0)
        y1 = np.where(x1 == 0.0, DELTA, x1)
    else:
        y0, y1 = x0, x1
    both_zero = (v0 == 0.0) & (v1 == 0.0)
    same_sign = np.all(y0 * y1 > 0.0, axis=1)
    ok = same_sign & ~both_zero
    effects = np.zeros_like(x0)
    if ok.any():
        w0, w1 = segment_values(y0[ok]), segment_values(y1[ok])
        weight = log_mean(w1, w0)
        effects[ok] = weight[:, None] * _log_ratio(y1[ok], y0[ok])
    if mode == "delta":
        substituted = np.any(x0 != y0, axis=1) | np.any(x1 != y1, axis=1)
        change = v1 - v0
        change_sub = segment_values(y1) - segment_values(y0)
        scalable = ok & substituted & (change_sub != 0.0) & (np.sign(change_sub) == np.sign(change))
        scale = np.divide(change, change_sub, out=np.ones_like(change), where=scalable)
        effects *= scale[:, None]
        ok = ok & (~substituted | scalable)
        effects[~ok] = 0.0
    entry_exit = np.where(ok | both_zero, 0.0, v1 - v0)
    return Decomposition(
        factors=tuple(factors),
        mode=mode,
        v0=v0,
        v1=v1,
        effects=effects,
        entry_exit=entry_exit,
        decomposed=ok,
    )
