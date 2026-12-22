"""Laspeyres, Paasche, sequential substitution and Shapley against hand values and LMDI."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine import baselines
from kpitree.engine.lmdi import RESIDUAL_RTOL, decompose

X0 = np.array([[2.0, 3.0]])
X1 = np.array([[4.0, 6.0]])


@st.composite
def panels(draw: st.DrawFn, n_factors: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    n_seg = draw(st.integers(1, 6))
    n_fac = n_factors or draw(st.integers(1, 5))
    value = st.one_of(st.just(0.0), st.floats(1e-2, 1e6))
    size = n_seg * n_fac
    x0 = np.array(draw(st.lists(value, min_size=size, max_size=size))).reshape(n_seg, n_fac)
    x1 = np.array(draw(st.lists(value, min_size=size, max_size=size))).reshape(n_seg, n_fac)
    return x0, x1


def path_scale(x0: np.ndarray, x1: np.ndarray) -> float:
    """Sum over segments of the largest |V_i| along any substitution path.

    Shapley and sequential substitution difference these intermediate values, so their float64
    rounding is relative to this magnitude, not to the end points (it can be much larger when a
    factor is zero in one period and large in the other).
    """
    n = x0.shape[1]
    at_t = [np.array([bool(m >> j & 1) for j in range(n)]) for m in range(1 << n)]
    mixes = np.stack([np.where(t[None, :], x1, x0).prod(axis=1) for t in at_t])
    return float(np.abs(mixes).max(axis=0).sum())


def names(n: int) -> tuple[str, ...]:
    return tuple(f"f{k}" for k in range(n))


def test_hand_values_of_laspeyres_and_paasche() -> None:
    las = baselines.laspeyres(X0, X1, ("q", "p"))
    assert las.effects.tolist() == [[6.0, 6.0]] and las.residual == 6.0  # interaction left
    pas = baselines.paasche(X0, X1, ("q", "p"))
    assert pas.effects.tolist() == [[12.0, 12.0]] and pas.residual == -6.0
    assert las.total_change == pas.total_change == 18.0


def test_sequential_substitution_depends_on_the_path() -> None:
    first_q = baselines.sequential(X0, X1, ("q", "p"), order=(0, 1))
    first_p = baselines.sequential(X0, X1, ("q", "p"), order=(1, 0))
    assert first_q.effects.tolist() == [[6.0, 12.0]] and first_q.residual == 0.0
    assert first_p.effects.tolist() == [[12.0, 6.0]] and first_p.residual == 0.0


def test_shapley_of_two_factors_is_the_mean_of_laspeyres_and_paasche() -> None:
    sh = baselines.shapley(X0, X1, ("q", "p"))
    assert sh.effects.tolist() == [[9.0, 9.0]] and sh.residual == 0.0


@settings(max_examples=200)
@given(panels())
def test_shapley_is_exact_and_equals_the_mean_over_all_orders(
    p: tuple[np.ndarray, np.ndarray],
) -> None:
    x0, x1 = p
    n = x0.shape[1]
    sh = baselines.shapley(x0, x1, names(n))
    assert abs(sh.residual) <= RESIDUAL_RTOL * path_scale(x0, x1)
    orders = list(itertools.permutations(range(n)))
    mean = sum(baselines.sequential(x0, x1, names(n), order=o).effects for o in orders) / len(
        orders
    )
    np.testing.assert_allclose(sh.effects, mean, rtol=1e-9, atol=1e-9 * path_scale(x0, x1))


@settings(max_examples=200)
@given(panels(n_factors=4))
def test_laspeyres_and_paasche_leave_the_interaction_as_residual(
    p: tuple[np.ndarray, np.ndarray],
) -> None:
    x0, x1 = p
    for method in (baselines.laspeyres, baselines.paasche):
        r = method(x0, x1, names(4))
        assert r.effects.sum() + r.residual == pytest.approx(
            r.total_change, abs=1e-9 * path_scale(x0, x1)
        )


@settings(max_examples=100)
@given(panels(n_factors=4))
def test_shapley_and_lmdi_do_not_depend_on_factor_order_but_sequential_does(
    p: tuple[np.ndarray, np.ndarray],
) -> None:
    x0, x1 = p
    ref = baselines.shapley(x0, x1, names(4))
    for order in itertools.permutations(range(4)):
        got = baselines.shapley(x0[:, order], x1[:, order], names(4))
        np.testing.assert_allclose(
            got.effects, ref.effects[:, order], rtol=1e-9, atol=1e-9 * path_scale(x0, x1)
        )
    spread = baselines.order_spread(x0, x1, names(4), "shapley") * ref.scale
    assert spread <= 1e-9 * path_scale(x0, x1)
    assert baselines.order_spread(x0, x1, names(4), "lmdi") <= 1e-9


def test_order_spread_of_sequential_substitution_is_reported() -> None:
    x0 = np.array([[2.0, 3.0, 1.0, 1.0]])
    x1 = np.array([[4.0, 6.0, 1.0, 1.0]])
    # the q effect is 6 or 12 depending on the order: spread 6 relative to scale 30
    assert baselines.order_spread(x0, x1, names(4), "sequential") == pytest.approx(6.0 / 30.0)


def test_lmdi_and_shapley_agree_for_a_small_change() -> None:
    x0 = np.array([[100.0, 0.6, 0.2, 1_000.0], [100.0, 0.6, 0.8, 800.0]])
    x1 = x0 * np.array([1.001, 0.999, 1.0, 1.002])
    lm = decompose(x0, x1, names(4)).effects
    sh = baselines.shapley(x0, x1, names(4)).effects
    np.testing.assert_allclose(lm, sh, rtol=1e-5)


def test_bad_order_and_too_many_factors_are_rejected() -> None:
    with pytest.raises(EngineError):
        baselines.sequential(X0, X1, ("q", "p"), order=(0, 0))
    wide = np.ones((1, baselines.MAX_SHAPLEY_FACTORS + 1))
    with pytest.raises(EngineError):
        baselines.shapley(wide, wide, names(wide.shape[1]))
