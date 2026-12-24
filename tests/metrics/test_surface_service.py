"""Safe operating zone on a published tier-T database: axis values, every cell equals the
simulator's point estimate, reliability classes, notices and the revenue-only path (ADR-0022 F2)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from _support import FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.errors import RequestError
from kpitree.common.settings import Settings
from kpitree.engine.elasticity import ElasticityFit
from kpitree.engine.whatif import Baseline, point_delta, sign_tolerance
from kpitree.etl.flat import run_flat
from kpitree.etl.paths import RunPaths
from kpitree.metrics.models import Catalog, Lever, load_profile, load_registry
from kpitree.metrics.surface import (
    RELIABILITY,
    AxisSpec,
    Output,
    Surface,
    axis_values,
    compute_surface,
    reliability_of,
)
from kpitree.metrics.whatif import FittedModel, WhatIfRequest, fit_model, prepare_scenario
from metrics.test_whatif_revenue_only import _bookings, _revenue_only_whatif

OBSERVED = "in_observed_range"


@pytest.fixture(scope="module")
def con(gold_t: tuple[RunPaths, Settings]) -> Iterator[duckdb.DuckDBPyConnection]:
    paths, cfg = gold_t
    connection = db.connect(paths.analytic_db, read_only=True, settings=cfg)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture(scope="module")
def fitted(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> FittedModel:
    return fit_model(con, catalog)


def _keys(fitted: FittedModel) -> tuple[list[str], list[str]]:
    """Class and branch values of the data."""
    return (
        sorted({s[0] for s in fitted.segments}),
        sorted({s[1] for s in fitted.segments}),
    )


def _surface(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    x: tuple[str, str],
    y: tuple[str, str],
    *,
    levers: Mapping[str, Mapping[str, float]] | None = None,
    use_elasticity: bool = True,
    filters: Mapping[str, list[str]] | None = None,
    size: int = 9,
) -> Surface:
    request = WhatIfRequest(
        levers=levers or {}, use_elasticity=use_elasticity, filters=filters or {}
    )
    return compute_surface(con, catalog, request, AxisSpec(*x), AxisSpec(*y), size, fitted)


def _reference(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    levers: Mapping[str, Mapping[str, float]],
    use_elasticity: bool = True,
) -> tuple[float, float | None, float]:
    """``point_delta`` of the simulator's own levers, and the scale of the baseline."""
    p = prepare_scenario(
        con, catalog, WhatIfRequest(levers=levers, use_elasticity=use_elasticity), fitted
    )
    d_rev, d_profit = point_delta(p.base, p.levers, p.model, use_elasticity=use_elasticity)
    return d_rev, d_profit, float(p.base.revenue.sum()) + 1.0


def _levers_at(
    surface: Surface, ix: int, iy: int, x: tuple[str, str], y: tuple[str, str]
) -> dict[str, dict[str, float]]:
    """The request of the surface with the axis values of a cell."""
    levers = {lid: dict(v) for lid, v in surface.request.levers.items()}
    levers.setdefault(x[0], {})[x[1]] = surface.x.values[ix]
    levers.setdefault(y[0], {})[y[1]] = surface.y.values[iy]
    return levers


def _assert_cells_equal_simulator(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    surface: Surface,
    x: tuple[str, str],
    y: tuple[str, str],
    use_elasticity: bool = True,
) -> None:
    ny, nx = surface.d_revenue.shape
    for iy in range(ny):
        for ix in range(nx):
            d_rev, d_profit, scale = _reference(
                con, catalog, fitted, _levers_at(surface, ix, iy, x, y), use_elasticity
            )
            assert abs(surface.d_revenue[iy, ix] - d_rev) <= 1e-12 * scale
            assert surface.d_profit is not None and d_profit is not None
            assert abs(surface.d_profit[iy, ix] - d_profit) <= 1e-12 * scale


# ---- axis values -------------------------------------------------------------------------------


def _lever(lo: float, hi: float, step: float) -> Lever:
    return Lever(label="L", kind="price", min=lo, max=hi, step=step, affects=["revenue"])


