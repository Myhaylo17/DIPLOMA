"""Index decompositions LMDI is compared with (KB §4.2, experiment E3).

For ``V = sum_i prod_k x_{i,k}`` between periods 0 and T:

* Laspeyres: ``dV_k = sum_i (V_i with x_k at T, others at 0) - V_i^0``. Leaves the interaction
  terms as a residual.
* Paasche: ``dV_k = sum_i V_i^T - (V_i with x_k at 0, others at T)``. Residual of the other sign.
* Sequential substitution (chain): factors are switched from 0 to T one at a time in a given
  order; exact, but each effect depends on the order (path dependence).
* Shapley (Shapley 1953; Sun 1998 "complete decomposition"): the mean of the sequential effects
  over all ``n!`` orders, computed exactly by the subset formula
  ``dV_k = sum_{S subset N-{k}} |S|! (n-|S|-1)! / n! [V(S + k) - V(S)]``, where ``V(S)`` takes
  the factors in ``S`` at T and the rest at 0. Exact and order-free; cost ``O(2^n n)``.

All methods accept zeros. Effects are in the unit of ``V``.
"""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from kpitree.common.errors import EngineError
from kpitree.engine.lmdi import Array, decompose, segment_values

Method = Literal["lmdi", "lmdi_delta", "laspeyres", "paasche", "shapley", "sequential"]
METHODS: tuple[Method, ...] = (
    "lmdi",
    "lmdi_delta",
    "laspeyres",
    "paasche",
    "shapley",
    "sequential",
)
# 2^12 subsets per segment is still instant; more factors than that is not a KPI tree.
MAX_SHAPLEY_FACTORS = 12


@dataclass(frozen=True)
class MethodResult:
    """Effects of one method.

    Attributes:
        method: Method name.
        factors: Factor ids in column order.
        v0: Segment values in the base period.
        v1: Segment values in the comparison period.
        effects: Effect per segment and factor, shape ``(segments, factors)``.
        entry_exit: Change not attributed to factors per segment (LMDI only, else zeros).
    """

    method: Method
    factors: tuple[str, ...]
    v0: Array
    v1: Array
    effects: Array
    entry_exit: Array

    @property
    def total_change(self) -> float:
        """``sum_i V_i^T - V_i^0``."""
        return float(self.v1.sum() - self.v0.sum())

    @property
    def residual(self) -> float:
        """Change left unexplained by factor effects and the entry/exit term."""
        return self.total_change - float(self.effects.sum() + self.entry_exit.sum())

    @property
    def scale(self) -> float:
        """``sum_i |V_i^0| + |V_i^T|``."""
        return float(np.abs(self.v0).sum() + np.abs(self.v1).sum())

    @property
    def relative_residual(self) -> float:
        """``|residual| / scale`` (0 when everything is zero)."""
        return abs(self.residual) / self.scale if self.scale > 0 else 0.0


def _inputs(x0: Array, x1: Array, factors: Sequence[str]) -> tuple[Array, Array]:
    x0 = np.asarray(x0, dtype=np.float64)
    x1 = np.asarray(x1, dtype=np.float64)
    if x0.ndim != 2 or x0.shape != x1.shape or x0.shape[1] != len(factors) or not factors:
        raise EngineError("factor matrices must be 2-D, equal and match the factor ids")
    if not (np.all(np.isfinite(x0)) and np.all(np.isfinite(x1))):
        raise EngineError("factor values must be finite")
    return x0, x1


def _result(
    method: Method, factors: Sequence[str], x0: Array, x1: Array, effects: Array
) -> MethodResult:
    return MethodResult(
        method=method,
        factors=tuple(factors),
        v0=segment_values(x0),
        v1=segment_values(x1),
        effects=effects,
        entry_exit=np.zeros(x0.shape[0]),
    )


def _mixed(x0: Array, x1: Array, at_t: Sequence[bool]) -> Array:
    """Segment values with factor ``k`` taken from period T where ``at_t[k]``, else from 0."""
    return segment_values(np.where(np.asarray(at_t)[None, :], x1, x0))


def laspeyres(x0: Array, x1: Array, factors: Sequence[str]) -> MethodResult:
    """Laspeyres effects ``V(x_k^T, x_{-k}^0) - V^0`` per segment (has a residual)."""
    x0, x1 = _inputs(x0, x1, factors)
    n = x0.shape[1]
    v0 = segment_values(x0)
    effects = np.stack([_mixed(x0, x1, [j == k for j in range(n)]) - v0 for k in range(n)], axis=1)
    return _result("laspeyres", factors, x0, x1, effects)


