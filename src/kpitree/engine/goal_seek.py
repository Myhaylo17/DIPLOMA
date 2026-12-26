"""Goal seek: the value of one lever that gives a wanted change of revenue (KB §4.3, ADR-0024).

The other levers stay in force. The change is the point estimate of
:func:`kpitree.engine.whatif.point_delta` against the baseline, in money.

With ``y = 1 + v`` for the value ``v`` of the lever, one segment-month of the scenario earns

    rev(y) = min(D y^a, C y^b) * P y^c

``D`` is its demand and ``C = max(u_cap, R0 / A0) A1`` the most days that can be rented, both with
the lever at 0 (days); ``P`` is its price with the lever at 0 (money per day). The lever decides
the exponents: price ``(a, b, c) = (eps, 0, 1)``, demand ``(1, 0, 0)``, capacity ``(0, 1, 0)``.
A cell changes between "free" and "capped" at most once, at ``ln y = ln(C / D) / (a - b)``.

Why the search always ends with the right answer. Between two such points the revenue is
``F(t) = sum_j w_j e^(k_j t)`` with ``t = ln y`` and weights ``w_j >= 0`` (revenue is never
negative), so ``F'' = sum_j w_j k_j^2 e^(k_j t) >= 0``: ``F`` is convex and has at most one turning
point, the only zero of the non-decreasing ``F'``. Cutting at the cap points and at the turning
points leaves finitely many pieces, and ``F`` is continuous and monotone on each. So the smallest
and the largest change lie at ends of pieces, a target between the values of two ends is reached
inside the piece, and bisection halves its interval until two neighbouring floats remain. For
demand and capacity every exponent is >= 0: the revenue never falls and nothing turns.

The curve ``F`` only finds the pieces. Every value that is returned has been evaluated with
``point_delta``. Nothing is random.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import EngineError
from kpitree.engine.whatif import (
    Array,
    Baseline,
    LeverGrid,
    Levers,
    Model,
    point_delta,
    scenario_volume,
)

Kind = Literal["price", "capacity", "demand"]
KINDS: tuple[Kind, ...] = ("price", "capacity", "demand")
# Share of (baseline revenue + largest reachable change) by which a solution may miss the target.
# Sums of float64 products stay near 1e-15 of that; see `GoalSeek.tolerance`.
REVENUE_RTOL = 1e-12
# A cell counts as cut by the cap when its demand is above the rented days by more than rounding.
_CUT_RTOL = 1e-9
_HALVINGS = 200  # far more than the ~60 that separate two neighbouring floats


@dataclass(frozen=True)
class Search:
    """The lever that is searched.

    Attributes:
        kind: What the lever moves.
        mask: Segments it applies to, shape (segments,).
        low: Smallest value allowed (fraction, > -1).
        high: Largest value allowed (fraction, > ``low``).
    """

    kind: Kind
    mask: NDArray[np.bool_]
    low: float
    high: float


@dataclass(frozen=True)
class Reach:
    """An end of the reachable range: a lever value (fraction) and its revenue change (money)."""

    value: float
    change: float


@dataclass(frozen=True)
class GoalSeek:
    """Result of :func:`goal_seek`.

    Attributes:
        value: The solution with the smallest absolute value (fraction), the positive one on a
            tie; ``None`` when no value inside the bounds reaches the target.
        achieved: ``point_delta`` at ``value`` (money).
        lowest: Smallest revenue change inside the bounds and the value nearest to 0 that has it.
        highest: Largest revenue change inside the bounds, in the same way.
        tolerance: ``1e-12 x (baseline revenue + largest absolute change)`` (money): the most by
            which ``achieved`` misses the target.
    """

    value: float | None
    achieved: float | None
    lowest: Reach
    highest: Reach
    tolerance: float

    @property
    def moves(self) -> bool:
        """The lever changes the revenue somewhere inside its bounds."""
        return self.highest.change - self.lowest.change > self.tolerance


def with_value(levers: Levers, search: Search, value: float) -> Levers:
    """``levers`` with the searched lever at ``value`` on top, on the segments of the mask.

    Levers of one kind combine as ``1 + x = (1 + x_others) (1 + value)`` (ADR-0016).
    """
    others: Array = getattr(levers, search.kind)
    combined = np.where(search.mask, (1 + others) * (1 + value) - 1, others)
    return replace(levers, **{search.kind: combined})


def _elasticity(base: Baseline, model: Model, use_elasticity: bool) -> Array:
    out: Array = model.elasticity[base.group]
    return out if use_elasticity else np.zeros_like(out)


@dataclass(frozen=True)
class _Curve:
    """Revenue of the moving cells over ``t = ln(1 + v)``: on piece ``i``, between
    ``nodes[i]`` and ``nodes[i + 1]``, it is ``sum_j weights[i, j] e^(exponents[j] t)``."""

    nodes: Array
    weights: Array
    exponents: Array

    def value(self, piece: NDArray[np.intp], t: Array) -> Array:
        """``F(t)`` on the given pieces (money)."""
        out: Array = (self.weights[piece] * np.exp(self.exponents * t[:, None])).sum(axis=1)
        return out

    def slope(self, piece: NDArray[np.intp], t: Array) -> Array:
        """``dF / dt`` on the given pieces (money)."""
        terms = self.weights[piece] * self.exponents * np.exp(self.exponents * t[:, None])
        out: Array = terms.sum(axis=1)
        return out


def _curve(base: Baseline, levers: Levers, model: Model, search: Search, eps: Array) -> _Curve:
    """Cut the range of the lever at 0 and at the points where a cell reaches or leaves its cap."""
    a1, demand = (v[0] for v in scenario_volume(base, LeverGrid.of(levers), eps[None], None))
    price = base.price * (1 + levers.price)[:, None]
    cells = search.mask[:, None] & (demand > 0) & (price > 0)
    d, p = demand[cells], price[cells]
    if model.u_cap is None:
        room, cap = np.full_like(d, np.inf), np.zeros_like(d)  # never capped
    else:
        cap = (np.maximum(model.u_cap, base.cap_utilization) * a1)[cells]
        room = np.log(cap) - np.log(d)  # ln(C / D)
    a = {
        "price": np.broadcast_to(eps[:, None], demand.shape)[cells],
        "demand": np.ones_like(d),
        "capacity": np.zeros_like(d),
    }[search.kind]
    b, c = float(search.kind == "capacity"), float(search.kind == "price")

    start, end = float(np.log1p(search.low)), float(np.log1p(search.high))
    gap = a - b
    with np.errstate(over="ignore"):
        switch = np.divide(room, gap, out=np.full_like(d, -np.inf), where=gap != 0)
    inside = switch[(switch > start) & (switch < end)]
    zero = [0.0] if start < 0 < end else []
    nodes = np.unique(np.concatenate([[start, end], zero, inside]))
    n = nodes.size - 1
    first = np.searchsorted(nodes, np.clip(switch, start, end))  # first piece after the switch

    free = np.stack([d * p, a + c])
    full = np.stack([cap * p, np.full_like(d, b + c)])
    # a cell with gap < 0 becomes free when y grows, one with gap > 0 becomes capped
    after = np.where((gap < 0) | ((gap == 0) & (room >= 0)), free, full)
    before = np.where(gap < 0, full, free)
    exponents, column = np.unique(np.concatenate([before[1], after[1]]), return_inverse=True)
    left, right = np.zeros((n + 1, exponents.size)), np.zeros((n + 1, exponents.size))
    np.add.at(left, (first, column[: d.size]), before[0])
    np.add.at(right, (first, column[d.size :]), after[0])
    # sums of non-negative numbers only: no digits are lost
    weights = np.cumsum(left[::-1], axis=0)[::-1][1:] + np.cumsum(right, axis=0)[:-1]
    return _Curve(nodes, weights, exponents)


def _monotone_pieces(curve: _Curve) -> tuple[Array, Array]:
    """Ends of the monotone pieces, ascending in ``t``, and the revenue ``F`` at each end."""
    pieces = np.arange(curve.nodes.size - 1)
    lo, hi = curve.nodes[:-1], curve.nodes[1:]
    turning = pieces[(curve.slope(pieces, lo) < 0) & (curve.slope(pieces, hi) > 0)]
    lo, hi = lo[turning], hi[turning]
    for _ in range(_HALVINGS if turning.size else 0):
        mid = (lo + hi) / 2
        if np.all((mid <= lo) | (mid >= hi)):
            break
        falls = curve.slope(turning, mid) < 0
        lo, hi = np.where(falls, mid, lo), np.where(falls, hi, mid)
    t = np.concatenate([curve.nodes, hi])
    piece = np.concatenate([pieces, pieces[-1:], turning])
    order = np.argsort(t, kind="stable")
    return t[order], curve.value(piece[order], t[order])


def _values(t: Array, search: Search) -> Array:
    """``v = e^t - 1`` inside the bounds; both bounds come out exactly."""
    v = np.clip(np.expm1(t), search.low, search.high)
    v[0], v[-1] = search.low, search.high
    return v


def _sides(v: Array) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Pieces as ``(near end, far end)`` going away from 0: upwards and downwards."""
    n = v.size - 1
    up = [(i, i + 1) for i in range(n) if v[i] >= 0]
    down = [(i + 1, i) for i in reversed(range(n)) if v[i + 1] <= 0]
    return up, down


