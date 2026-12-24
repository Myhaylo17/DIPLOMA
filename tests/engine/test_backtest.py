"""Scenario backtest engine: forecast of a known period and the exact split of its error."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from kpitree.common.errors import EngineError
from kpitree.engine.backtest import TERMS, attribute, bias, predict, term_values, wape
from kpitree.engine.whatif import Baseline, Levers, Model, point_delta

S, T = 4, 3
GROUP = np.array([0, 0, 1, 1], dtype=np.int64)
RESIDUAL = 1e-12
SLOW = settings(
    max_examples=120,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


def floats(lo: float, hi: float) -> st.SearchStrategy[float]:
    return st.floats(lo, hi, allow_nan=False, allow_infinity=False)


def grid(
    lo: float, hi: float, *, zero: bool = False, negative: float = 0.0
) -> st.SearchStrategy[np.ndarray]:
    """Cells of magnitude at least 0.01 (no subnormals), optionally also 0 or down to -negative."""
    cell = st.floats(lo, hi, allow_nan=False, allow_infinity=False)
    if zero:
        cell = st.one_of(st.just(0.0), cell)
    if negative:
        cell = st.one_of(cell, st.floats(-negative, -0.01))
    return hnp.arrays(np.float64, (S, T), elements=cell)


@st.composite
def histories(draw: st.DrawFn, costs: bool = True) -> Baseline:
    """A table with zero cells (no days, no rentals), full cells and utilisation above the cap."""
    available = draw(grid(1.0, 300.0, zero=True))
    rented = available * draw(grid(0.01, 1.1, zero=True))
    price = draw(grid(1.0, 60.0))
    revenue = rented * price
    if not costs:
        return Baseline(GROUP, available, rented, revenue)
    return Baseline(
        GROUP,
        available,
        rented,
        revenue,
        unit_cost=draw(grid(0.01, 30.0, zero=True, negative=4.0)),  # a negative rate is a credit
        revenue_share=draw(grid(0.01, 0.3, zero=True)),
        fixed_rate=draw(grid(0.01, 6.0, zero=True)),
        other_cost=draw(grid(0.01, 40.0, zero=True)),
    )


@st.composite
def models(draw: st.DrawFn) -> Model:
    eps = np.array([draw(floats(-3.0, 1.5)), draw(floats(-3.0, 1.5))])
    return Model(eps, np.eye(2) * 0.01, 0.1, draw(st.sampled_from([None, 0.4, 0.92, 1.0])))


@st.composite
def levers(draw: st.DrawFn) -> Levers:
    price = np.array([draw(floats(-0.6, 1.5)) for _ in range(S)])
    capacity = np.array([draw(floats(-0.95, 1.5)) for _ in range(S)])
    z = np.zeros(S)
    return Levers(price, capacity, z, z.copy())


def profit(b: Baseline) -> float:
    assert b.unit_cost is not None and b.revenue_share is not None
    assert b.fixed_rate is not None and b.other_cost is not None
    cost = (
        b.unit_cost * b.rented
        + b.revenue_share * b.revenue
        + b.other_cost
        + b.fixed_rate * b.available
    )
    return float((b.revenue - cost).sum())


@st.composite
def worlds(
    draw: st.DrawFn, costs: bool = True
) -> tuple[Baseline, Baseline, Levers, Model, np.ndarray]:
    return (
        draw(histories(costs)),
        draw(histories(costs)),
        draw(levers()),
        draw(models()),
        np.array([draw(floats(-6.0, 6.0)), draw(floats(-6.0, 6.0))]),
    )


# ---- the forecast --------------------------------------------------------------------------


@SLOW
@given(histories(), models())
def test_zero_levers_reproduce_the_base(base: Baseline, model: Model) -> None:
    pred = predict(base, Levers.zeros(S), model)
    np.testing.assert_allclose(pred.rented, base.rented, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(pred.revenue, base.revenue, rtol=1e-12, atol=1e-9)
    assert pred.profit is not None
    assert pred.profit.sum() == pytest.approx(profit(base), rel=1e-9, abs=1e-6)


@SLOW
@given(histories(), levers(), models())
def test_forecast_total_is_base_plus_point_delta(base: Baseline, lev: Levers, model: Model) -> None:
    pred = predict(base, lev, model)
    d_revenue, d_profit = point_delta(base, lev, model)
    scale = float(np.abs(base.revenue).sum() + np.abs(pred.revenue).sum()) + 1.0
    assert pred.revenue.sum() - base.revenue.sum() == pytest.approx(d_revenue, abs=1e-9 * scale)
    assert pred.profit is not None and d_profit is not None
    assert pred.profit.sum() - profit(base) == pytest.approx(d_profit, abs=1e-8 * scale)


def test_the_cap_binds_on_the_forecast() -> None:
    base = Baseline(GROUP, np.full((S, T), 100.0), np.full((S, T), 80.0), np.full((S, T), 8000.0))
    model = Model(np.array([-1.0, -1.0]), np.eye(2) * 0.01, 0.1, 0.92)
    lev = Levers(np.full(S, -0.3), np.zeros(S), np.zeros(S), np.zeros(S))  # demand 80 / 0.7 = 114
    pred = predict(base, lev, model)
    np.testing.assert_allclose(pred.rented, 92.0)
    np.testing.assert_allclose(pred.demand, 92.0 * 0.7)  # the cut is a cut of demand: D = R / X


def test_predict_only_replays_price_and_capacity() -> None:
    base = Baseline(GROUP, np.ones((S, T)), np.ones((S, T)), np.ones((S, T)))
    model = Model(np.array([-1.0, -1.0]), np.eye(2), 0.1, None)
    with pytest.raises(EngineError):
        predict(base, Levers(np.zeros(S), np.zeros(S), np.full(S, 0.1), np.zeros(S)), model)


# ---- the attribution -----------------------------------------------------------------------


def check_exact(
    base: Baseline, actual: Baseline, lev: Levers, model: Model, hind: np.ndarray
) -> None:
    revenue, profit_c = attribute(base, actual, lev, model, hind)
    pred = predict(base, lev, model)
    assert revenue.relative_residual < RESIDUAL
    assert revenue.v0.sum() == pytest.approx(pred.revenue.sum(), rel=1e-12, abs=1e-9)
    assert revenue.v1.sum() == pytest.approx(actual.revenue.sum(), rel=1e-12, abs=1e-9)
    assert sum(term_values(revenue).values()) == pytest.approx(
        actual.revenue.sum() - pred.revenue.sum(), rel=1e-9, abs=1e-8 * revenue.scale
    )
    assert profit_c is not None and pred.profit is not None
    assert profit_c.relative_residual < RESIDUAL
    assert profit_c.v0.sum() == pytest.approx(
        pred.profit.sum(), rel=1e-9, abs=1e-8 * profit_c.scale
    )
    assert profit_c.v1.sum() == pytest.approx(profit(actual), rel=1e-9, abs=1e-8 * profit_c.scale)
    assert sum(term_values(profit_c).values()) == pytest.approx(
        profit(actual) - pred.profit.sum(), rel=1e-9, abs=1e-8 * profit_c.scale
    )


@SLOW
@given(worlds())
def test_terms_add_up_to_the_error(
    world: tuple[Baseline, Baseline, Levers, Model, np.ndarray],
) -> None:
    """Zero cells, a binding cap, negative cost rates and any hindsight elasticity."""
    check_exact(*world)


@SLOW
@given(worlds(costs=False))
def test_revenue_only_has_no_profit_term(
    world: tuple[Baseline, Baseline, Levers, Model, np.ndarray],
) -> None:
    base, actual, lev, model, hind = world
    revenue, profit_c = attribute(base, actual, lev, model, hind)
    assert profit_c is None and revenue.relative_residual < RESIDUAL


@SLOW
@given(worlds(), floats(-6.0, 6.0))
def test_hindsight_moves_money_between_volume_and_price_only(
    world: tuple[Baseline, Baseline, Levers, Model, np.ndarray], other: float
) -> None:
    base, actual, lev, model, hind = world
    a = term_values(attribute(base, actual, lev, model, hind)[0])
    b = term_values(attribute(base, actual, lev, model, hind + other)[0])
    scale = abs(a["volume"]) + abs(a["price"]) + abs(b["volume"]) + abs(b["price"]) + 1.0
    assert sum(a.values()) == pytest.approx(sum(b.values()), abs=1e-9 * scale)


def _world() -> tuple[Baseline, Levers, Model]:
    rng = np.random.default_rng(3)
    available = rng.uniform(200, 400, (S, T))
    rented = available * rng.uniform(0.3, 0.6, (S, T))
    price = rng.uniform(1000, 3000, (S, 1)) * np.ones((S, T))
    base = Baseline(
        GROUP,
        available,
        rented,
        rented * price,
        unit_cost=rng.uniform(40, 80, (S, T)),
        revenue_share=np.full((S, T), 0.06),
        fixed_rate=rng.uniform(300, 500, (S, T)),
        other_cost=np.zeros((S, T)),
    )
    model = Model(np.array([-1.2, -0.8]), np.eye(2) * 0.01, 0.1, None)
    lev = Levers(np.full(S, 0.05), np.full(S, 0.1), np.zeros(S), np.zeros(S))
    return base, lev, model


def _actual(
    base: Baseline,
    pred_rented: np.ndarray,
    pred_price: np.ndarray,
    pred_available: np.ndarray,
    *,
    demand: float = 1.0,
    price: float = 1.0,
    reaction: np.ndarray | float = 1.0,
    cost: float = 1.0,
    capacity: float = 1.0,
) -> Baseline:
    rented = pred_rented * demand * reaction
    p = pred_price * price
    assert base.unit_cost is not None and base.fixed_rate is not None
    return Baseline(
        base.group,
        pred_available * capacity,
        rented,
        rented * p,
        unit_cost=base.unit_cost * cost,
        revenue_share=base.revenue_share,
        fixed_rate=base.fixed_rate,
        other_cost=base.other_cost,
    )


def test_a_planted_demand_change_is_volume() -> None:
    base, lev, model = _world()
    pred = predict(base, lev, model)
    actual = _actual(base, pred.rented, pred.price, pred.available, demand=1.2)
    revenue, profit_c = attribute(base, actual, lev, model, model.elasticity)
    t = term_values(revenue)
    assert t["price"] == pytest.approx(0.0, abs=1e-6)
    assert t["cost_drift"] == 0.0 and t["entry_exit"] == 0.0
    assert t["volume"] == pytest.approx(actual.revenue.sum() - pred.revenue.sum(), rel=1e-12)
    assert profit_c is not None
    p = term_values(profit_c)
    assert p["price"] == pytest.approx(0.0, abs=1e-6) and p["cost_drift"] == pytest.approx(
        0.0, abs=1e-6
    )
    assert p["volume"] > 0


def test_a_planted_price_change_is_price_and_reaction() -> None:
    base, lev, model = _world()
    pred = predict(base, lev, model)
    eps = model.elasticity[base.group][:, None]
    actual = _actual(base, pred.rented, pred.price, pred.available, price=1.1, reaction=1.1**eps)
    revenue, profit_c = attribute(base, actual, lev, model, model.elasticity)
    t = term_values(revenue)
    assert t["volume"] == pytest.approx(0.0, abs=1e-6)
    assert t["price"] == pytest.approx(actual.revenue.sum() - pred.revenue.sum(), rel=1e-12)
    assert profit_c is not None and term_values(profit_c)["volume"] == pytest.approx(0.0, abs=1e-6)


def test_a_planted_cost_rate_change_is_cost_drift() -> None:
    base, lev, model = _world()
    pred = predict(base, lev, model)
    actual = _actual(base, pred.rented, pred.price, pred.available, cost=1.25)
    revenue, profit_c = attribute(base, actual, lev, model, model.elasticity)
    assert profit_c is not None
    p = term_values(profit_c)
    assert term_values(revenue)["volume"] == pytest.approx(0.0, abs=1e-6)
    assert p["volume"] == pytest.approx(0.0, abs=1e-6) and p["price"] == pytest.approx(
        0.0, abs=1e-6
    )
    assert base.unit_cost is not None
    assert p["cost_drift"] == pytest.approx(-0.25 * (base.unit_cost * pred.rented).sum(), rel=1e-9)


def test_a_planted_capacity_change_is_volume() -> None:
    base, lev, model = _world()
    pred = predict(base, lev, model)
    actual = _actual(base, pred.rented, pred.price, pred.available, capacity=1.3)
    _, profit_c = attribute(base, actual, lev, model, model.elasticity)
    assert profit_c is not None
    p = term_values(profit_c)
    assert base.fixed_rate is not None
    assert p["volume"] == pytest.approx(-0.3 * (base.fixed_rate * pred.available).sum(), rel=1e-9)
    assert p["price"] == pytest.approx(0.0, abs=1e-6) and p["cost_drift"] == pytest.approx(
        0.0, abs=1e-6
    )


def test_a_new_segment_month_is_entry() -> None:
    base, lev, model = _world()
    pred = predict(base, lev, model)
    actual = _actual(base, pred.rented, pred.price, pred.available)
    rented = actual.rented.copy()
    available = actual.available.copy()
    base_rented = base.rented.copy()
    base_rented[0, 0] = 0.0
    base = Baseline(
        base.group,
        base.available,
        base_rented,
        base_rented * base.price,
        base.unit_cost,
        base.revenue_share,
        base.fixed_rate,
        base.other_cost,
    )
    actual = Baseline(
        actual.group,
        available,
        rented,
        actual.revenue,
        actual.unit_cost,
        actual.revenue_share,
        actual.fixed_rate,
        actual.other_cost,
    )
    revenue, _ = attribute(base, actual, lev, model, model.elasticity)
    assert term_values(revenue)["entry_exit"] > 0
    assert revenue.relative_residual < RESIDUAL


def test_terms_are_the_adr_components() -> None:
    assert set(TERMS) == {"volume", "price", "cost_drift"}
    assert {f for fs in TERMS.values() for f in fs} == {
        "demand",
        "capacity",
        "reaction",
        "price",
        "unit_cost",
        "revenue_share",
        "fixed_rate",
        "other_cost",
    }


# ---- the errors ----------------------------------------------------------------------------


def test_wape_and_bias() -> None:
    forecast = np.array([100.0, 100.0, 100.0])
    actual = np.array([90.0, 120.0, 100.0])
    assert wape(forecast, actual) == pytest.approx(30 / 310)
    assert bias(forecast, actual) == pytest.approx(-10 / 310)  # the forecast is 10 below in total
    assert bias(forecast + 20, actual) == pytest.approx(50 / 310)
    assert wape(forecast, np.zeros(3)) is None and bias(forecast, np.zeros(3)) is None


def test_cells_cannot_offset_errors() -> None:
    f = np.array([[100.0, 50.0]])
    a = np.array([[50.0, 100.0]])
    assert wape(f.sum(axis=0), a.sum(axis=0)) == pytest.approx(100 / 150)
    assert wape(f.sum(), a.sum()) == 0.0  # one total hides both errors
    assert wape(np.array([150.0]), np.array([150.0])) == 0.0
