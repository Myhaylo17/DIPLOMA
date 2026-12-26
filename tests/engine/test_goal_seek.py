"""Goal seek: the lever value that reaches a revenue change (ADR-0024).

Every check goes through ``point_delta``, the number the page shows: what is reached, that no
smaller change would do, and that an unreachable target is out of reach on a dense grid too.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.goal_seek import (
    KINDS,
    GoalSeek,
    Search,
    capped_cells,
    goal_seek,
    nearest_to_zero,
    with_value,
)
from kpitree.engine.whatif import Baseline, Levers, Model, point_delta

GRID = 301


def _model(eps: list[float], u_cap: float | None = 0.92) -> Model:
    n = len(eps)
    return Model(np.array(eps, dtype=np.float64), np.eye(n) * 1e-4, 0.1, u_cap)


def _base(
    rented: list[list[float]],
    price: float | list[list[float]] = 100.0,
    available: float = 100.0,
    group: list[int] | None = None,
) -> Baseline:
    r = np.array(rented, dtype=np.float64)
    g = np.array(group or [0] * r.shape[0], dtype=np.int64)
    return Baseline(g, np.full_like(r, available), r, r * np.array(price))


def _change(
    base: Baseline, levers: Levers, model: Model, search: Search, v: float, on: bool = True
) -> float:
    return point_delta(base, with_value(levers, search, v), model, use_elasticity=on)[0]


# ---- random cases ------------------------------------------------------------------------------


@st.composite
def cases(draw: st.DrawFn) -> tuple[Baseline, Levers, Model, Search, bool]:
    """Small baselines with months below, at and above the cap, and other levers in force."""
    n_seg, n_month = draw(st.integers(1, 4)), draw(st.integers(1, 4))
    n_group = draw(st.integers(1, 3))
    rng = np.random.default_rng(draw(st.integers(0, 2**32 - 1)))
    available = rng.uniform(50, 500, (n_seg, n_month))
    utilization = rng.choice([0.0, 0.3, 0.6, 0.85, 0.92, 0.97, 1.0], (n_seg, n_month))
    rented = available * utilization
    group = rng.integers(0, n_group, n_seg)
    base = Baseline(group, available, rented, rented * rng.uniform(10, 5000, (n_seg, n_month)))
    eps = draw(
        st.lists(
            st.one_of(st.sampled_from([-1.0, 0.0, -1e-9, -2.0]), st.floats(-4, 1.5)),
            min_size=n_group,
            max_size=n_group,
        )
    )
    others = draw(st.booleans())
    levers = (
        Levers(*(rng.uniform(-0.25, 0.4, n_seg) for _ in range(4)))
        if others
        else Levers.zeros(n_seg)
    )
    mask = rng.random(n_seg) < 0.7
    mask[rng.integers(0, n_seg)] = True
    low, high = draw(st.sampled_from([(-0.3, 0.3), (-0.3, 0.5), (-0.8, 2.0), (0.0, 0.4)]))
    search = Search(draw(st.sampled_from(KINDS)), mask, low, high)
    model = _model(eps, draw(st.sampled_from([0.92, 0.7, None])))
    return base, levers, model, search, draw(st.booleans())


def _grid(
    case: tuple[Baseline, Levers, Model, Search, bool],
) -> tuple[np.ndarray, np.ndarray]:
    base, levers, model, search, on = case
    values = np.linspace(search.low, search.high, GRID)
    return values, np.array([_change(base, levers, model, search, float(v), on) for v in values])


@settings(max_examples=250, deadline=None)
@given(case=cases(), where=st.floats(0, 1))
def test_a_target_that_a_value_gives_is_solved_with_the_smallest_value(
    case: tuple[Baseline, Levers, Model, Search, bool], where: float
) -> None:
    base, levers, model, search, on = case
    known = min(search.low + where * (search.high - search.low), search.high)
    target = _change(base, levers, model, search, known, on)
    got = goal_seek(base, levers, model, search, target, use_elasticity=on)
    assert got.value is not None and got.achieved is not None
    assert search.low <= got.value <= search.high
    assert got.achieved == _change(base, levers, model, search, got.value, on)
    assert abs(got.achieved - target) <= got.tolerance
    # nothing nearer to 0 reaches the target: the known value is not nearer (up to the flat
    # neighbourhood in which the revenue stays within the tolerance)
    if abs(known) < abs(got.value) - 1e-9:
        near = np.copysign(abs(got.value) - 1e-9, known)
        assert abs(_change(base, levers, model, search, float(near), on) - target) <= 1e3 * (
            got.tolerance
        )
    # and on a dense grid the change stays on one side of the target before the solution
    values, changes = _grid(case)
    for side in (values >= 0, values <= 0):
        nearer = side & (np.abs(values) < abs(got.value) - 1e-9)
        gap = changes[nearer] - target
        clear = gap[np.abs(gap) > 2 * got.tolerance]
        assert np.all(clear > 0) or np.all(clear < 0)


@settings(max_examples=250, deadline=None)
@given(case=cases(), share=st.floats(-0.5, 1.5))
def test_solved_and_unreachable_agree_with_a_dense_grid(
    case: tuple[Baseline, Levers, Model, Search, bool], share: float
) -> None:
    base, levers, model, search, on = case
    _, changes = _grid(case)
    lo, hi = float(changes.min()), float(changes.max())
    target = lo + share * (hi - lo)
    got = goal_seek(base, levers, model, search, target, use_elasticity=on)
    # the reachable range covers the grid, and both ends are values that give them
    assert got.lowest.change <= lo + got.tolerance and got.highest.change >= hi - got.tolerance
    for end in (got.lowest, got.highest):
        assert search.low <= end.value <= search.high
        assert end.change == _change(base, levers, model, search, end.value, on)
    if got.value is None:
        assert got.achieved is None
        assert not (got.lowest.change <= target <= got.highest.change)
        assert np.all(np.abs(changes - target) > 0)
    else:
        assert abs(_change(base, levers, model, search, got.value, on) - target) <= got.tolerance
        assert search.low <= got.value <= search.high
        assert got.lowest.change - got.tolerance <= target <= got.highest.change + got.tolerance


@settings(max_examples=60, deadline=None)
@given(case=cases(), share=st.floats(-0.2, 1.2))
def test_the_same_input_gives_the_same_answer(
    case: tuple[Baseline, Levers, Model, Search, bool], share: float
) -> None:
    base, levers, model, search, on = case
    target = share * float(base.revenue.sum()) * 0.1
    first = goal_seek(base, levers, model, search, target, use_elasticity=on)
    assert goal_seek(base, levers, model, search, target, use_elasticity=on) == first


@settings(max_examples=100, deadline=None)
@given(case=cases())
def test_demand_and_capacity_never_lower_the_revenue(
    case: tuple[Baseline, Levers, Model, Search, bool],
) -> None:
    search = case[3]
    assume(search.kind != "price")
    _, changes = _grid(case)
    assert np.all(np.diff(changes) >= -1e-9 * (1 + np.abs(changes[:-1])))


# ---- hand-computed cases -----------------------------------------------------------------------


def _all(kind: str, n: int = 1, low: float = -0.3, high: float = 0.3) -> Search:
    return Search(kind, np.ones(n, dtype=bool), low, high)  # type: ignore[arg-type]


def test_price_without_a_reaction_moves_revenue_by_the_same_share() -> None:
    base = _base([[50.0]])  # revenue 5,000
    got = goal_seek(base, Levers.zeros(1), _model([0.0]), _all("price"), 500.0)
    assert got.value == pytest.approx(0.1, abs=1e-12)


def test_price_with_an_inelastic_demand() -> None:
    base = _base([[50.0]])  # revenue 5,000 y^0.5 below the cap
    target = 5000 * (1.21**0.5 - 1)  # = 500
    got = goal_seek(base, Levers.zeros(1), _model([-0.5]), _all("price"), target)
    assert got.value == pytest.approx(0.21, abs=1e-12)


def test_the_cap_makes_two_prices_reach_the_target_and_the_nearer_one_wins() -> None:
    # 80 of 100 days rented, cap 92, elasticity -2: revenue is 8,000 / y above y = (80/92)^0.5 =
    # 0.9325 and 9,200 y below it, with the peak 9,200 * 0.9325 = 8,579 between them.
    base, model = _base([[80.0]]), _model([-2.0])
    got = goal_seek(base, Levers.zeros(1), model, _all("price"), 400.0)
    assert got.value == pytest.approx(8000 / 8400 - 1, abs=1e-12)  # -0.0476, not -0.0870
    assert got.highest.value == pytest.approx((80 / 92) ** 0.5 - 1, abs=1e-12)
    assert got.highest.change == pytest.approx(9200 * (80 / 92) ** 0.5 - 8000)
    assert got.lowest.value == pytest.approx(0.3)
    over = goal_seek(base, Levers.zeros(1), model, _all("price"), 600.0)
    assert over.value is None and over.highest == got.highest


def test_the_interior_minimum_of_two_groups_is_found() -> None:
    # 5,000 y^-1 + 5,000 y^1: the minimum 10,000 is at y = 1, no price lowers the revenue
    base, model = _base([[50.0], [50.0]], group=[0, 1]), _model([-2.0, 0.0], None)
    down = goal_seek(base, Levers.zeros(2), model, _all("price", 2), -1.0)
    assert down.value is None
    assert down.lowest.value == pytest.approx(0.0, abs=1e-6)
    assert down.lowest.change == pytest.approx(0.0, abs=down.tolerance)
    # y + 1/y = 2.05 has the roots 1.25 and 0.8: the smaller change is -0.2
    up = goal_seek(base, Levers.zeros(2), model, _all("price", 2), 250.0)
    assert up.value == pytest.approx(-0.2, abs=1e-12)


def test_a_tie_goes_to_the_positive_value() -> None:
    assert nearest_to_zero([-0.1, 0.1]) == nearest_to_zero([0.1, -0.1]) == 0.1
    assert nearest_to_zero([0.2, -0.1]) == -0.1
    assert nearest_to_zero([]) is None


def test_a_target_of_no_change_needs_no_change() -> None:
    base, model = _base([[50.0], [50.0]], group=[0, 1]), _model([-2.0, 0.0], None)
    found = goal_seek(base, Levers.zeros(2), model, _all("price", 2), 0.0)
    assert found.value == 0.0


def test_unit_elastic_revenue_does_not_move() -> None:
    got = goal_seek(_base([[50.0]]), Levers.zeros(1), _model([-1.0], None), _all("price"), 10.0)
    assert got.value is None and not got.moves


def test_demand_stops_at_the_cap() -> None:
    base, model = _base([[80.0]]), _model([-1.5])
    got = goal_seek(base, Levers.zeros(1), model, _all("demand"), 800.0)
    assert got.value == pytest.approx(0.1, abs=1e-12)
    top = goal_seek(base, Levers.zeros(1), model, _all("demand"), 1200.0)
    assert top.value == pytest.approx(0.15, abs=1e-12)  # the start of the flat part
    assert top.highest.value == pytest.approx(0.15, abs=1e-12)
    beyond = goal_seek(base, Levers.zeros(1), model, _all("demand"), 1201.0)
    assert beyond.value is None


def test_capacity_only_helps_demand_that_is_held_back() -> None:
    base, model = _base([[80.0]]), _model([-1.5])
    alone = goal_seek(base, Levers.zeros(1), model, _all("capacity", high=0.5), 100.0)
    assert alone.value is None and alone.highest.change == 0.0
    assert alone.highest.value == 0.0  # where the flat part comes nearest to no change
    # demand +30 % wants 104 days, 92 fit: with +13.04 % capacity all of them do
    more = replace(Levers.zeros(1), demand=np.array([0.3]))
    got = goal_seek(base, more, model, _all("capacity", high=0.5), 2400.0)
    assert got.value == pytest.approx(104 / 92 - 1, abs=1e-12)


def test_a_month_above_the_cap_in_history_keeps_its_own_cap() -> None:
    base = _base([[97.0]])
    got = goal_seek(base, Levers.zeros(1), _model([-2.0]), _all("price"), -970.0)
    # a lower price rents no more days (9,700 y), a higher one loses them (9,700 / y)
    assert got.value == pytest.approx(-0.1, abs=1e-12)
    assert got.highest.value == pytest.approx(0.0, abs=1e-12)


def test_other_levers_of_the_same_kind_multiply() -> None:
    base = _base([[50.0]])
    others = replace(Levers.zeros(1), price=np.array([0.1]))
    got = goal_seek(base, others, _model([0.0]), _all("price"), 5000 * (1.1 * 1.2 - 1))
    assert got.value == pytest.approx(0.2, abs=1e-12)


def test_only_the_masked_segments_move() -> None:
    base = _base([[50.0], [50.0]])
    search = Search("price", np.array([False, True]), -0.3, 0.3)
    got = goal_seek(base, Levers.zeros(2), _model([0.0]), search, 500.0)
    assert got.value == pytest.approx(0.1, abs=1e-12)
    assert np.array_equal(with_value(Levers.zeros(2), search, 0.1).price != 0, search.mask)


def test_elasticity_off_ignores_the_estimate() -> None:
    base = _base([[50.0]])
    got = goal_seek(
        base, Levers.zeros(1), _model([-3.0]), _all("price"), 500.0, use_elasticity=False
    )
    assert got.value == pytest.approx(0.1, abs=1e-12)


def test_capped_cells_count_only_demand_that_is_cut() -> None:
    base, model = _base([[80.0, 50.0, 0.0, 97.0]]), _model([-2.0])
    mask = np.ones(1, dtype=bool)
    assert capped_cells(base, Levers.zeros(1), model, mask) == (0, 3)
    cheap = replace(Levers.zeros(1), price=np.array([-0.1]))
    assert capped_cells(base, cheap, model, mask) == (2, 3)  # 80 -> 98.8 and 97 -> 119.8 days
    assert capped_cells(base, cheap, model, mask, use_elasticity=False) == (0, 3)
    assert capped_cells(base, cheap, _model([-2.0], None), mask) == (0, 3)


def test_nothing_to_move_gives_a_range_of_zero_width() -> None:
    base = _base([[50.0], [0.0]])
    for mask in (np.array([False, False]), np.array([False, True])):
        got: GoalSeek = goal_seek(
            base, Levers.zeros(2), _model([-0.5]), Search("price", mask, -0.3, 0.3), 5.0
        )
        assert got.value is None and not got.moves
        assert (got.lowest.change, got.highest.change) == (0.0, 0.0)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"target": float("nan")}, "finite"),
        ({"target": float("inf")}, "finite"),
        ({"search": Search("price", np.ones(1, dtype=bool), 0.3, -0.3)}, "bounds"),
        ({"search": Search("price", np.ones(1, dtype=bool), -1.0, 0.3)}, "bounds"),
        ({"search": Search("price", np.ones(2, dtype=bool), -0.3, 0.3)}, "segment"),
        ({"search": Search("cost", np.ones(1, dtype=bool), -0.3, 0.3)}, "revenue"),  # type: ignore[arg-type]
        ({"base": Baseline(*(np.array(a) for a in ([0], [[9.0]], [[5.0]], [[-1.0]])))}, "negative"),
    ],
)
def test_bad_input_is_an_engine_error(change: dict[str, object], message: str) -> None:
    args: dict[str, object] = {
        "base": _base([[50.0]]),
        "levers": Levers.zeros(1),
        "model": _model([-0.5]),
        "search": _all("price"),
        "target": 1.0,
    }
    with pytest.raises(EngineError, match=message):
        goal_seek(**(args | change))  # type: ignore[arg-type]
