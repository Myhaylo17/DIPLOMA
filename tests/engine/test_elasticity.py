"""Fixed-effects elasticity estimation on synthetic panels with known elasticities."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.elasticity import Panel, estimate_elasticity, group_index

TRUE = np.array([-1.3, -0.9, -0.7])


def _panel(seed: int, sigma: float = 0.05, n_seg: int = 30, n_month: int = 24) -> Panel:
    rng = np.random.default_rng(seed)
    seg = np.repeat(np.arange(n_seg), n_month)
    per = np.tile(np.arange(n_month), n_seg)
    grp = seg % TRUE.size
    alpha = rng.normal(6, 0.5, n_seg)[seg]
    gamma = np.sin(np.arange(n_month) / 2)[per] * 0.3
    # stepwise tariff changes inside each segment
    steps = rng.normal(0, 0.06, (n_seg, n_month)).cumsum(axis=1) * (
        rng.random((n_seg, n_month)) < 0.3
    )
    ln_p = np.log(rng.uniform(1000, 3000, n_seg))[seg] + steps.ravel()
    ln_r = alpha + gamma + TRUE[grp] * ln_p + rng.normal(0, sigma, seg.size)
    return Panel(
        segment=seg.astype(np.int64),
        period=per.astype(np.int64),
        group=grp.astype(np.int64),
        quantity=np.exp(ln_r),
        price=np.exp(ln_p),
        groups=("A", "B", "C"),
    )


def test_exact_data_recover_elasticity() -> None:
    fit = estimate_elasticity(_panel(0, sigma=0.0))
    np.testing.assert_allclose(fit.estimate, TRUE, atol=1e-8)
    assert fit.sigma < 1e-8
    assert fit.n_cells == 30 * 24 and fit.n_clusters == 30 and fit.n_periods == 24


@settings(max_examples=15, deadline=None)
@given(seed=st.integers(0, 2**31))
def test_noisy_data_estimate_near_truth(seed: int) -> None:
    fit = estimate_elasticity(_panel(seed))
    lo, hi = fit.interval(0.95)
    assert np.all(lo < hi)
    # 0.2 is several sampling sd in this design: a miss is a bias, not bad luck
    assert np.all(np.abs(fit.estimate - TRUE) < 0.2)
    assert fit.sigma == pytest.approx(0.05, rel=0.25)
    np.testing.assert_allclose(fit.cov, fit.cov.T)


def test_coverage_over_many_panels() -> None:
    """Share of 95 % intervals that cover the truth over 60 panels x 3 groups.

    Cluster-robust errors with 10 clusters per group are too small (the known few-clusters
    effect), so coverage is below 0.95; the bound checks it does not fall far below.
    """
    hits = 0
    for seed in range(60):
        lo, hi = estimate_elasticity(_panel(seed)).interval(0.95)
        hits += int(np.sum((lo <= TRUE) & (hi >= TRUE)))
    assert hits / 180 >= 0.82


def test_zero_cells_are_dropped_and_counted() -> None:
    p = _panel(1)
    q = p.quantity.copy()
    q[:5] = 0.0
    fit = estimate_elasticity(Panel(p.segment, p.period, p.group, q, p.price, p.groups))
    assert fit.n_dropped == 5 and fit.n_cells == p.quantity.size - 5


def test_price_range_is_net_of_fixed_effects() -> None:
    p = _panel(2)
    fit = estimate_elasticity(p)
    assert np.all(fit.log_price_low < 0) and np.all(fit.log_price_high > 0)
    # a common shift of every price (inflation) and a level per segment do not widen the range
    shifted = p.price * np.exp(0.02 * p.period + 0.5 * (p.segment % 4))
    moved = estimate_elasticity(Panel(p.segment, p.period, p.group, p.quantity, shifted, p.groups))
    np.testing.assert_allclose(moved.log_price_low, fit.log_price_low, atol=1e-9)
    np.testing.assert_allclose(moved.log_price_high, fit.log_price_high, atol=1e-9)


def test_no_price_variation_is_not_identified() -> None:
    p = _panel(3)
    flat = np.exp(np.log(p.price).reshape(30, 24)[:, :1].repeat(24, axis=1).ravel())
    with pytest.raises(EngineError, match="not identified"):
        estimate_elasticity(Panel(p.segment, p.period, p.group, p.quantity, flat, p.groups))


def test_rejects_inconsistent_panels() -> None:
    p = _panel(4)
    g = p.group.copy()
    g[0] = (g[0] + 1) % 3
    with pytest.raises(EngineError, match="exactly one group"):
        estimate_elasticity(Panel(p.segment, p.period, g, p.quantity, p.price, p.groups))
    with pytest.raises(EngineError, match="equal length"):
        estimate_elasticity(Panel(p.segment[1:], p.period, p.group, p.quantity, p.price, p.groups))
    with pytest.raises(EngineError, match="without usable cells"):
        estimate_elasticity(
            Panel(p.segment, p.period, p.group, p.quantity, p.price, ("A", "B", "C", "D"))
        )


def test_group_index() -> None:
    np.testing.assert_array_equal(group_index(["B", "A", "B"], ["A", "B"]), [1, 0, 1])
    with pytest.raises(EngineError):
        group_index(["Z"], ["A"])


def test_group_period_effects_absorb_a_group_specific_demand_shift() -> None:
    """A demand shift in one group that coincides with its price rise biases the KB model only."""
    p = _panel(5, sigma=0.0)
    late = p.period >= 12
    hit = (p.group == 0) & late
    price = np.where(hit, p.price * 1.08, p.price)
    quantity = p.quantity * np.where(hit, 1.08 ** TRUE[0] * 1.2, 1.0)
    shifted = Panel(p.segment, p.period, p.group, quantity, price, p.groups)
    kb = estimate_elasticity(shifted)
    by_group = estimate_elasticity(shifted, time_effects="group_period")
    assert kb.estimate[0] - TRUE[0] > 0.1  # biased towards zero, as SUV on tier S
    np.testing.assert_allclose(by_group.estimate, TRUE, atol=1e-8)
    assert by_group.n_periods == 24


def test_residual_correlations_detect_persistent_noise() -> None:
    iid = estimate_elasticity(_panel(6, sigma=0.1))
    assert abs(iid.residual_lag1) < 0.15 and abs(iid.residual_cross) < 0.1
    p = _panel(6, sigma=0.0)
    rng = np.random.default_rng(6)
    walk = rng.normal(0, 0.1, (30, 24)).cumsum(axis=1).ravel()  # persistent within segment
    q = p.quantity * np.exp(walk)
    persistent = estimate_elasticity(Panel(p.segment, p.period, p.group, q, p.price, p.groups))
    assert persistent.residual_lag1 > 0.5


def _thin(seed: int, groups: int, rho: float = 0.0) -> Panel:
    """One segment per group, 24 months, elasticity -1.3; AR(1) prices and noise."""
    rng = np.random.default_rng(seed)
    n = 24

    def series(sd: float) -> np.ndarray:
        z = rng.normal(0, 1, (groups, n))
        for t in range(1, n):
            z[:, t] = rho * z[:, t - 1] + np.sqrt(1 - rho**2) * z[:, t]
        return sd * z.ravel()

    seg = np.repeat(np.arange(groups), n)
    per = np.tile(np.arange(n), groups)
    ln_p = 3 + series(0.05)
    ln_r = 5 + rng.normal(0, 0.1, n)[per] - 1.3 * ln_p + series(0.1)
    names = tuple(map(str, range(groups)))
    return Panel(seg, per, seg.copy(), np.exp(ln_r), np.exp(ln_p), names)


@settings(max_examples=25, deadline=None)
@given(seed=st.integers(0, 2**31), groups=st.integers(2, 6), rho=st.sampled_from([0.0, 0.6]))
def test_serial_errors_are_positive_for_any_number_of_segments(
    seed: int, groups: int, rho: float
) -> None:
    panel = _thin(seed, groups, rho)
    serial = estimate_elasticity(panel, standard_errors="serial")
    assert np.linalg.eigvalsh(serial.cov).min() > 0
    np.testing.assert_array_equal(serial.cov, serial.cov.T)
    np.testing.assert_allclose(serial.estimate, estimate_elasticity(panel).estimate, atol=1e-10)


@pytest.mark.parametrize(("groups", "rho"), [(2, 0.0), (4, 0.0), (4, 0.6), (10, 0.6)])
def test_serial_errors_cover_the_truth_with_one_segment_per_group(groups: int, rho: float) -> None:
    """Nominal 0.95; the cluster errors cover it in less than 0.70 of these panels."""
    hits = {"serial": 0, "cluster": 0}
    for seed in range(100):
        for kind in ("serial", "cluster"):
            with np.errstate(invalid="ignore"):  # a negative variance of the cluster errors
                fit = estimate_elasticity(_thin(seed, groups, rho), standard_errors=kind)
                lo, hi = fit.interval(0.95)
                hits[kind] += int(np.sum((lo <= -1.3) & (hi >= -1.3)))
    assert hits["serial"] / (100 * groups) >= 0.85
    assert hits["cluster"] / (100 * groups) < 0.70