@settings(max_examples=200, deadline=None)
@given(
    lo=st.integers(-90, -1).map(lambda v: v / 100),
    hi=st.integers(1, 200).map(lambda v: v / 100),
    step=st.sampled_from([0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25]),
    size=st.sampled_from(range(5, 22, 2)),
)
def test_axis_values_are_valid_lever_values_with_zero(
    lo: float, hi: float, step: float, size: int
) -> None:
    lever = _lever(lo, hi, step)
    try:
        values = axis_values(lever, size)
    except RequestError:
        return
    assert 2 <= len(values) <= size
    assert 0.0 in values
    assert list(values) == sorted(set(values))
    assert all(lo <= v <= hi for v in values)
    for v in values:
        if v != 0.0:  # on the lever's own step from its minimum
            k = (v - lo) / step
            assert abs(k - round(k)) < 1e-6


def test_axis_values_of_a_range_that_is_not_a_multiple_of_the_step_stay_inside() -> None:
    values = axis_values(_lever(-0.1, 0.3, 0.1), 9)
    assert max(values) <= 0.3 and values == (-0.1, 0.0, 0.1, 0.2, 0.3)


def test_a_lever_with_few_steps_gives_few_points() -> None:
    assert axis_values(_lever(-0.1, 0.1, 0.1), 15) == (-0.1, 0.0, 0.1)


def test_asymmetric_range_has_zero_and_no_duplicates() -> None:
    values = axis_values(_lever(-0.3, 0.5, 0.01), 15)
    assert 0.0 in values and len(values) == len(set(values)) == 15
    assert values[0] == -0.3 and values[-1] == 0.5


def test_nearest_to_zero_becomes_zero_the_lower_on_a_tie() -> None:
    # linspace(-0.2, 0.4, 5) = -0.2, -0.05, 0.1, 0.25, 0.4: -0.05 is nearest and becomes 0
    assert axis_values(_lever(-0.2, 0.4, 0.01), 5) == (-0.2, 0.0, 0.1, 0.25, 0.4)
    # linspace(-0.1, 0.1, 5) = -0.1, -0.05, 0, ...: exact zero stays
    assert axis_values(_lever(-0.1, 0.1, 0.01), 5) == (-0.1, -0.05, 0.0, 0.05, 0.1)


def test_the_value_nearest_to_zero_wins_on_a_tie_by_the_lower_one() -> None:
    # grid step 0.2: points -0.1, 0.1, 0.3 (size 3 would be even; use five points -0.3..0.5)
    values = axis_values(_lever(-0.3, 0.5, 0.2), 5)  # -0.3, -0.1, 0.1, 0.3, 0.5
    assert 0.0 in values and -0.1 not in values and 0.1 in values


def test_fewer_than_two_values_is_a_request_error() -> None:
    with pytest.raises(RequestError):
        axis_values(_lever(0.0, 0.3, 1.0), 5)  # a step wider than the range: only 0 is left


def test_the_shipped_levers_give_valid_axes(catalog: Catalog) -> None:
    w = catalog.profile.whatif
    assert w is not None
    for lever in w.levers.values():
        for size in (5, 15, 21):
            values = axis_values(lever, size)
            assert 0.0 in values and lever.min <= values[0] and values[-1] <= lever.max


# ---- cells equal the simulator -----------------------------------------------------------------


