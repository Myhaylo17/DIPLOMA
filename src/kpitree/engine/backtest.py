"""Scenario backtest: forecast a known period with the What-If model and split the error (ADR-0022).

The base table is a segment x month history (``engine.whatif.Baseline``), the actual table the
months to predict, column ``t`` pairing the base month with its horizon month. The forecast is the
point estimate of the simulator with the realised price change ``p`` and capacity change ``f`` of
each segment and the costs at their base rates (``c`` per rented day, ``m`` share of revenue,
``r`` per available day, ``o`` other):

    X^ = (1 + p)^eps^,  R^ = min(R0 X^, cap A0 (1 + f)),  P^ = P0 (1 + p),  A^ = A0 (1 + f)
    Revenue^ = R^ P^,  Profit^ = R^ P^ - c R^ - m R^ P^ - o - r A^,  cap = max(u_cap, R0 / A0)

The error ``actual - forecast`` is split by LMDI-I (``engine.lmdi``, Ang 2005) over segment-months.
Each term is a product of non-negative factors with ``D = R / X`` (demand before the reaction to
price) and ``X`` the reaction to price, ``X^ = (1 + p)^eps^`` in the forecast and
``X = (P1 / P0)^eps_h`` in the actual period (``eps_h`` the hindsight elasticity, 1 where the price
ratio is undefined):

    revenue                    +  D X P            (demand, reaction, price)
    cost per rented day        -  c D X            (unit_cost, demand, reaction)
    cost as a share of revenue -  m D X P          (revenue_share, demand, reaction, price)
    cost per available day     -  r A              (fixed_rate, capacity)
    other cost                 -  o                (other_cost)

``engine.composite.combine`` adds the terms with their signs. The sum is exact for any ``eps_h``:
a wrong hindsight elasticity moves money between volume and price, never the total. Cells that
LMDI cannot split (a zero or a change of sign) are booked as ``entry_exit``. Where the cap binds,
``D^ = R^ / X^`` is below ``R0`` and the cut counts as volume.

Units: days for ``A``, ``R`` and ``D``; money for revenue, costs and profit; fractions for ``p``,
``f``, ``m``, WAPE and bias.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from kpitree.common.errors import EngineError
from kpitree.engine.composite import Component, CompositeDecomposition, combine
from kpitree.engine.lmdi import Array, decompose
from kpitree.engine.whatif import Baseline, Levers, Model

# Component of the error that each LMDI factor belongs to (ADR-0022 F4). ``entry_exit`` has no
# factor of its own: it is what LMDI could not split.
TERMS = MappingProxyType(
    {
        "volume": ("demand", "capacity"),
        "price": ("reaction", "price"),
        "cost_drift": ("unit_cost", "revenue_share", "fixed_rate", "other_cost"),
    }
)


@dataclass(frozen=True)
class Prediction:
    """Forecast per segment-month, arrays of shape (segments, months) unless noted.

    Attributes:
        available: Available days ``A^``.
        rented: Rented days ``R^``, capped.
        demand: Demand before the reaction to price, ``D^ = R^ / X^``.
        reaction: ``X^ = (1 + p)^eps^`` per segment, shape (segments,).
        price: Price per rented day ``P^`` (0 where the base had no rentals).
        revenue: ``R^ P^`` (money).
        profit: Revenue minus costs at the base rates (money); ``None`` without costs.
    """

    available: Array
    rented: Array
    demand: Array
    reaction: Array
    price: Array
    revenue: Array
    profit: Array | None


def _replayed(levers: Levers) -> None:
    if np.any(levers.demand != 0) or np.any(levers.cost != 0):
        raise EngineError("a backtest replays price and capacity levers only")


def _costs(b: Baseline) -> tuple[Array, Array, Array, Array]:
    assert b.unit_cost is not None and b.revenue_share is not None
    assert b.fixed_rate is not None and b.other_cost is not None
    return b.unit_cost, b.revenue_share, b.fixed_rate, b.other_cost


def predict(base: Baseline, levers: Levers, model: Model) -> Prediction:
    """Point forecast of the horizon from the base months and the replayed levers (module doc).

    Raises:
        EngineError: for a lever of another kind than price and capacity, or mismatched shapes.
    """
    _replayed(levers)
    if levers.price.shape[0] != base.available.shape[0]:
        raise EngineError("levers must have one value per baseline segment")
    if base.group.size and (base.group.min() < 0 or base.group.max() >= model.elasticity.size):
        raise EngineError("segment group outside the model's groups")
    x = (1 + levers.price) ** model.elasticity[base.group]
    a1 = base.available * (1 + levers.capacity)[:, None]
    expected = base.rented * x[:, None]
    if model.u_cap is not None:
        expected = np.minimum(expected, np.maximum(model.u_cap, base.cap_utilization) * a1)
    price = base.price * (1 + levers.price)[:, None]
    revenue = expected * price
    profit = None
    if base.has_costs:
        c, m, r, o = _costs(base)
        profit = revenue - c * expected - m * revenue - o - r * a1
    return Prediction(a1, expected, expected / x[:, None], x, price, revenue, profit)


def _reaction(base: Baseline, actual: Baseline, hindsight: Array) -> Array:
    """``X = (P1 / P0)^eps_h`` per cell, 1 where either price is not positive."""
    p0, p1 = base.price, actual.price
    defined = (p0 > 0) & (p1 > 0)
    ratio = np.divide(p1, p0, out=np.ones_like(p1), where=defined)
    out: Array = ratio ** hindsight[actual.group][:, None]
    return out


def attribute(
    base: Baseline, actual: Baseline, levers: Levers, model: Model, hindsight: Array
) -> tuple[CompositeDecomposition, CompositeDecomposition | None]:
    """LMDI split of ``actual - forecast`` for revenue and, with costs, profit (module doc).

    ``hindsight`` is the elasticity per group (same order as ``model.elasticity``) that explains
    the realised demand. Rows are the segment-months; the forecast plays the base period.

    Raises:
        EngineError: for mismatched shapes or a hindsight vector of the wrong size.
    """
    pred = predict(base, levers, model)
    if actual.available.shape != base.available.shape or not np.array_equal(
        actual.group, base.group
    ):
        raise EngineError("base and actual must share segments and months")
    if hindsight.shape != model.elasticity.shape:
        raise EngineError("one hindsight elasticity per group is required")
    if base.has_costs != actual.has_costs:
        raise EngineError("base and actual must both have costs or both lack them")
    x1 = _reaction(base, actual, hindsight)
    x0 = np.broadcast_to(pred.reaction[:, None], x1.shape)
    d0, d1 = pred.demand, actual.rented / x1
    forecast: dict[str, Array] = {
        "demand": d0,
        "reaction": x0,
        "price": pred.price,
        "capacity": pred.available,
    }
    realised: dict[str, Array] = {
        "demand": d1,
        "reaction": x1,
        "price": actual.price,
        "capacity": actual.available,
    }
    if base.has_costs:
        for name, c0, c1 in zip(
            ("unit_cost", "revenue_share", "fixed_rate", "other_cost"),
            _costs(base),
            _costs(actual),
            strict=True,
        ):
            forecast[name], realised[name] = c0, c1

    def term(metric: str, sign: int, factors: tuple[str, ...]) -> Component:
        a = np.column_stack([forecast[f].ravel() for f in factors])
        b = np.column_stack([realised[f].ravel() for f in factors])
        return Component(metric, 1 if sign > 0 else -1, decompose(a, b, factors))

    revenue = combine("revenue", [term("revenue", 1, ("demand", "reaction", "price"))])
    if not base.has_costs:
        return revenue, None
    profit = combine(
        "profit",
        [
            term("revenue", 1, ("demand", "reaction", "price")),
            term("cost_per_rented_day", -1, ("unit_cost", "demand", "reaction")),
            term("cost_share_of_revenue", -1, ("revenue_share", "demand", "reaction", "price")),
            term("cost_per_available_day", -1, ("fixed_rate", "capacity")),
            term("other_cost", -1, ("other_cost",)),
        ],
    )
    return revenue, profit


def term_values(comp: CompositeDecomposition) -> dict[str, float]:
    """Money of each component of the error: ``volume``, ``price``, ``cost_drift``, ``entry_exit``.

    The factors of :data:`TERMS` are summed over every segment-month; ``entry_exit`` is what LMDI
    left unsplit. A component whose factors the metric lacks is 0.
    """
    totals = dict(zip(comp.factors, (float(v) for v in comp.factor_totals), strict=True))
    out = {t: sum(totals.get(f, 0.0) for f in fs) for t, fs in TERMS.items()}
    out["entry_exit"] = float(comp.entry_exit.sum())
    return out


def wape(forecast: Array, actual: Array) -> float | None:
    """``sum |A - F| / sum |A|`` (fraction); ``None`` when every actual value is 0."""
    denominator = float(np.abs(actual).sum())
    return None if denominator == 0 else float(np.abs(actual - forecast).sum() / denominator)


def bias(forecast: Array, actual: Array) -> float | None:
    """``(sum F - sum A) / |sum A|`` (fraction); positive means the forecast is too high."""
    denominator = abs(float(actual.sum()))
    return None if denominator == 0 else float((forecast.sum() - actual.sum()) / denominator)