def _bisect(
    gap: Callable[[float], float], near: float, far: float, tolerance: float
) -> float | None:
    """Zero of a function that is monotone between ``near`` and ``far``, preferring ``near``."""
    g_near, g_far = gap(near), gap(far)
    if abs(g_near) <= tolerance:
        return near
    if (g_near < 0) == (g_far < 0):
        return far if abs(g_far) <= tolerance else None
    for _ in range(_HALVINGS):
        mid = (near + far) / 2
        if mid in (near, far):
            break
        g = gap(mid)
        if (g < 0) == (g_near < 0):
            near, g_near = mid, g
        else:
            far, g_far = mid, g
    best, miss = (near, g_near) if abs(g_near) < abs(g_far) else (far, g_far)
    return best if abs(miss) <= tolerance else None


def nearest_to_zero(values: Iterable[float]) -> float | None:
    """The value with the smallest absolute value, the positive one on a tie."""
    return min(values, key=lambda x: (abs(x), x < 0), default=None)


def _check(base: Baseline, search: Search, target: float) -> None:
    if search.kind not in KINDS:
        raise EngineError("this lever does not move revenue", kind=search.kind)
    if search.mask.shape != base.group.shape:
        raise EngineError("the mask must have one value per segment")
    if not -1 < search.low < search.high < np.inf:
        raise EngineError("the bounds must satisfy -1 < low < high", low=search.low)
    if not np.isfinite(target):
        raise EngineError("the target must be finite")
    if np.any(base.revenue < 0):
        raise EngineError("goal seek needs a baseline without negative revenue")


