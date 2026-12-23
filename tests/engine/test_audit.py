"""PIT versus naive comparison (experiment E2)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.audit import compare


def test_distortion_is_naive_minus_pit_with_relative_share() -> None:
    a = compare(np.array([100.0, 200.0, 0.0]), np.array([110.0, 190.0, 5.0]))
    assert a.difference.tolist() == [10.0, -10.0, 5.0]
    assert a.relative[:2].tolist() == [0.1, -0.05] and math.isnan(a.relative[2])
    assert (a.total_pit, a.total_naive, a.total_difference) == (300.0, 305.0, 5.0)
    assert a.total_relative == pytest.approx(5.0 / 300.0)
    assert a.top(2).tolist() == [0, 1]  # ties by |difference| keep input order


def test_relative_distortion_of_a_loss_keeps_the_sign_of_the_difference() -> None:
    """Profit can be negative: a deeper loss in the naive view is a negative distortion."""
    a = compare(np.array([-100.0, -100.0, 40.0]), np.array([-120.0, -90.0, 20.0]))
    assert a.difference.tolist() == [-20.0, 10.0, -20.0]
    assert a.relative.tolist() == [-0.2, 0.1, -0.5]
    assert a.total_relative == pytest.approx(-30.0 / 160.0)


@given(st.lists(st.tuples(st.floats(0, 1e9), st.floats(0, 1e9)), min_size=1, max_size=50))
def test_totals_add_up(rows: list[tuple[float, float]]) -> None:
    pit, naive = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    a = compare(pit, naive)
    scale = a.total_pit + a.total_naive
    assert a.total_difference == pytest.approx(a.difference.sum(), abs=1e-12 * scale + 1e-12)
    assert sorted(a.top(len(rows)).tolist()) == list(range(len(rows)))


def test_shapes_must_match() -> None:
    with pytest.raises(EngineError):
        compare(np.ones(2), np.ones(3))
