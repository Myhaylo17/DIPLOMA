"""Change drivers (F2): a ranking that adds up to the factor totals."""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from kpitree.engine.composite import Component, combine
from kpitree.engine.lmdi import Decomposition, ZeroMode
from kpitree.metrics.decomposition import DecompositionRequest, DecompositionResult, decompose
from kpitree.metrics.drivers import ENTRY_EXIT, TOP_VALUES, rank_drivers, rank_values
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

EFFECTS = st.dictionaries(
    st.text("abcdef", min_size=1, max_size=3),
    st.floats(-1e9, 1e9, allow_nan=False),
    max_size=12,
)


@given(EFFECTS)
def test_ranked_values_add_up_and_shares_are_of_the_gross_movement(
    effects: dict[str, float],
) -> None:
    g = rank_values(effects, "d", 0.0)
    total = sum(effects.values())
    scale = sum(abs(e) for e in effects.values())
    assert g.rises + g.falls == pytest.approx(total, abs=1e-9 * scale)
    assert sum(v.effect for v in g.top) + (g.other or 0.0) == pytest.approx(total, abs=1e-9 * scale)
    sizes = [abs(v.effect) for v in g.values]
    assert sizes == sorted(sizes, reverse=True)
    if g.values:
        assert sum(v.share for v in g.values) == pytest.approx(1.0)
        assert all(0 <= v.share <= 1 for v in g.values)


def test_ties_are_ordered_by_value_and_noise_is_left_out() -> None:
    g = rank_values({"b": -5.0, "a": 5.0, "c": 1e-12, "d": 0.0}, "x", 1e-9)
    assert [v.value for v in g.values] == ["a", "b"]
    assert (g.rises, g.falls, g.other) == (5.0, -5.0, None)
    # A net of zero still has shares, because they are of the gross movement.
    assert [v.share for v in g.values] == [0.5, 0.5]


def _result(
    segments: list[tuple[str, str]], effects: list[list[float]], entry_exit: list[float]
) -> DecompositionResult:
    fx, ee = np.array(effects), np.array(entry_exit)
    v0 = np.full(len(segments), 100.0)
    d = Decomposition(
        factors=("f", "g"),
        mode="entry_exit",
        v0=v0,
        v1=v0 + fx.sum(axis=1) + ee,
        effects=fx,
        entry_exit=ee,
        decomposed=ee == 0,
    )
    p = Period.month(date(2024, 1, 1))
    return DecompositionResult(
        profile="p",
        request=DecompositionRequest("m", p, p),
        grain="monthly",
        table="t",
        dimensions=("x", "y"),
        segments=tuple(segments),
        result=combine("m", [Component("m", 1, d)]),
        notices=(),
        queries=(),
    )


def test_factors_are_ordered_by_size_and_entry_exit_is_last() -> None:
    res = _result(
        [("a", "k"), ("b", "k"), ("c", "k")],
        [[1.0, -9.0], [2.0, 0.0], [0.0, 0.0]],
        [0.0, 0.0, 50.0],
    )
    drivers = rank_drivers(res, ())
    assert [(d.id, d.effect) for d in drivers] == [("g", -9.0), ("f", 3.0), (ENTRY_EXIT, 50.0)]
    # y has one value: nothing to rank.
    assert [g.dimension for g in drivers[0].groups] == ["x"]
    assert [v.value for v in drivers[1].groups[0].values] == ["b", "a"]


def test_no_change_has_no_drivers() -> None:
    assert rank_drivers(_result([("a", "k"), ("b", "l")], [[0.0, 0.0]] * 2, [0.0, 0.0]), ()) == ()


def test_offsetting_effects_are_kept_although_the_total_is_zero() -> None:
    res = _result([("a", "k"), ("b", "k")], [[7.0, 0.0], [-7.0, 0.0]], [0.0, 0.0])
    drivers = rank_drivers(res, ())
    assert [(d.id, d.effect) for d in drivers] == [("f", 0.0)]
    assert (drivers[0].groups[0].rises, drivers[0].groups[0].falls) == (7.0, -7.0)


@pytest.mark.parametrize("mode", ["entry_exit", "delta"])
@pytest.mark.parametrize("metric", ["revenue", "profit"])
def test_groups_add_up_to_the_factor_totals_of_gold(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, metric: str, mode: ZeroMode
) -> None:
    months = [
        r[0] for r in gold.execute("SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1").fetchall()
    ]
    res = decompose(
        gold,
        catalog,
        DecompositionRequest(
            metric, Period.month(months[0]), Period.month(months[-1]), zero_mode=mode
        ),
    )
    drivers = rank_drivers(res, catalog.shared_factors)
    assert drivers
    totals = dict(zip(res.result.factors, res.result.factor_totals, strict=True))
    for d in drivers:
        want = res.result.entry_exit.sum() if d.id == ENTRY_EXIT else totals[d.id]
        assert d.effect == pytest.approx(float(want))
        assert d.shared == (d.id in {"capacity", "utilization"})
        assert bool(d.groups) != d.shared  # a shared factor has a total and no ranking
        for g in d.groups:
            assert len(g.top) <= TOP_VALUES
            assert sum(v.effect for v in g.values) == pytest.approx(d.effect, abs=0.005)


def test_a_shared_factor_keeps_its_total_and_names_no_value() -> None:
    res = _result([("a", "k"), ("b", "k")], [[6.0, 5.0], [4.0, 1.0]], [0.0, 0.0])
    capacity, local = rank_drivers(res, {"f"})
    assert (capacity.id, capacity.effect, capacity.groups, capacity.shared) == ("f", 10.0, (), True)
    assert [v.value for v in local.groups[0].values] == ["a", "b"] and not local.shared


def test_shared_factors_are_read_from_the_terms_of_the_registry(catalog: Catalog) -> None:
    assert catalog.shared_factors == {"capacity", "utilization", "volume"}
    # a share of a total is a value of the segment, not of the selection
    assert not catalog.registry.factors["demand_mix"].shared