def test_cells_equal_point_delta_of_explicit_keys(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    x, y = ("price", classes[0]), ("fleet", branches[0])
    s = _surface(con, catalog, fitted, x, y, levers={"costs": {"*": 0.05}})
    _assert_cells_equal_simulator(con, catalog, fitted, s, x, y)


def test_a_star_axis_leaves_the_explicit_keys_of_the_request_alone(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, _ = _keys(fitted)
    x, y = ("price", "*"), ("demand", "*")
    s = _surface(con, catalog, fitted, x, y, levers={"price": {classes[0]: 0.08}})
    _assert_cells_equal_simulator(con, catalog, fitted, s, x, y)
    explicit = np.array(s.d_revenue)
    plain = _surface(con, catalog, fitted, x, y)
    assert not np.allclose(explicit, plain.d_revenue)


def test_an_explicit_axis_overrides_the_star_of_the_request(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, _ = _keys(fitted)
    x, y = ("price", classes[1]), ("fleet", "*")
    s = _surface(con, catalog, fitted, x, y, levers={"price": {"*": 0.05, classes[1]: 0.2}})
    assert "price" in s.request.levers and classes[1] not in s.request.levers["price"]
    _assert_cells_equal_simulator(con, catalog, fitted, s, x, y)


def test_both_axes_on_one_lever(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, _ = _keys(fitted)
    x, y = ("price", "*"), ("price", classes[0])
    s = _surface(con, catalog, fitted, x, y)
    _assert_cells_equal_simulator(con, catalog, fitted, s, x, y)


def test_the_request_has_the_axis_pairs_and_empty_levers_removed(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    s = _surface(
        con,
        catalog,
        fitted,
        ("price", classes[0]),
        ("fleet", branches[0]),
        levers={"fleet": {branches[0]: 0.1}, "demand": {}, "costs": {"*": 0.02}},
    )
    assert s.request.levers == {"costs": {"*": 0.02}}


def test_two_levers_of_one_kind_combine_as_in_the_simulator(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel, tmp_path: Path
) -> None:
    data: dict[str, Any] = yaml.safe_load((PROFILES / "car_rental.yaml").read_text("utf-8"))
    data["whatif"]["levers"]["price_branch"] = {
        "label": "Price by branch",
        "kind": "price",
        "by": "branch",
        "min": -0.2,
        "max": 0.2,
        "step": 0.01,
        "affects": ["revenue", "profit"],
    }
    path = tmp_path / "two_prices.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    two = Catalog(load_registry(REGISTRY), load_profile(path))
    classes, branches = _keys(fitted)
    x, y = ("price", classes[0]), ("price_branch", branches[0])
    s = _surface(con, two, fitted, x, y, levers={"price_branch": {branches[1]: 0.05}})
    _assert_cells_equal_simulator(con, two, fitted, s, x, y)
    one = _surface(con, catalog, fitted, ("price", classes[0]), ("fleet", branches[0]))
    assert not np.allclose(s.d_revenue, one.d_revenue)


_CANDIDATES = [
    ("price", "ECON"),
    ("price", "SUV"),
    ("price", "*"),
    ("fleet", "BR01"),
    ("fleet", "*"),
    ("demand", "*"),
    ("demand", "COMP"),
    ("costs", "*"),
]


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    axes=st.lists(st.sampled_from(_CANDIDATES), min_size=2, max_size=2, unique=True),
    other=st.dictionaries(
        st.sampled_from(_CANDIDATES), st.integers(-20, 20).map(lambda v: v / 100), max_size=3
    ),
    cell=st.tuples(st.integers(0, 6), st.integers(0, 6)),
    use_elasticity=st.booleans(),
)
def test_any_cell_equals_point_delta(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    axes: list[tuple[str, str]],
    other: dict[tuple[str, str], float],
    cell: tuple[int, int],
    use_elasticity: bool,
) -> None:
    classes, branches = _keys(fitted)
    known = {"ECON": classes[0], "SUV": classes[-1], "COMP": classes[len(classes) // 2]}
    known |= {"BR01": branches[0]}

    def name(pair: tuple[str, str]) -> tuple[str, str]:
        return pair[0], known.get(pair[1], pair[1])

    x, y = name(axes[0]), name(axes[1])
    levers: dict[str, dict[str, float]] = {}
    for pair, value in other.items():
        lid, key = name(pair)
        if (lid, key) not in (x, y):
            levers.setdefault(lid, {})[key] = value
    s = _surface(con, catalog, fitted, x, y, levers=levers, use_elasticity=use_elasticity, size=7)
    iy, ix = min(cell[0], s.d_revenue.shape[0] - 1), min(cell[1], s.d_revenue.shape[1] - 1)
    d_rev, d_profit, scale = _reference(
        con, catalog, fitted, _levers_at(s, ix, iy, x, y), use_elasticity
    )
    assert abs(s.d_revenue[iy, ix] - d_rev) <= 1e-12 * scale
    assert s.d_profit is not None and d_profit is not None
    assert abs(s.d_profit[iy, ix] - d_profit) <= 1e-12 * scale


def test_the_zero_cell_is_the_baseline(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    s = _surface(con, catalog, fitted, ("price", classes[0]), ("fleet", branches[0]))
    ix, iy = s.x.values.index(0.0), s.y.values.index(0.0)
    assert s.d_revenue[iy, ix] == 0.0 and s.d_profit is not None and s.d_profit[iy, ix] == 0.0
    assert s.safe[iy, ix] and not np.isnan(s.d_revenue).any()


# ---- reliability -------------------------------------------------------------------------------


def _fit(low: float, high: float) -> ElasticityFit:
    """Group 0 measured (-1.0 +- 0.2); group 1 not (0.05 +- 0.2); same price range."""
    return ElasticityFit(
        groups=("A", "B"),
        estimate=np.array([-1.0, 0.05]),
        cov=np.diag([0.01, 0.01]),
        sigma=0.1,
        log_price_low=np.full(2, low),
        log_price_high=np.full(2, high),
        n_cells=10,
        n_dropped=0,
        n_clusters=3,
        n_periods=4,
    )


def _base() -> Baseline:
    """Segments 0 (group A, rented), 1 (group B, rented), 2 (group B, nothing rented)."""
    rented = np.array([[10.0, 10.0], [10.0, 10.0], [0.0, 0.0]])
    return Baseline(
        group=np.array([0, 1, 1], dtype=np.int64),
        available=np.full((3, 2), 20.0),
        rented=rented,
        revenue=rented * 100.0,
    )


def _reliability_of(price: list[float], use_elasticity: bool = True) -> tuple[str, list[int]]:
    labels, groups = reliability_of(
        _base(), np.array([price]), _fit(np.log(0.9), np.log(1.1)), use_elasticity
    )
    return str(labels[0]), groups


@pytest.mark.parametrize(
    ("price", "elasticity", "expected", "groups"),
    [
        ([0.0, 0.0, 0.0], True, OBSERVED, []),
        ([0.0, 0.0, 0.0], False, OBSERVED, []),
        ([0.05, 0.0, 0.0], True, OBSERVED, []),
        ([0.5, 0.0, 0.0], True, "extrapolated", []),
        ([-0.5, 0.0, 0.0], True, "extrapolated", []),
        ([0.0, 0.05, 0.0], True, "unidentified_elasticity", [1]),
        ([0.0, 0.5, 0.0], True, "unidentified_elasticity", [1]),  # precedes extrapolated
        ([0.5, 0.05, 0.0], True, "unidentified_elasticity", [1]),
        ([0.0, 0.0, 0.05], True, OBSERVED, []),  # nothing is rented there: no price effect
        ([0.05, 0.0, 0.0], False, "reaction_ignored", []),
        ([0.0, 0.05, 0.0], False, "reaction_ignored", []),  # elasticity off: nothing unidentified
        ([0.5, 0.0, 0.0], False, "extrapolated", []),  # precedes reaction_ignored
    ],
)
def test_reliability_classes_and_precedence(
    price: list[float], elasticity: bool, expected: str, groups: list[int]
) -> None:
    assert _reliability_of(price, elasticity) == (expected, groups)


def test_all_four_classes_are_reachable() -> None:
    seen = {
        _reliability_of(p, e)[0]
        for p, e in [
            ([0.0, 0.05, 0.0], True),
            ([0.5, 0.0, 0.0], True),
            ([0.05, 0.0, 0.0], False),
            ([0.0, 0.0, 0.0], True),
        ]
    }
    assert seen == set(RELIABILITY)


def test_a_demand_capacity_or_cost_change_alone_stays_in_the_observed_range() -> None:
    labels, _ = reliability_of(_base(), np.zeros((4, 3)), _fit(-0.1, 0.1), True)
    assert set(labels) == {OBSERVED}


def test_identified_groups_split_the_price_axis_at_the_observed_range(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    n = len(fitted.fit.groups)
    sure = replace(
        fitted.fit,
        estimate=np.full(n, -1.0),
        cov=np.eye(n) * 1e-4,
        log_price_low=np.full(n, np.log(0.95)),
        log_price_high=np.full(n, np.log(1.05)),
    )
    model = replace(fitted, fit=sure)
    _, branches = _keys(fitted)
    s = _surface(con, catalog, model, ("price", "*"), ("fleet", branches[0]), size=15)
    inside = np.array([-0.05 <= v <= 0.05 for v in s.x.values])
    assert inside.any() and not inside.all() and s.unidentified_groups == ()
    assert set(s.reliability[:, inside].ravel()) == {OBSERVED}
    assert set(s.reliability[:, ~inside].ravel()) == {"extrapolated"}
    assert not s.safe[:, ~inside].any() and s.safe[:, inside].any()
    _assert_cells_equal_simulator(con, catalog, model, s, ("price", "*"), ("fleet", branches[0]))


def test_without_elasticity_a_price_change_is_never_safe(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    _, branches = _keys(fitted)
    s = _surface(con, catalog, fitted, ("price", "*"), ("fleet", branches[0]), use_elasticity=False)
    changed = np.array([v != 0 for v in s.x.values])
    assert changed.any()
    assert not s.safe[:, changed].any()
    assert set(s.reliability[:, changed].ravel()) <= {"reaction_ignored", "extrapolated"}
    assert s.safe[:, ~changed].any()  # fleet alone can still be safe


def test_safe_means_not_below_zero_and_in_the_observed_range(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, _ = _keys(fitted)
    s = _surface(con, catalog, fitted, ("price", classes[-1]), ("costs", "*"), size=11)
    assert s.d_profit is not None and s.output == "profit"
    tolerance = sign_tolerance(
        prepare_scenario(con, catalog, WhatIfRequest(), fitted).base  # the baseline of the data
    )
    out = np.where(np.abs(s.d_profit) <= tolerance, 0.0, s.d_profit)
    np.testing.assert_array_equal(s.safe, (out >= 0) & (s.reliability == OBSERVED))
    np.testing.assert_array_equal(
        s.borders,
        _neighbour_differs(out >= 0),
    )
    assert set(s.reliability.ravel()) <= set(RELIABILITY)


def _neighbour_differs(inside: np.ndarray) -> np.ndarray:
    ny, nx = inside.shape
    out = np.zeros_like(inside)
    for iy in range(ny):
        for ix in range(nx):
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                jy, jx = iy + dy, ix + dx
                if 0 <= jy < ny and 0 <= jx < nx and inside[jy, jx] != inside[iy, ix]:
                    out[iy, ix] = True
    return out


def test_unidentified_groups_list_the_groups_met_in_a_cell(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    fit = fitted.fit
    unmeasured = {
        g
        for g, est, se in zip(fit.groups, fit.estimate, fit.se, strict=True)
        if est - 1.96 * se <= 0 <= est + 1.96 * se
    }
    for cls in classes:
        s = _surface(con, catalog, fitted, ("price", cls), ("fleet", branches[0]))
        assert set(s.unidentified_groups) == ({cls} & unmeasured)
        codes = [n.code for n in s.notices]
        assert ("unidentified_elasticity" in codes) == (cls in unmeasured)
        if cls in unmeasured:
            assert not s.safe[:, [v != 0 for v in s.x.values]].any()


# ---- break-even lines and notices --------------------------------------------------------------


def test_a_line_exists_exactly_when_the_sign_changes(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    s = _surface(con, catalog, fitted, ("price", classes[0]), ("fleet", branches[0]))
    assert s.d_profit is not None
    outputs: list[tuple[Output, np.ndarray]] = [("revenue", s.d_revenue), ("profit", s.d_profit)]
    for output, z in outputs:
        assert (len(s.contours[output]) > 0) == bool((z >= 0).any() and (z < 0).any())
    for x0, y0, x1, y1 in s.contours["profit"]:
        assert s.x.values[0] <= min(x0, x1) and max(x0, x1) <= s.x.values[-1]
        assert s.y.values[0] <= min(y0, y1) and max(y0, y1) <= s.y.values[-1]


def _codes(s: Surface) -> list[str]:
    return [n.code for n in s.notices]


def test_notices_follow_the_scenario(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    price_only = _surface(con, catalog, fitted, ("price", classes[0]), ("price", classes[1]))
    assert _codes(price_only)[:2] == ["point_estimate", "interpolated_line"]
    assert "no_observed_range" not in _codes(price_only)
    assert "elasticity_off" not in _codes(price_only)

    capacity = _surface(con, catalog, fitted, ("price", classes[0]), ("fleet", branches[0]))
    assert "no_observed_range" in _codes(capacity)
    in_force = _surface(
        con,
        catalog,
        fitted,
        ("price", classes[0]),
        ("price", classes[1]),
        levers={"costs": {"*": 0.05}},
    )
    assert "no_observed_range" in _codes(in_force)
    off = _surface(
        con, catalog, fitted, ("price", classes[0]), ("price", classes[1]), use_elasticity=False
    )
    assert "elasticity_off" in _codes(off)
    zero_in_force = _surface(
        con,
        catalog,
        fitted,
        ("price", classes[0]),
        ("price", classes[1]),
        levers={"costs": {"*": 0.0}},
    )
    assert "no_observed_range" not in _codes(zero_in_force)


def test_a_lever_outside_the_filter_is_noticed_and_has_no_effect(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    classes, branches = _keys(fitted)
    s = _surface(
        con,
        catalog,
        fitted,
        ("price", classes[0]),
        ("fleet", branches[0]),
        filters={"class": [classes[1]]},
    )
    notice = next(n for n in s.notices if n.code == "lever_outside_filter")
    assert f"price:{classes[0]}" in notice.context["levers"]  # type: ignore[operator]
    assert np.all(s.d_revenue[s.y.values.index(0.0), :] == 0.0)  # price column of the idle class


# ---- errors ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("x", "y", "levers", "match"),
    [
        (("price", "SUV"), ("price", "SUV"), {}, "same lever value"),
        (("nope", "*"), ("fleet", "*"), {}, "unknown lever"),
        (("price", "NOPE"), ("fleet", "*"), {}, "unknown lever key"),
        (("costs", "BR01"), ("fleet", "*"), {}, "unknown lever key"),
        (("price", "SUV"), ("fleet", "*"), {"demand": {"*": 5.0}}, "out of range"),
        (("price", "SUV"), ("fleet", "*"), {"demand": {"NOPE": 0.1}}, "unknown lever key"),
    ],
)
def test_bad_requests_are_request_errors(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    x: tuple[str, str],
    y: tuple[str, str],
    levers: dict[str, dict[str, float]],
    match: str,
) -> None:
    with pytest.raises(RequestError, match=match):
        _surface(con, catalog, fitted, x, y, levers=levers)


# ---- revenue only ------------------------------------------------------------------------------


def test_a_revenue_only_profile_has_a_revenue_surface(tmp_path: Path) -> None:
    source = tmp_path / "bookings.csv"
    _bookings(source)
    cfg: Settings = make_settings(tmp_path).model_copy(update={"profiles_dir": PROFILES})
    result = run_flat(FLAT_PROFILE, source, settings=cfg)
    profile = tmp_path / "variant.yaml"
    profile.write_text(yaml.safe_dump(_revenue_only_whatif()), encoding="utf-8")
    flat = Catalog(load_registry(REGISTRY), load_profile(profile))
    flat_con = db.connect(result.database, read_only=True, settings=cfg)
    try:
        model = fit_model(flat_con, flat)
        rooms = sorted({s[1] for s in model.segments})  # segments are (hotel, room type)
        x, y = ("price", rooms[0]), ("price", rooms[1])
        s = compute_surface(flat_con, flat, WhatIfRequest(), AxisSpec(*x), AxisSpec(*y), 7, model)
        assert s.output == "revenue" and s.d_profit is None
        assert set(s.contours) == {"revenue"}
        for iy in range(s.d_revenue.shape[0]):
            for ix in range(s.d_revenue.shape[1]):
                p = prepare_scenario(
                    flat_con,
                    flat,
                    WhatIfRequest(levers={"price": {x[1]: s.x.values[ix], y[1]: s.y.values[iy]}}),
                    model,
                )
                d_rev, d_profit = point_delta(p.base, p.levers, p.model)
                assert d_profit is None
                assert s.d_revenue[iy, ix] == pytest.approx(d_rev, rel=1e-12, abs=1e-9)
        assert (s.safe == ((s.d_revenue >= 0) & (s.reliability == OBSERVED))).all()
    finally:
        flat_con.close()
