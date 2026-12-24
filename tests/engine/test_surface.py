"""Surface of the What-If engine: a grid of levers equals ``point_delta`` cell by cell, and the
break-even line of a grid (ADR-0022 F2)."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.whatif import (
    Baseline,
    LeverGrid,
    Levers,
    Model,
    point_delta,
    sign_tolerance,
    surface_deltas,
    zero_contour,
)

S, T = 4, 3
Segments = tuple[float, ...]


def _baseline(seed: int = 0, with_costs: bool = True) -> Baseline:
    rng = np.random.default_rng(seed)
    available = rng.uniform(200, 400, size=(S, T))
    rented = available * rng.uniform(0.4, 0.97, size=(S, T))  # some months above the cap
    rented[2, 1] = 0.0
    price = rng.uniform(1000, 3000, size=(S, 1))
    return Baseline(
        group=np.array([0, 0, 1, 1], dtype=np.int64),
        available=available,
        rented=rented,
        revenue=rented * price,
        unit_cost=rng.uniform(40, 80, size=(S, T)) if with_costs else None,
        revenue_share=np.full((S, T), 0.06) if with_costs else None,
        fixed_rate=rng.uniform(300, 500, size=(S, T)) if with_costs else None,
        other_cost=rng.uniform(0, 5, size=(S, T)) if with_costs else None,
    )


def _model(u_cap: float | None) -> Model:
    return Model(
        elasticity=np.array([-1.2, -0.8]),
        cov=np.array([[0.01, 0.002], [0.002, 0.02]]),
        sigma=0.1,
        u_cap=u_cap,
    )


def _grid(rows: list[Segments], kind: str) -> LeverGrid:
    """A grid whose lever of ``kind`` takes ``rows`` (one row per cell), the others 0."""
    values = np.array(rows, dtype=np.float64)
    zero = np.zeros_like(values)
    return LeverGrid(**{k: (values if k == kind else zero) for k in _KINDS})


_KINDS = ("price", "capacity", "demand", "cost")
_value = st.floats(min_value=-0.5, max_value=0.8, allow_nan=False, allow_infinity=False)
_row = st.tuples(*[_value] * S)


def _scale(base: Baseline) -> float:
    return float(abs(base.revenue).sum()) + 1.0


@pytest.mark.parametrize("with_costs", [True, False])
@pytest.mark.parametrize("u_cap", [0.92, None])
@pytest.mark.parametrize("use_elasticity", [True, False])
def test_one_cell_equals_point_delta_bit_for_bit(
    with_costs: bool, u_cap: float | None, use_elasticity: bool
) -> None:
    rng = np.random.default_rng(3)
    for seed in range(5):
        base = _baseline(seed, with_costs)
        lev = Levers(*(rng.uniform(-0.3, 0.5, size=S) for _ in range(4)))
        grid = LeverGrid(*(a[None] for a in (lev.price, lev.capacity, lev.demand, lev.cost)))
        d_rev, d_profit = surface_deltas(base, grid, _model(u_cap), use_elasticity=use_elasticity)
        e_rev, e_profit = point_delta(base, lev, _model(u_cap), use_elasticity=use_elasticity)
        assert d_rev.shape == (1,) and d_rev[0].tobytes() == np.float64(e_rev).tobytes()
        if e_profit is None:
            assert d_profit is None
        else:
            assert d_profit is not None and d_profit[0].tobytes() == np.float64(e_profit).tobytes()


@settings(max_examples=60, deadline=None)
@given(
    kinds=st.lists(st.sampled_from(_KINDS), min_size=1, max_size=3, unique=True),
    rows=st.lists(st.tuples(_row, _row, _row), min_size=1, max_size=6),
    u_cap=st.sampled_from([0.92, None]),
    use_elasticity=st.booleans(),
    seed=st.integers(0, 20),
)
def test_every_cell_equals_point_delta(
    kinds: list[str],
    rows: list[tuple[Segments, Segments, Segments]],
    u_cap: float | None,
    use_elasticity: bool,
    seed: int,
) -> None:
    base = _baseline(seed)
    zero = tuple([0.0] * S)
    arrays = {k: [zero] * len(rows) for k in _KINDS}
    for j, kind in enumerate(kinds):
        arrays[kind] = [r[j] for r in rows]
    grid = LeverGrid(*(np.array(arrays[k]) for k in _KINDS))
    d_rev, d_profit = surface_deltas(base, grid, _model(u_cap), use_elasticity=use_elasticity)
    assert d_profit is not None
    for i in range(len(rows)):
        lev = Levers(*(np.array(arrays[k][i]) for k in _KINDS))
        e_rev, e_profit = point_delta(base, lev, _model(u_cap), use_elasticity=use_elasticity)
        assert e_profit is not None
        assert abs(d_rev[i] - e_rev) <= 1e-12 * _scale(base)
        assert abs(d_profit[i] - e_profit) <= 1e-12 * _scale(base)


def test_no_levers_no_change() -> None:
    d_rev, d_profit = surface_deltas(_baseline(), _grid([(0.0,) * S] * 3, "price"), _model(0.92))
    assert np.all(d_rev == 0.0) and d_profit is not None and np.all(d_profit == 0.0)


def test_revenue_only_baseline_has_no_profit() -> None:
    _, d_profit = surface_deltas(
        _baseline(with_costs=False), _grid([(0.1,) * S], "price"), _model(0.92)
    )
    assert d_profit is None


def test_elasticity_off_a_price_rise_always_gains_revenue() -> None:
    d_rev, _ = surface_deltas(
        _baseline(), _grid([(0.1,) * S], "price"), _model(None), use_elasticity=False
    )
    assert d_rev[0] > 0


def _arrays(**changed: np.ndarray) -> dict[str, np.ndarray]:
    return {k: changed.get(k, np.zeros((2, S))) for k in _KINDS}


@pytest.mark.parametrize(
    "arrays",
    [
        {k: np.zeros(S) for k in _KINDS},  # not two-dimensional
        _arrays(capacity=np.zeros((3, S))),
        _arrays(price=np.full((2, S), -1.0)),
        _arrays(demand=np.full((2, S), np.nan)),
    ],
    ids=["one-dimensional", "different-cells", "minus-100-percent", "not-finite"],
)
def test_grid_is_validated_like_levers(arrays: dict[str, np.ndarray]) -> None:
    with pytest.raises(EngineError):
        LeverGrid(**arrays)


def test_grid_needs_one_value_per_segment() -> None:
    wrong = LeverGrid(*(np.zeros((2, S + 1)) for _ in range(4)))
    with pytest.raises(EngineError):
        surface_deltas(_baseline(), wrong, _model(0.92))


def test_sign_tolerance_is_1e_12_of_revenue_plus_costs() -> None:
    base = _baseline()
    assert base.unit_cost is not None and base.revenue_share is not None
    assert base.fixed_rate is not None and base.other_cost is not None
    costs = (
        base.unit_cost * base.rented
        + base.revenue_share * base.revenue
        + base.other_cost
        + base.fixed_rate * base.available
    ).sum()
    assert sign_tolerance(base) == pytest.approx(1e-12 * (base.revenue.sum() + costs), rel=1e-12)
    revenue_only = _baseline(with_costs=False)
    assert sign_tolerance(revenue_only) == pytest.approx(1e-12 * revenue_only.revenue.sum())


# ---- break-even line ---------------------------------------------------------------------------


def _sorted_line(seg: tuple[float, float, float, float]) -> tuple[float, ...]:
    a, b = (seg[0], seg[1]), (seg[2], seg[3])
    return (*min(a, b), *max(a, b))


def _lines(x: list[float], y: list[float], z: list[list[float]]) -> set[tuple[float, ...]]:
    lines = zero_contour(np.array(x), np.array(y), np.array(z))
    return {tuple(round(v, 12) for v in _sorted_line(s)) for s in lines}


@settings(max_examples=100, deadline=None)
@given(
    xs=st.lists(st.floats(-1, 1), min_size=2, max_size=7, unique=True),
    ys=st.lists(st.floats(-1, 1), min_size=2, max_size=7, unique=True),
    a=st.floats(-5, 5),
    b=st.floats(-5, 5),
    c=st.floats(-3, 3),
)
def test_contour_of_a_plane_is_exact(
    xs: list[float], ys: list[float], a: float, b: float, c: float
) -> None:
    x, y = np.array(sorted(xs)), np.array(sorted(ys))
    if np.diff(x).min() < 1e-3 or np.diff(y).min() < 1e-3:
        return
    z = a * x[None, :] + b * y[:, None] + c
    lines = zero_contour(x, y, z)
    for x0, y0, x1, y1 in lines:
        for px, py in ((x0, y0), (x1, y1)):
            assert x[0] - 1e-12 <= px <= x[-1] + 1e-12 and y[0] - 1e-12 <= py <= y[-1] + 1e-12
            assert abs(a * px + b * py + c) <= 1e-9 * (1 + abs(a) + abs(b) + abs(c))
    mixed = bool((z >= 0).any() and (z < 0).any())
    if mixed and np.abs(z).min() > 1e-6:
        assert len(lines) >= 1
    if not mixed:
        assert lines == ()


def test_contour_of_a_plane_has_the_length_of_the_cut() -> None:
    x = np.linspace(0, 1, 5)
    z = x[None, :] - 0.5 + 0 * np.linspace(0, 1, 4)[:, None]  # z = x - 0.5, vertical line
    lines = zero_contour(x, np.linspace(0, 1, 4), z)
    assert all(abs(s[0] - 0.5) < 1e-12 and abs(s[2] - 0.5) < 1e-12 for s in lines)
    assert sum(abs(s[3] - s[1]) for s in lines) == pytest.approx(1.0)


def test_saddle_with_connected_in_points_cuts_off_the_out_corners() -> None:
    z = [[1.0, -1.0], [-1.0, 1.0]]  # mean 0: the in points are joined
    assert _lines([0, 1], [0, 1], z) == {(0.5, 0.0, 1.0, 0.5), (0.0, 0.5, 0.5, 1.0)}


def test_saddle_with_separate_in_points_cuts_off_the_in_corners() -> None:
    z = [[1.0, -3.0], [-3.0, 1.0]]  # mean -1: the in points are apart
    assert _lines([0, 1], [0, 1], z) == {(0.0, 0.25, 0.25, 0.0), (0.75, 1.0, 1.0, 0.75)}


def test_saddle_mirrored_out_points_on_the_diagonal() -> None:
    z = [[-1.0, 1.0], [1.0, -1.0]]
    assert _lines([0, 1], [0, 1], z) == {(0.0, 0.5, 0.5, 0.0), (0.5, 1.0, 1.0, 0.5)}


def test_zero_plateau_has_no_line_and_its_edge_has() -> None:
    assert zero_contour(np.array([0.0, 1.0, 2.0]), np.array([0.0, 1.0]), np.zeros((2, 3))) == ()
    z = [[0.0, 0.0], [-1.0, -1.0]]
    assert _lines([0, 1], [0, 1], z) == {(0.0, 0.0, 1.0, 0.0)}


@pytest.mark.parametrize("value", [1.0, 0.0, -1.0])
def test_no_sign_change_no_line(value: float) -> None:
    assert zero_contour(np.arange(4.0), np.arange(3.0), np.full((3, 4), value)) == ()


def test_lines_of_zero_length_are_dropped() -> None:
    # one in point of value 0 in a field of negative values touches the line at a point only
    z = [[-1.0, -1.0, -1.0], [-1.0, 0.0, -1.0], [-1.0, -1.0, -1.0]]
    assert zero_contour(np.arange(3.0), np.arange(3.0), np.array(z)) == ()


def test_contour_follows_the_grid_coordinates() -> None:
    x, y = np.array([0.0, 1.0, 4.0]), np.array([-2.0, 2.0])
    z = np.array([[1.0, 1.0, -1.0], [1.0, 1.0, -1.0]])  # zero at x = 2.5 by interpolation
    assert _lines(list(x), list(y), z.tolist()) == {(2.5, -2.0, 2.5, 2.0)}


def test_contour_rejects_bad_shapes() -> None:
    with pytest.raises(EngineError):
        zero_contour(np.arange(3.0), np.arange(2.0), np.zeros((3, 2)))
    with pytest.raises(EngineError):
        zero_contour(np.array([1.0]), np.arange(2.0), np.zeros((2, 1)))