def goal_seek(
    base: Baseline,
    levers: Levers,
    model: Model,
    search: Search,
    target: float,
    *,
    use_elasticity: bool = True,
) -> GoalSeek:
    """Value of one lever whose revenue change ``point_delta`` equals ``target`` (module doc).

    Args:
        base: Baseline (days and money); its costs are not used.
        levers: The levers in force, with the searched one at 0.
        model: Elasticities and the utilisation cap.
        search: The lever, its segments and its bounds.
        target: Wanted change of revenue against the baseline (money).
        use_elasticity: As in ``point_delta``.

    Returns:
        The solution nearest to 0, or none, and the reachable range.

    Raises:
        EngineError: for a lever that does not move revenue, bad bounds, a target that is not
            finite, negative baseline revenue (the curve is then not convex) or shapes that do
            not match.
    """
    _check(base, search, target)
    plain = Baseline(base.group, base.available, base.rented, base.revenue)

    def change(value: float) -> float:
        moved = with_value(levers, search, value)
        return point_delta(plain, moved, model, use_elasticity=use_elasticity)[0]

    change(search.low)  # checks the shapes and the groups
    eps = _elasticity(base, model, use_elasticity)
    t, revenue = _monotone_pieces(_curve(plain, levers, model, search, eps))
    v = _values(t, search)
    origin = int(np.argmin(np.abs(v)))
    curve = revenue - revenue[origin] + change(float(v[origin]))
    tolerance = REVENUE_RTOL * (float(base.revenue.sum()) + float(np.abs(curve).max()))

    def reach(extreme: float) -> Reach:
        ends = np.flatnonzero(np.abs(curve - extreme) <= tolerance / 2)
        value = float(v[ends[np.argmin(np.abs(v[ends]))]])
        return Reach(value, change(value))

    def candidates() -> Iterator[float]:
        for side in _sides(v):
            for near, far in side:
                lo, hi = sorted((curve[near], curve[far]))
                if not lo - 2 * tolerance <= target <= hi + 2 * tolerance:
                    continue
                found = _bisect(
                    lambda x: change(x) - target, float(v[near]), float(v[far]), tolerance
                )
                if found is not None:
                    yield found
                    break

    value = nearest_to_zero(candidates())
    return GoalSeek(
        value=value,
        achieved=None if value is None else change(value),
        lowest=reach(float(curve.min())),
        highest=reach(float(curve.max())),
        tolerance=tolerance,
    )


def capped_cells(
    base: Baseline,
    levers: Levers,
    model: Model,
    mask: NDArray[np.bool_],
    *,
    use_elasticity: bool = True,
) -> tuple[int, int]:
    """``(cut, all)``: segment-months of the mask whose demand the cap cuts, and with rentals.

    A cell is cut when its demand ``R0 (1 + p)^eps (1 + d)`` is above the days that can be rented,
    ``max(u_cap, R0 / A0) A0 (1 + f)`` (days), by more than rounding.
    """
    grid = LeverGrid.of(levers)
    eps = _elasticity(base, model, use_elasticity)[None]
    _, wanted = scenario_volume(base, grid, eps, None)
    _, rented = scenario_volume(base, grid, eps, model.u_cap)
    used = mask[:, None] & (base.rented > 0)
    cut = used & (wanted[0] > rented[0] * (1 + _CUT_RTOL))
    return int(cut.sum()), int(used.sum())