def paasche(x0: Array, x1: Array, factors: Sequence[str]) -> MethodResult:
    """Paasche effects ``V^T - V(x_k^0, x_{-k}^T)`` per segment (has a residual)."""
    x0, x1 = _inputs(x0, x1, factors)
    n = x0.shape[1]
    v1 = segment_values(x1)
    effects = np.stack([v1 - _mixed(x0, x1, [j != k for j in range(n)]) for k in range(n)], axis=1)
    return _result("paasche", factors, x0, x1, effects)


def sequential(
    x0: Array, x1: Array, factors: Sequence[str], *, order: Sequence[int]
) -> MethodResult:
    """Chain substitution: switch factors to period T in ``order``; exact, path-dependent.

    Raises:
        EngineError: if ``order`` is not a permutation of the factor columns.
    """
    x0, x1 = _inputs(x0, x1, factors)
    n = x0.shape[1]
    if sorted(order) != list(range(n)):
        raise EngineError("order must be a permutation of the factor columns", order=tuple(order))
    at_t = [False] * n
    effects = np.zeros_like(x0)
    before = segment_values(x0)
    for k in order:
        at_t[k] = True
        after = _mixed(x0, x1, at_t)
        effects[:, k] = after - before
        before = after
    return _result("sequential", factors, x0, x1, effects)


def shapley(x0: Array, x1: Array, factors: Sequence[str]) -> MethodResult:
    """Exact Shapley effects by the subset formula (see the module docstring).

    Raises:
        EngineError: with more than ``MAX_SHAPLEY_FACTORS`` factors.
    """
    x0, x1 = _inputs(x0, x1, factors)
    n = x0.shape[1]
    if n > MAX_SHAPLEY_FACTORS:
        raise EngineError("too many factors for exact Shapley", factors=n)
    values = {
        mask: _mixed(x0, x1, [bool(mask >> j & 1) for j in range(n)]) for mask in range(1 << n)
    }
    effects = np.zeros_like(x0)
    for k in range(n):
        for mask in range(1 << n):
            if mask >> k & 1:
                continue
            size = mask.bit_count()
            weight = math.factorial(size) * math.factorial(n - size - 1) / math.factorial(n)
            effects[:, k] += weight * (values[mask | 1 << k] - values[mask])
    return _result("shapley", factors, x0, x1, effects)


def run(method: Method, x0: Array, x1: Array, factors: Sequence[str]) -> MethodResult:
    """Run one method by name (``sequential`` uses the declared factor order)."""
    if method in ("lmdi", "lmdi_delta"):
        d = decompose(x0, x1, factors, "entry_exit" if method == "lmdi" else "delta")
        return MethodResult(method, d.factors, d.v0, d.v1, d.effects, d.entry_exit)
    if method == "sequential":
        return sequential(x0, x1, factors, order=range(len(factors)))
    funcs: dict[str, Callable[[Array, Array, Sequence[str]], MethodResult]] = {
        "laspeyres": laspeyres,
        "paasche": paasche,
        "shapley": shapley,
    }
    if method not in funcs:
        raise EngineError("unknown method", method=method)
    return funcs[method](x0, x1, factors)


def order_spread(x0: Array, x1: Array, factors: Sequence[str], method: Method) -> float:
    """Largest change of any effect over all orders of the factor columns, relative to scale.

    Each permutation of the columns is decomposed and its effects mapped back to the original
    columns; the result is ``max |effect - effect under the declared order| / scale``. Zero (up
    to rounding) for order-free methods, positive for path-dependent ones. Four factors give 24
    orders (KB §4.2).
    """
    x0, x1 = _inputs(x0, x1, factors)
    ref = run(method, x0, x1, factors)
    if ref.scale == 0:
        return 0.0
    worst = 0.0
    for order in itertools.permutations(range(x0.shape[1])):
        cols = list(order)
        got = run(method, x0[:, cols], x1[:, cols], [factors[k] for k in cols])
        back = np.empty_like(got.effects)
        back[:, cols] = got.effects
        worst = max(worst, float(np.abs(back - ref.effects).max()))
    return worst / ref.scale


def timed(
    method: Method, x0: Array, x1: Array, factors: Sequence[str]
) -> tuple[MethodResult, float]:
    """Result of ``method`` and its wall time in seconds (``time.perf_counter``)."""
    start = time.perf_counter()
    out = run(method, x0, x1, factors)
    return out, time.perf_counter() - start
