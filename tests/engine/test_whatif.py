"""What-If engine: lever effects, capacity cap, Monte Carlo determinism and summaries."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.whatif import (
    QUANTILES,
    Baseline,
    Levers,
    Model,
    point_delta,
    scenario_seed,
    simulate,
    summarize,
)

S, T = 4, 3


def _baseline(rng: np.random.Generator | None = None, with_costs: bool = True) -> Baseline:
    rng = rng or np.random.default_rng(0)
    available = rng.uniform(200, 400, size=(S, T))
    util = rng.uniform(0.4, 0.8, size=(S, T))
    rented = available * util
    price = rng.uniform(1000, 3000, size=(S, 1))
    revenue = rented * price
    return Baseline(
        group=np.array([0, 0, 1, 1], dtype=np.int64),
        available=available,
        rented=rented,
        revenue=revenue,
        unit_cost=rng.uniform(40, 80, size=(S, T)) if with_costs else None,
        revenue_share=np.full((S, T), 0.06) if with_costs else None,
        fixed_rate=rng.uniform(300, 500, size=(S, T)) if with_costs else None,
        other_cost=np.zeros((S, T)) if with_costs else None,
    )


MODEL = Model(
    elasticity=np.array([-1.2, -0.8]),
    cov=np.array([[0.01, 0.002], [0.002, 0.02]]),
    sigma=0.1,
    u_cap=0.92,
)


def _levers(**kw: float | list[float]) -> Levers:
    def arr(name: str) -> np.ndarray:
        v = kw.get(name, 0.0)
        return np.full(S, v) if isinstance(v, float) else np.array(v, dtype=np.float64)

    return Levers(
        price=arr("price"), capacity=arr("capacity"), demand=arr("demand"), cost=arr("cost")
    )


def test_no_levers_no_change_in_every_draw() -> None:
    sim = simulate(_baseline(), _levers(), MODEL, n_draws=200, seed=1)
    assert np.all(sim.revenue.delta == 0.0)
    assert sim.profit is not None and np.all(sim.profit.delta == 0.0)


def test_same_seed_same_draws_other_seed_differs() -> None:
    lev = _levers(price=[0.05, 0.0, -0.05, 0.1])
    a = simulate(_baseline(), lev, MODEL, n_draws=300, seed=7)
    b = simulate(_baseline(), lev, MODEL, n_draws=300, seed=7)
    c = simulate(_baseline(), lev, MODEL, n_draws=300, seed=8)
    np.testing.assert_array_equal(a.revenue.delta, b.revenue.delta)
    np.testing.assert_array_equal(a.revenue.scenario, b.revenue.scenario)
    assert not np.array_equal(a.revenue.delta, c.revenue.delta)


def test_seed_depends_on_lever_values_only() -> None:
    lev = _levers(price=[0.05, 0.0, -0.05, 0.1])
    same = _levers(price=[0.05, 0.0, -0.05, 0.1])
    other = _levers(price=[0.05, 0.0, -0.05, 0.11])
    s = scenario_seed(lev, n_draws=1000, use_elasticity=True, salt="p")
    assert s == scenario_seed(same, n_draws=1000, use_elasticity=True, salt="p")
    assert s != scenario_seed(other, n_draws=1000, use_elasticity=True, salt="p")
    assert s != scenario_seed(lev, n_draws=1000, use_elasticity=False, salt="p")
    assert s != scenario_seed(lev, n_draws=1000, use_elasticity=True, salt="q")
    assert 0 <= s < 2**63


def test_point_price_change_follows_elasticity_when_cap_not_binding() -> None:
    base = _baseline()
    p = 0.05
    d_rev, _ = point_delta(base, _levers(price=p), MODEL)
    eps = MODEL.elasticity[base.group][:, None]
    expected = (base.revenue * ((1 + p) ** (1 + eps) - 1)).sum()
    assert d_rev == pytest.approx(expected, rel=1e-12)


def test_elasticity_off_price_scales_revenue_only() -> None:
    base = _baseline()
    d_rev, _ = point_delta(base, _levers(price=0.1), MODEL, use_elasticity=False)
    assert d_rev == pytest.approx(0.1 * base.revenue.sum(), rel=1e-12)


def test_demand_without_fleet_hits_the_cap() -> None:
    base = _baseline()
    d_rev, _ = point_delta(base, _levers(demand=3.0), MODEL)
    cap = np.maximum(MODEL.u_cap, base.rented / base.available) * base.available
    price = base.revenue / base.rented
    assert d_rev == pytest.approx(((cap - base.rented) * price).sum(), rel=1e-12)
    # once capped, more demand adds nothing
    d_rev_more, _ = point_delta(base, _levers(demand=10.0), MODEL)
    assert d_rev_more == pytest.approx(d_rev, rel=1e-12)


def test_fleet_without_demand_lowers_utilization_and_profit() -> None:
    base = _baseline()
    d_rev, d_profit = point_delta(base, _levers(capacity=0.2), MODEL)
    assert d_rev == 0.0
    assert base.fixed_rate is not None
    assert d_profit == pytest.approx(-(base.fixed_rate * base.available * 0.2).sum(), rel=1e-12)


def _hot() -> Baseline:
    base = _baseline()
    rented = base.rented.copy()
    rented[0, 0] = base.available[0, 0] * 0.97  # above u_cap in history
    revenue = base.revenue.copy()
    revenue[0, 0] = rented[0, 0] * base.price[0, 0]
    return Baseline(
        group=base.group,
        available=base.available,
        rented=rented,
        revenue=revenue,
        unit_cost=base.unit_cost,
        revenue_share=base.revenue_share,
        fixed_rate=base.fixed_rate,
        other_cost=base.other_cost,
    )


def test_cap_never_below_baseline_utilization() -> None:
    """A month above u_cap in history is kept; more demand cannot grow it, nor is it cut."""
    hot = _hot()
    exact = Model(MODEL.elasticity, MODEL.cov, 0.0, MODEL.u_cap)
    base_only = simulate(hot, _levers(), exact, n_draws=3, seed=3)
    np.testing.assert_allclose(base_only.revenue.baseline[0], hot.revenue.sum(axis=0), rtol=1e-12)
    np.testing.assert_allclose(base_only.revenue.scenario[0], hot.revenue.sum(axis=0), rtol=1e-12)
    grown = simulate(hot, _levers(demand=0.1), exact, n_draws=1, seed=3)
    rented = grown.rented[0]
    cap = np.maximum(MODEL.u_cap, hot.rented / hot.available) * hot.available
    expected = np.minimum(hot.rented * 1.1, cap).sum(axis=0)
    np.testing.assert_allclose(rented, expected, rtol=1e-12)
    # the hot cell itself stays at its history (0.97), it is not cut to 0.92
    assert expected[0] >= hot.rented[:, 0].sum()


def test_fleet_alone_never_adds_revenue_in_any_draw() -> None:
    """Noise must not let extra fleet release demand that only the noise pushed over the cap."""
    hot = _hot()
    sim = simulate(hot, _levers(capacity=0.5), MODEL, n_draws=500, seed=11)
    assert np.all(sim.revenue.delta == 0.0)
    assert sim.profit is not None and np.all(sim.profit.delta < 0)


def test_monte_carlo_baseline_is_the_history_on_average() -> None:
    hot = _hot()
    sim = simulate(hot, _levers(), MODEL, n_draws=4000, seed=12)
    ratio = sim.revenue.baseline.sum(axis=1).mean() / hot.revenue.sum()
    assert ratio == pytest.approx(1.0, abs=0.005)


def test_cost_lever_changes_profit_only() -> None:
    base = _baseline()
    d_rev, d_profit = point_delta(base, _levers(cost=0.1), MODEL)
    assert d_rev == 0.0
    assert base.unit_cost is not None and base.revenue_share is not None
    assert base.fixed_rate is not None
    costs = (
        base.unit_cost * base.rented
        + base.revenue_share * base.revenue
        + base.fixed_rate * base.available
    )
    assert d_profit == pytest.approx(-0.1 * costs.sum(), rel=1e-12)
    sim = simulate(base, _levers(cost=0.1), MODEL, n_draws=50, seed=2)
    assert np.all(sim.revenue.delta == 0.0)


def test_price_raises_revenue_share_costs() -> None:
    """Maintenance share is charged on scenario revenue, the unit rate on scenario rentals."""
    base = _baseline()
    model = Model(MODEL.elasticity * 0, MODEL.cov * 0, 0.0, None)
    d_rev, d_profit = point_delta(base, _levers(price=0.1), model)
    assert d_profit == pytest.approx(d_rev * (1 - 0.06), rel=1e-12)


def test_revenue_only_baseline_has_no_profit() -> None:
    sim = simulate(_baseline(with_costs=False), _levers(price=0.05), MODEL, n_draws=20, seed=1)
    assert sim.profit is None
    assert point_delta(_baseline(with_costs=False), _levers(price=0.05), MODEL)[1] is None


def test_noise_is_mean_preserving_and_zero_uncertainty_gives_point() -> None:
    base = _baseline()
    lev = _levers(price=0.05)
    exact = Model(MODEL.elasticity, np.zeros((2, 2)), 0.0, MODEL.u_cap)
    sim = simulate(base, lev, exact, n_draws=10, seed=4)
    point, _ = point_delta(base, lev, exact)
    np.testing.assert_allclose(sim.revenue.delta.sum(axis=1), point, rtol=1e-12)
    no_cap = Model(MODEL.elasticity, np.zeros((2, 2)), 0.2, None)
    big = simulate(base, _levers(), no_cap, n_draws=4000, seed=5)
    mean_ratio = big.revenue.scenario.sum(axis=1).mean() / base.revenue.sum()
    assert mean_ratio == pytest.approx(1.0, abs=0.01)


def test_summary_quantiles_and_probability() -> None:
    draws = np.arange(1, 1001, dtype=np.float64) - 300.5
    s = summarize(draws)
    assert set(s.quantiles) == set(QUANTILES)
    assert s.quantiles[0.5] == pytest.approx(np.median(draws))
    assert s.probability_positive == pytest.approx(0.7)
    vals = [s.quantiles[q] for q in QUANTILES]
    assert vals == sorted(vals)
    assert s.interval(0.95) == (s.quantiles[0.025], s.quantiles[0.975])
    assert s.interval(0.90) == (s.quantiles[0.05], s.quantiles[0.95])
    assert s.interval(0.50) == (s.quantiles[0.25], s.quantiles[0.75])
    with pytest.raises(EngineError):
        s.interval(0.8)


def test_rejects_bad_shapes_and_levers() -> None:
    base = _baseline()
    with pytest.raises(EngineError):
        simulate(base, _levers(price=-1.0), MODEL, n_draws=10, seed=1)
    with pytest.raises(EngineError):
        Levers(price=np.zeros(S), capacity=np.zeros(S + 1), demand=np.zeros(S), cost=np.zeros(S))
    with pytest.raises(EngineError):
        simulate(base, _levers(), MODEL, n_draws=0, seed=1)


@settings(max_examples=40, deadline=None)
@given(
    seed=st.integers(0, 2**31),
    price=st.floats(-0.3, 0.3),
    capacity=st.floats(-0.3, 0.3),
    demand=st.floats(-0.3, 0.3),
    cost=st.floats(-0.3, 0.3),
)
def test_properties(seed: int, price: float, capacity: float, demand: float, cost: float) -> None:
    """Rented days never exceed the cap; deltas are scenario minus baseline; deterministic."""
    base = _baseline(np.random.default_rng(seed))
    lev = _levers(price=price, capacity=capacity, demand=demand, cost=cost)
    a = simulate(base, lev, MODEL, n_draws=30, seed=seed)
    b = simulate(base, lev, MODEL, n_draws=30, seed=seed)
    np.testing.assert_array_equal(a.revenue.delta, b.revenue.delta)
    np.testing.assert_allclose(
        a.revenue.scenario - a.revenue.baseline, a.revenue.delta, rtol=1e-9, atol=1e-6
    )
    assert a.profit is not None
    np.testing.assert_allclose(
        a.profit.scenario - a.profit.baseline, a.profit.delta, rtol=1e-9, atol=1e-6
    )
    # the expectation (sigma = 0) never exceeds the cap of each cell
    exact = Model(MODEL.elasticity, MODEL.cov, 0.0, MODEL.u_cap)
    e = simulate(base, lev, exact, n_draws=5, seed=seed)
    cap = np.maximum(MODEL.u_cap, base.rented / base.available) * base.available * (1 + capacity)
    assert np.all(e.rented <= cap.sum(axis=0)[None, :] * (1 + 1e-12))
    # cost lever never moves revenue
    no_cost = simulate(
        base, _levers(price=price, capacity=capacity, demand=demand), MODEL, n_draws=30, seed=seed
    )
    np.testing.assert_array_equal(no_cost.revenue.delta, a.revenue.delta)
