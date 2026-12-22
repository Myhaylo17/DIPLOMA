"""LMDI-I: exactness, order invariance, additivity over segments, zeros and the log mean."""

from __future__ import annotations

import itertools
import math
from decimal import Decimal, getcontext

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine import lmdi
from kpitree.engine.lmdi import DELTA, RESIDUAL_RTOL, decompose, log_mean

FACTORS = ("A", "U", "S", "P")


@st.composite
def panels(
    draw: st.DrawFn,
    *,
    zeros: bool = False,
    negatives: bool = False,
    n_factors: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Two factor matrices (segments x factors) on realistic magnitudes (1e-2 .. 1e6)."""
    n_seg = draw(st.integers(1, 8))
    n_fac = n_factors or draw(st.integers(1, 5))
    value = st.floats(1e-2, 1e6, allow_nan=False, allow_infinity=False)
    x0 = np.array(draw(st.lists(value, min_size=n_seg * n_fac, max_size=n_seg * n_fac)))
    x1 = np.array(draw(st.lists(value, min_size=n_seg * n_fac, max_size=n_seg * n_fac)))
    x0, x1 = x0.reshape(n_seg, n_fac), x1.reshape(n_seg, n_fac)
    if zeros:
        cells = st.tuples(st.integers(0, 1), st.integers(0, n_seg - 1), st.integers(0, n_fac - 1))
        for period, i, k in draw(st.lists(cells, max_size=n_seg)):
            (x0 if period == 0 else x1)[i, k] = 0.0
    if negatives:
        for k in draw(st.lists(st.integers(0, n_fac - 1), max_size=n_fac, unique=True)):
            x0[:, k], x1[:, k] = -x0[:, k], -x1[:, k]  # same sign in both periods
    return x0, x1


def factor_names(n: int) -> tuple[str, ...]:
    return tuple(f"f{k}" for k in range(n))


def naive_lmdi(x0: np.ndarray, x1: np.ndarray) -> np.ndarray:
    """The KB §4.2 formula written out with ``math`` (positive inputs only)."""
    out = np.zeros_like(x0)
    for i in range(x0.shape[0]):
        a, b = math.prod(x1[i]), math.prod(x0[i])
        # equal up to rounding: L(a, a) = a (the closed form would divide by ~0)
        close = math.isclose(a, b, rel_tol=1e-12)
        weight = (a + b) / 2 if close else (a - b) / (math.log(a) - math.log(b))
        for k in range(x0.shape[1]):
            out[i, k] = weight * math.log(x1[i, k] / x0[i, k])
    return out


def substitution_bound(x0: np.ndarray, x1: np.ndarray) -> float:
    """How far replacing zeros by delta moves the segment values (the delta-mode residual)."""
    y0, y1 = np.where(x0 == 0, DELTA, x0), np.where(x1 == 0, DELTA, x1)
    return float(
        np.abs(y0.prod(axis=1) - x0.prod(axis=1)).sum()
        + np.abs(y1.prod(axis=1) - x1.prod(axis=1)).sum()
    )


@settings(max_examples=300)
@given(panels())
def test_effects_add_up_to_the_change_and_match_the_formula(
    p: tuple[np.ndarray, np.ndarray],
) -> None:
    x0, x1 = p
    d = decompose(x0, x1, factor_names(x0.shape[1]))
    assert d.decomposed.all()
    assert d.relative_residual <= RESIDUAL_RTOL
    np.testing.assert_allclose(d.effects, naive_lmdi(x0, x1), rtol=1e-9, atol=1e-9 * d.scale)


@settings(max_examples=200)
@given(panels(n_factors=4, zeros=True, negatives=True))
def test_effects_do_not_depend_on_the_order_of_factors(p: tuple[np.ndarray, np.ndarray]) -> None:
    x0, x1 = p
    for mode in lmdi.ZERO_MODES:
        ref = decompose(x0, x1, FACTORS, mode)
        for order in itertools.permutations(range(4)):  # all 24
            got = decompose(x0[:, order], x1[:, order], [FACTORS[k] for k in order], mode)
            np.testing.assert_allclose(
                got.effects, ref.effects[:, order], rtol=1e-12, atol=1e-12 * ref.scale
            )
            # a product in another order may differ in the last bit
            np.testing.assert_allclose(got.entry_exit, ref.entry_exit, rtol=1e-15)


@settings(max_examples=200)
@given(panels(zeros=True, negatives=True), st.data())
def test_decomposition_is_additive_over_segments(
    p: tuple[np.ndarray, np.ndarray], data: st.DataObject
) -> None:
    x0, x1 = p
    names = factor_names(x0.shape[1])
    full = decompose(x0, x1, names)
    subset = data.draw(st.lists(st.integers(0, x0.shape[0] - 1), min_size=1, unique=True))
    part = decompose(x0[subset], x1[subset], names)
    np.testing.assert_array_equal(part.effects, full.effects[subset])
    np.testing.assert_array_equal(part.entry_exit, full.entry_exit[subset])


@settings(max_examples=300)
@given(panels(zeros=True, negatives=True))
def test_residual_is_zero_in_both_modes_with_zeros_and_negatives(
    p: tuple[np.ndarray, np.ndarray],
) -> None:
    x0, x1 = p
    names = factor_names(x0.shape[1])
    entry_exit = decompose(x0, x1, names, "entry_exit")
    assert entry_exit.relative_residual <= RESIDUAL_RTOL
    delta = decompose(x0, x1, names, "delta")
    # The delta residual is the substitution itself, bounded as Ang & Liu (2007) state.
    assert abs(delta.residual) <= RESIDUAL_RTOL * delta.scale + 2 * substitution_bound(x0, x1)


def test_entry_and_exit_segments_are_reported_whole() -> None:
    x0 = np.array([[2.0, 3.0], [0.0, 5.0], [1.0, 4.0], [0.0, 0.0]])
    x1 = np.array([[4.0, 3.0], [1.0, 5.0], [0.0, 4.0], [0.0, 7.0]])
    d = decompose(x0, x1, ("q", "p"))
    assert d.decomposed.tolist() == [True, False, False, False]
    assert d.entry_exit.tolist() == [0.0, 5.0, -4.0, 0.0]  # entry, exit, absent in both
    assert d.effects[1:].tolist() == [[0.0, 0.0]] * 3
    assert d.effects[0, 1] == 0.0 and d.effects[0, 0] == pytest.approx(6.0)
    assert d.residual == pytest.approx(0.0, abs=1e-12)


def test_delta_mode_decomposes_an_entering_segment_and_stays_negligible() -> None:
    # Car-rental magnitudes: A = 30,000 days, U = 0.6, S = 0 -> 0.05, P = 1,200 UAH per day.
    x0 = np.array([[30_000.0, 0.6, 0.0, 1_200.0]])
    x1 = np.array([[30_000.0, 0.6, 0.05, 1_200.0]])
    d = decompose(x0, x1, FACTORS, "delta")
    assert d.decomposed.tolist() == [True] and d.entry_exit.tolist() == [0.0]
    substituted_v0 = 30_000.0 * 0.6 * DELTA * 1_200.0  # 0.00216 UAH
    # all of the change is mix, measured from the substituted base value
    assert d.effects[0].tolist()[:2] == [0.0, 0.0] and d.effects[0, 3] == 0.0
    assert d.effects[0, 2] == pytest.approx(1_080_000.0 - substituted_v0, rel=1e-14)
    assert d.residual == pytest.approx(substituted_v0, rel=1e-6)  # "Residual: 0.00 UAH"


def test_a_sign_change_cannot_be_decomposed_in_either_mode() -> None:
    x0, x1 = np.array([[2.0, -1.0]]), np.array([[2.0, 3.0]])
    for mode in lmdi.ZERO_MODES:
        d = decompose(x0, x1, ("a", "b"), mode)
        assert d.decomposed.tolist() == [False] and d.entry_exit.tolist() == [8.0]


def test_negative_values_of_equal_sign_follow_the_generalised_log_mean() -> None:
    x0, x1 = np.array([[2.0, -10.0]]), np.array([[3.0, -12.0]])
    d = decompose(x0, x1, ("q", "p"))
    v0, v1 = -20.0, -36.0
    weight = (v1 - v0) / (math.log(36.0) - math.log(20.0))
    np.testing.assert_allclose(d.effects[0], [weight * math.log(1.5), weight * math.log(1.2)])
    assert d.residual == pytest.approx(0.0, abs=1e-12)


def _reference_log_mean(a: float, b: float) -> float:
    getcontext().prec = 60
    da, db = Decimal(a), Decimal(b)
    if da == db:
        return a
    return float((da - db) / (da.ln() - db.ln()))


@settings(max_examples=300)
@given(
    st.floats(1e-6, 1e12),
    st.one_of(st.floats(-1e-3, 1e-3), st.floats(-0.9, 9.0), st.just(0.0), st.floats(-1e-12, 1e-12)),
)
def test_log_mean_is_accurate_including_near_equal_arguments(a: float, x: float) -> None:
    b = a * (1.0 + x)
    if b <= 0:
        return
    got = float(log_mean(np.array([a]), np.array([b]))[0])
    assert got == pytest.approx(_reference_log_mean(a, b), rel=1e-14)


def test_log_mean_of_equal_values_is_the_value_and_symmetric() -> None:
    a = np.array([5.0, -7.5, 1e9])
    np.testing.assert_array_equal(log_mean(a, a), a)
    b = np.array([6.0, -2.0, 3e9])
    np.testing.assert_allclose(log_mean(a, b), log_mean(b, a), rtol=1e-15)


@pytest.mark.parametrize(
    ("a", "b"), [([0.0], [1.0]), ([1.0], [-1.0]), ([np.inf], [1.0]), ([np.nan], [1.0])]
)
def test_log_mean_rejects_zero_mixed_signs_and_non_finite(a: list[float], b: list[float]) -> None:
    with pytest.raises(EngineError):
        log_mean(np.array(a), np.array(b))


@pytest.mark.parametrize(
    ("x0", "x1", "names", "mode"),
    [
        (np.ones((2, 2)), np.ones((2, 3)), ("a", "b"), "entry_exit"),
        (np.ones((2, 2)), np.ones((2, 2)), ("a", "a"), "entry_exit"),
        (np.ones((2, 2)), np.ones((2, 2)), ("a",), "entry_exit"),
        (np.ones((2, 2)), np.full((2, 2), np.nan), ("a", "b"), "entry_exit"),
        (np.ones((2, 2)), np.ones((2, 2)), ("a", "b"), "zero"),
    ],
)
def test_malformed_input_is_rejected(
    x0: np.ndarray, x1: np.ndarray, names: tuple[str, ...], mode: str
) -> None:
    with pytest.raises(EngineError):
        decompose(x0, x1, names, mode)  # type: ignore[arg-type]


def test_no_floating_point_warnings_on_zeros() -> None:
    x0 = np.array([[0.0, 0.0, 0.0], [1.0, 2.0, 3.0]])
    x1 = np.array([[0.0, 4.0, 0.0], [0.0, 2.0, 3.0]])
    with np.errstate(all="raise"):
        for mode in lmdi.ZERO_MODES:
            decompose(x0, x1, ("a", "b", "c"), mode)
