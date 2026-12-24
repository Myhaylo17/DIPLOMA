"""Break-even elasticity of a price change: every crossing, without assuming monotonicity."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.whatif import (
    Baseline,
    Levers,
    Model,
    point_delta,
    price_break_even,
    price_effect,
)

GROUPS = np.array([0, 0, 1], dtype=np.int64)
MODEL = Model(np.array([-1.2, -0.4]), np.diag([0.01, 0.02]), 0.1, 0.92)


def _base(seed: int, *, costs: bool = True, dear: bool = False) -> Baseline:
    rng = np.random.default_rng(seed)
    shape = (3, 4)
    available = rng.uniform(200, 400, size=shape)
    rented = available * rng.uniform(0.3, 0.99, size=shape)
    revenue = rented * rng.uniform(900, 3000, size=shape)
    # ``dear``: some cells lose money on every rented day, so profit is not monotone in demand.
    unit = rng.uniform(100, 5000 if dear else 600, size=shape)
    if not costs:
        return Baseline(GROUPS, available, rented, revenue)
    return Baseline(
        GROUPS,
        available,
        rented,
        revenue,
        unit,
        np.full(shape, 0.06),
        rng.uniform(300, 500, size=shape),
        rng.uniform(0, 50, size=shape),
    )


def _levers(price: float, fleet: float = 0.0, demand: float = 0.0, cost: float = 0.0) -> Levers:
    return Levers(
        np.array([price, price, 0.05]), np.full(3, fleet), np.full(3, demand), np.full(3, cost)
    )


def _turnover(base: Baseline) -> float:
    return float(base.revenue[GROUPS == 0].sum())


PRICE = st.floats(-0.3, 0.3).filter(lambda p: abs(p) > 0.005)
SMALL = st.floats(-0.2, 0.2)


@settings(max_examples=150, deadline=None)
@given(st.integers(0, 10_000), PRICE, SMALL, SMALL, SMALL, st.booleans(), st.booleans())
def test_the_effect_is_the_difference_that_the_price_makes(
    seed: int, price: float, fleet: float, demand: float, cost: float, capped: bool, costs: bool
) -> None:
    base = _base(seed, costs=costs)
    model = MODEL if capped else replace(MODEL, u_cap=None)
    lev = _levers(price, fleet, demand, cost)
    without = replace(lev, price=np.where(GROUPS == 0, 0.0, lev.price))
    i = 1 if costs else 0
    a, b = point_delta(base, lev, model)[i], point_delta(base, without, model)[i]
    assert a is not None and b is not None
    effect = price_effect(base, lev, model, 0, float(model.elasticity[0]))
    assert effect == pytest.approx(a - b, abs=1e-9 * _turnover(base))


@settings(max_examples=200, deadline=None)
@given(st.integers(0, 10_000), PRICE, SMALL, SMALL, st.booleans(), st.booleans())
def test_substituting_a_break_even_gives_no_change(
    seed: int, price: float, fleet: float, demand: float, capped: bool, dear: bool
) -> None:
    base = _base(seed, dear=dear)
    model = MODEL if capped else replace(MODEL, u_cap=None)
    lev = _levers(price, fleet, demand)
    out = price_break_even(base, lev, model, 0)
    assert list(out.crossings) == sorted(out.crossings)
    for eps in out.crossings:
        assert abs(price_effect(base, lev, model, 0, eps)) <= 1e-9 * _turnover(base)


@settings(max_examples=200, deadline=None)
@given(st.integers(0, 10_000), PRICE, SMALL, st.booleans())
def test_no_sign_change_is_missed(seed: int, price: float, demand: float, capped: bool) -> None:
    base = _base(seed, dear=True)
    model = MODEL if capped else replace(MODEL, u_cap=None)
    lev = _levers(price, 0.0, demand)
    out = price_break_even(base, lev, model, 0)
    grid = np.linspace(-15, 15, 601)
    values = np.array([price_effect(base, lev, model, 0, float(e)) for e in grid])
    clear = np.abs(values) > 1e-7 * _turnover(base)
    assume(clear.any())
    assert out.gains_below is not None
    for e, v in zip(grid[clear], values[clear], strict=True):
        flips = sum(c < e for c in out.crossings) % 2
        assert (v > 0) == (out.gains_below ^ bool(flips))


def test_a_known_break_even() -> None:
    """One cell, no costs and no cap: revenue keeps its size where (1 + p)^(1 + eps) = 1."""
    one = np.array([[100.0]])
    base = Baseline(np.array([0]), one * 2, one, one * 10)
    model = Model(np.array([-0.5]), np.zeros((1, 1)), 0.0, None)
    z = np.zeros(1)
    out = price_break_even(base, Levers(np.array([0.1]), z, z, z), model, 0)
    assert out.crossings == pytest.approx((-1.0,))
    assert out.gains_below is False  # a rise loses where customers react strongly
    cut = price_break_even(base, Levers(np.array([-0.1]), z, z, z), model, 0)
    assert cut.crossings == pytest.approx((-1.0,)) and cut.gains_below is True


def test_several_break_evens() -> None:
    """A cell that earns until its cap and one that loses on every day: the sign turns twice."""
    ones = np.ones((2, 1))
    base = Baseline(
        np.array([0, 0]),
        available=np.array([[110.0], [1000.0]]),
        rented=np.array([[100.0], [100.0]]),
        revenue=np.array([[10_000.0], [1_000.0]]),
        unit_cost=np.array([[50.0], [40.0]]),
        revenue_share=0 * ones,
        fixed_rate=0 * ones,
        other_cost=0 * ones,
    )
    model = Model(np.array([0.0]), np.zeros((1, 1)), 0.0, 0.95)
    z = np.zeros(2)
    lev = Levers(np.full(2, 0.1), z, z, z)
    out = price_break_even(base, lev, model, 0)
    assert len(out.crossings) == 2 and out.gains_below is False
    middle = sum(out.crossings) / 2
    assert price_effect(base, lev, model, 0, middle) > 0


def test_no_break_even_when_the_price_rise_gains_at_any_reaction() -> None:
    """Every rented day costs more than it brings, so fewer days and a better price both help."""
    one = np.array([[100.0]])
    base = Baseline(np.array([0]), one, one, one * 10, one, 0 * one, 0 * one, 0 * one)
    model = Model(np.array([-0.5]), np.zeros((1, 1)), 0.0, 0.92)
    z = np.zeros(1)
    out = price_break_even(base, Levers(np.array([0.1]), z, z, z), model, 0)
    assert out.crossings == () and out.gains_below is True


def test_nothing_rented_has_no_sign() -> None:
    zero = np.zeros((1, 1))
    base = Baseline(np.array([0]), zero + 5, zero, zero)
    model = Model(np.array([-0.5]), np.zeros((1, 1)), 0.0, None)
    z = np.zeros(1)
    out = price_break_even(base, Levers(np.array([0.1]), z, z, z), model, 0)
    assert out.crossings == () and out.gains_below is None


def test_a_group_needs_one_price_change() -> None:
    base, z = _base(1), np.zeros(3)
    with pytest.raises(EngineError):
        price_break_even(base, Levers(np.array([0.1, 0.2, 0.0]), z, z, z), MODEL, 0)
    with pytest.raises(EngineError):
        price_break_even(base, Levers(np.array([0.1, 0.1, 0.0]), z, z, z), MODEL, 1)
