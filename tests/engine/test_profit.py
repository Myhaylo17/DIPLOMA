"""Factors from measures and the additive profit decomposition (KB §4.1).

Profit is never log-decomposed: dProfit = dRevenue - dVariableCosts - dFixedCosts, and each
component, which is non-negative, gets its own LMDI with its own factors.
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine import composite, factors
from kpitree.engine.factors import FactorSpec, ProductSpec, Term
from kpitree.engine.lmdi import RESIDUAL_RTOL, ZERO_MODES

SEG, TOT = "segment", "total"
CAPACITY = FactorSpec("capacity", Term("available_days", TOT))
UTILIZATION = FactorSpec("utilization", Term("rented_days", TOT), Term("available_days", TOT))
DEMAND_MIX = FactorSpec("demand_mix", Term("rented_days", SEG), Term("rented_days", TOT))
PRICE = FactorSpec("price", Term("revenue", SEG), Term("rented_days", SEG))
VARIABLE_RATE = FactorSpec("variable_rate", Term("variable_costs", SEG), Term("rented_days", SEG))
FLEET_MIX = FactorSpec("fleet_mix", Term("available_days", SEG), Term("available_days", TOT))
OVERHEAD_RATE = FactorSpec("overhead_rate", Term("fixed_costs", SEG), Term("available_days", SEG))
REVENUE = ProductSpec("revenue", "revenue", (CAPACITY, UTILIZATION, DEMAND_MIX, PRICE))
VARIABLE = ProductSpec(
    "variable_costs", "variable_costs", (CAPACITY, UTILIZATION, DEMAND_MIX, VARIABLE_RATE)
)
FIXED = ProductSpec("fixed_costs", "fixed_costs", (CAPACITY, FLEET_MIX, OVERHEAD_RATE))
PROFIT = ((REVENUE, 1), (VARIABLE, -1), (FIXED, -1))

Measures = dict[str, np.ndarray]


def measures(
    available: list[float],
    rented: list[float],
    price: list[float],
    rate: list[float],
    overhead: list[float],
) -> Measures:
    a, r = np.array(available), np.array(rented)
    return {
        "available_days": a,
        "rented_days": r,
        "revenue": r * np.array(price),
        "variable_costs": r * np.array(rate),
        "fixed_costs": a * np.array(overhead),
    }


def profit_of(m: Measures) -> float:
    return float(m["revenue"].sum() - m["variable_costs"].sum() - m["fixed_costs"].sum())


def money(high: float) -> st.SearchStrategy[float]:
    """0 or at least one cent, as money in gold is (no subnormal rates)."""
    return st.one_of(st.just(0.0), st.floats(0.01, high))


# Division by zero, 0/0 and overflow must not happen; underflow of tiny products is harmless.
STRICT: dict[str, str] = {"divide": "raise", "invalid": "raise", "over": "raise"}


@st.composite
def periods(draw: st.DrawFn) -> tuple[Measures, Measures]:
    """Two periods of segment measures: idle segments, absent segments, losses included."""
    n = draw(st.integers(1, 8))

    def period() -> Measures:
        available, rented, price, rate, overhead = [], [], [], [], []
        for _ in range(n):
            kind = draw(st.sampled_from(["normal", "idle", "absent"]))
            a = 0.0 if kind == "absent" else draw(st.floats(1.0, 1e4))
            u = draw(st.floats(0.01, 1.0)) if kind == "normal" else 0.0
            available.append(a)
            rented.append(a * u)
            price.append(draw(st.floats(100.0, 1e4)))
            rate.append(draw(money(3e3)))
            overhead.append(draw(money(2e4)))  # large overhead -> negative margin
        return measures(available, rented, price, rate, overhead)

    return period(), period()


def profit_decomposition(m0: Measures, m1: Measures, mode: str) -> composite.CompositeDecomposition:
    terms = [
        composite.Component(spec.metric, sign, factors.decompose_product(spec, m0, m1, mode))  # type: ignore[arg-type]
        for spec, sign in PROFIT
    ]
    return composite.combine("profit", terms)


def test_product_specs_telescope_to_their_measure() -> None:
    for spec in (REVENUE, VARIABLE, FIXED):
        factors.check_telescopes(spec)
    broken = ProductSpec("revenue", "revenue", (CAPACITY, UTILIZATION, PRICE))  # no mix
    with pytest.raises(EngineError, match="telescope"):
        factors.check_telescopes(broken)


@settings(max_examples=300, deadline=None)
@given(periods())
def test_profit_residual_is_zero_in_both_modes(p: tuple[Measures, Measures]) -> None:
    m0, m1 = p
    with np.errstate(**STRICT):
        for mode in ZERO_MODES:
            d = profit_decomposition(m0, m1, mode)
            assert d.total_change == pytest.approx(
                profit_of(m1) - profit_of(m0), abs=1e-9 * d.scale
            )
            assert d.relative_residual <= RESIDUAL_RTOL


@settings(max_examples=200, deadline=None)
@given(periods())
def test_profit_effects_are_signed_sums_of_component_effects(p: tuple[Measures, Measures]) -> None:
    m0, m1 = p
    d = profit_decomposition(m0, m1, "entry_exit")
    assert d.factors == (
        "capacity",
        "utilization",
        "demand_mix",
        "price",
        "variable_rate",
        "fleet_mix",
        "overhead_rate",
    )
    rev, var, fix = (c.decomposition for c in d.components)
    col = d.factors.index
    np.testing.assert_allclose(
        d.effects[:, col("capacity")], rev.effects[:, 0] - var.effects[:, 0] - fix.effects[:, 0]
    )
    np.testing.assert_allclose(
        d.effects[:, col("demand_mix")], rev.effects[:, 2] - var.effects[:, 2]
    )
    np.testing.assert_allclose(d.effects[:, col("fleet_mix")], -fix.effects[:, 1])  # kept apart
    np.testing.assert_allclose(d.effects[:, col("price")], rev.effects[:, 3])
    np.testing.assert_allclose(d.entry_exit, rev.entry_exit - var.entry_exit - fix.entry_exit)


@pytest.mark.parametrize("mode", ZERO_MODES)
@pytest.mark.parametrize("idle_in", ["both", "base", "comparison"])
def test_a_segment_with_fleet_but_no_rentals_needs_no_division_by_zero(
    mode: str, idle_in: str
) -> None:
    # Segment 1 has available days and fixed costs but no rentals: R_1 = Rev_1 = VC_1 = 0.
    busy = measures(
        [900.0, 300.0], [600.0, 120.0], [1_200.0, 900.0], [150.0, 100.0], [700.0, 650.0]
    )
    idle = measures([900.0, 300.0], [600.0, 0.0], [1_200.0, 900.0], [150.0, 100.0], [700.0, 650.0])
    m0 = idle if idle_in in ("both", "base") else busy
    m1 = idle if idle_in in ("both", "comparison") else busy
    with np.errstate(**STRICT):
        x = factors.factor_matrix(VARIABLE, idle)
        assert x[1].tolist()[2:] == [0.0, 0.0]  # S_1 = 0 and c_1 = 0, not 0/0
        d = profit_decomposition(m0, m1, mode)
    assert d.relative_residual <= RESIDUAL_RTOL
    assert abs(d.residual) < 0.005
    fixed = d.components[2].decomposition
    assert fixed.decomposed[1]  # fixed costs of the idle segment are decomposed as usual
    if idle_in == "both":
        assert d.components[0].decomposition.entry_exit[1] == 0.0
        assert d.components[0].decomposition.effects[1].tolist() == [0.0] * 4


def test_negative_profit_and_a_sign_change_of_profit_are_decomposed() -> None:
    # Loss in the base period, gain in the comparison period: no log of profit is taken.
    m0 = measures([1_000.0], [300.0], [1_000.0], [200.0], [400.0])  # 300k - 60k - 400k = -160k
    m1 = measures([1_000.0], [700.0], [1_000.0], [200.0], [400.0])  # 700k - 140k - 400k = +160k
    assert profit_of(m0) < 0 < profit_of(m1)
    for mode in ZERO_MODES:
        d = profit_decomposition(m0, m1, mode)
        assert d.total_change == pytest.approx(320_000.0)
        assert d.residual == pytest.approx(0.0, abs=1e-6)
        effects = dict(zip(d.factors, d.effects.sum(axis=0), strict=True))
        assert effects["utilization"] == pytest.approx(320_000.0, rel=1e-12)
        assert effects["price"] == effects["capacity"] == 0.0


def test_factors_must_reproduce_their_measure() -> None:
    m = measures([100.0], [0.0], [1_000.0], [0.0], [10.0])
    m["revenue"] = np.array([5.0])  # revenue without rented days
    with pytest.raises(EngineError, match="reproduce"):
        factors.decompose_product(REVENUE, m, m, "entry_exit")


def test_combine_rejects_misaligned_components() -> None:
    m2 = measures([1.0, 2.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0])
    m1 = measures([1.0], [1.0], [1.0], [1.0], [1.0])
    a = composite.Component("revenue", 1, factors.decompose_product(REVENUE, m2, m2, "entry_exit"))
    b = composite.Component(
        "fixed_costs", -1, factors.decompose_product(FIXED, m1, m1, "entry_exit")
    )
    with pytest.raises(EngineError):
        composite.combine("profit", [a, b])


@pytest.mark.parametrize("mode", ZERO_MODES)
def test_a_fleet_only_segment_that_starts_renting_moves_demand_mix_not_price(mode: str) -> None:
    # Segment 1 has fleet but no rentals in the base period; its price there is undefined.
    m0 = measures([900.0, 300.0], [600.0, 0.0], [1_200.0, 0.0], [150.0, 0.0], [700.0, 650.0])
    m1 = measures([900.0, 300.0], [600.0, 60.0], [1_200.0, 1_200.0], [150.0, 100.0], [700.0, 650.0])
    for spec in (REVENUE, VARIABLE):
        d = factors.decompose_product(spec, m0, m1, mode)  # type: ignore[arg-type]
        rate = d.factors.index("price" if spec is REVENUE else "variable_rate")
        assert d.effects[:, rate].tolist() == [0.0, 0.0]
        assert d.relative_residual <= RESIDUAL_RTOL
        if mode == "delta":
            assert d.decomposed.all()
            mix = d.factors.index("demand_mix")
            # all of segment 1's change is mix; utilization and mix of segment 0 share the rest
            assert d.effects[1].sum() == pytest.approx(d.v1[1] - d.v0[1], rel=1e-12)
            assert d.effects[1, mix] != 0.0
        else:
            assert d.entry_exit.tolist() == [0.0, d.v1[1]]


def test_factor_inputs_feed_lmdi_and_reproduce_the_segment_values() -> None:
    m0 = measures([100, 50, 0], [60, 20, 0], [10, 20, 0], [2, 3, 0], [1, 1, 0])
    m1 = measures([110, 40, 30], [70, 10, 15], [11, 19, 12], [2, 3, 4], [1, 1, 1])
    x0, x1 = factors.factor_inputs(REVENUE, m0, m1)
    assert x0.shape == x1.shape == (3, 4)
    np.testing.assert_allclose(x0.prod(axis=1), m0["revenue"], atol=1e-9)
    np.testing.assert_allclose(x1.prod(axis=1), m1["revenue"], atol=1e-9)
    direct = factors.decompose_product(REVENUE, m0, m1, "entry_exit")
    from kpitree.engine.lmdi import decompose

    again = decompose(x0, x1, REVENUE.factor_ids, "entry_exit")
    np.testing.assert_array_equal(direct.effects, again.effects)
