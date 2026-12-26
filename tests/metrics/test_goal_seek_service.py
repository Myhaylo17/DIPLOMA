"""Goal seek on a published tier-T database: targets, refusals, notices (ADR-0024).

The estimates of tier T are weak, so the tests put stated elasticities into the fit: every group
measured except where a test needs one that is not. What is reached is checked against
``point_delta`` of the simulator's own levers, never against a figure.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest
import yaml

from _support import FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.errors import ConfigError, RequestError
from kpitree.common.settings import Settings
from kpitree.engine.whatif import point_delta
from kpitree.etl.flat import run_flat
from kpitree.etl.paths import RunPaths
from kpitree.metrics.goal_seek import GoalRequest, GoalResult, seek, step_value
from kpitree.metrics.models import Catalog, Lever, load_profile, load_registry
from kpitree.metrics.whatif import (
    FittedModel,
    WhatIfRequest,
    fit_model,
    prepare_scenario,
    simulate_scenario,
)
from metrics.test_whatif_revenue_only import _bookings, _revenue_only_whatif

Levers = Mapping[str, Mapping[str, float]]


@pytest.fixture(scope="module")
def con(gold_t: tuple[RunPaths, Settings]) -> Iterator[duckdb.DuckDBPyConnection]:
    paths, cfg = gold_t
    connection = db.connect(paths.analytic_db, read_only=True, settings=cfg)
    try:
        yield connection
    finally:
        connection.close()


def with_estimates(model: FittedModel, **estimates: float) -> FittedModel:
    """The fit with stated elasticities (-0.7 by default), standard errors of 0.1 and a price range
    of -10 % to +10 %."""
    fit = model.fit
    n = len(fit.groups)
    return replace(
        model,
        fit=replace(
            fit,
            estimate=np.array([estimates.get(g, -0.7) for g in fit.groups]),
            cov=np.eye(n) * 0.01,
            log_price_low=np.full(n, np.log(0.9)),
            log_price_high=np.full(n, np.log(1.1)),
        ),
    )


@pytest.fixture(scope="module")
def fitted(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> FittedModel:
    return with_estimates(fit_model(con, catalog))


def _seek(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    model: FittedModel,
    lever: str,
    key: str,
    *,
    share: float | None = 0.01,
    delta: float | None = None,
    metric: str = "revenue",
    levers: Levers | None = None,
    filters: Mapping[str, list[str]] | None = None,
    use_elasticity: bool = True,
) -> GoalResult:
    scenario = WhatIfRequest(levers or {}, use_elasticity, filters or {})
    request = GoalRequest(metric, lever, key, scenario, delta=delta, share=share)
    return seek(con, catalog, request, model)


def _codes(res: GoalResult) -> set[str]:
    return {n.code for n in res.notices}


# ---- solutions -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lever", "key", "share", "levers"),
    [
        ("price", "ECON", 0.004, {}),
        ("price", "*", 0.02, {}),
        ("price", "*", -0.03, {"price": {"ECON": 0.05}, "fleet": {"*": -0.1}}),
        ("price", "SUV", 0.03, {"price": {"*": 0.04, "SUV": -0.2}, "demand": {"SUV": 0.1}}),
        ("demand", "*", 0.05, {"price": {"*": 0.02}}),
        ("demand", "COMP", -0.02, {}),
        ("fleet", "*", 0.1, {"demand": {"*": 0.3}}),
    ],
)
def test_the_answer_fed_back_into_the_simulator_gives_the_target(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    fitted: FittedModel,
    lever: str,
    key: str,
    share: float,
    levers: Levers,
) -> None:
    res = _seek(con, catalog, fitted, lever, key, share=share, levers=levers)
    assert res.status == "solved" and res.solution is not None and res.on_step is not None
    assert res.target == share * res.baseline
    for setting in (res.solution, res.on_step):
        assert setting.levers[lever][key] == setting.value
        p = prepare_scenario(con, catalog, WhatIfRequest(levers=setting.levers), fitted)
        assert point_delta(p.base, p.levers, p.model)[0] == setting.achieved
        assert float(p.base.revenue.sum()) == res.baseline
    assert res.tolerance is not None
    assert abs(res.solution.achieved - res.target) <= res.tolerance
    # the other levers are the ones of the request
    rest = {(a, b): v for a, m in levers.items() for b, v in m.items() if (a, b) != (lever, key)}
    got = {(a, b): v for a, m in res.solution.levers.items() for b, v in m.items()}
    assert got.pop((lever, key)) == res.solution.value
    assert got == rest


def test_the_point_of_a_simulation_is_the_achieved_change(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    res = _seek(con, catalog, fitted, "price", "PREM", share=0.003)
    assert res.solution is not None
    sim = simulate_scenario(con, catalog, WhatIfRequest(levers=res.solution.levers), fitted)
    assert sim.revenue.point == res.solution.achieved
    assert sim.revenue.baseline == res.baseline


def test_a_value_already_set_for_the_key_is_replaced(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    plain = _seek(con, catalog, fitted, "price", "ECON", share=0.004)
    replaced = _seek(
        con, catalog, fitted, "price", "ECON", share=0.004, levers={"price": {"ECON": 0.21}}
    )
    assert replaced == plain
    assert plain.request.scenario.levers == {}


def test_star_moves_only_the_values_without_their_own(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    res = _seek(con, catalog, fitted, "price", "*", levers={"price": {"ECON": 0.0, "SUV": 0.05}})
    assert res.solution is not None
    assert res.solution.levers["price"] == {"ECON": 0.0, "SUV": 0.05, "*": res.solution.value}
    kept = next(n for n in res.notices if n.code == "explicit_keys_kept")
    assert kept.context == {"keys": ["ECON", "SUV"]}
    in_force = next(n for n in res.notices if n.code == "other_levers_in_force")
    assert in_force.context == {"levers": ["price:SUV"]}  # 0 changes nothing


def test_a_target_as_an_amount_or_a_share_is_the_same(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    a = _seek(con, catalog, fitted, "demand", "*", share=0.02)
    b = _seek(con, catalog, fitted, "demand", "*", share=None, delta=0.02 * a.baseline)
    assert a.solution == b.solution and a.target == b.target


def test_the_unreachable_range_is_attained(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    res = _seek(con, catalog, fitted, "price", "ECON", share=0.9)
    assert res.status == "unreachable" and res.solution is None and res.on_step is None
    assert res.lowest is not None and res.highest is not None
    assert res.lowest.change < res.highest.change < res.target
    for end in (res.lowest, res.highest):
        p = prepare_scenario(
            con, catalog, WhatIfRequest(levers={"price": {"ECON": end.value}}), fitted
        )
        assert point_delta(p.base, p.levers, p.model)[0] == pytest.approx(end.change, rel=1e-12)
        assert res.lever.min <= end.value <= res.lever.max
    again = _seek(con, catalog, fitted, "price", "ECON", share=None, delta=res.highest.change)
    assert again.status == "solved"


def test_the_solution_reports_the_cap(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    free = _seek(con, catalog, fitted, "demand", "*", share=-0.05)
    assert free.cells_capped == 0 and free.cells > 0 and free.u_cap == 0.92
    held = _seek(con, catalog, fitted, "fleet", "*", share=0.05, levers={"demand": {"*": 0.3}})
    assert held.status == "solved" and 0 < held.cells_capped < held.cells


def test_extrapolation_follows_the_observed_range(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    near = _seek(con, catalog, fitted, "price", "*", share=0.01)
    far = _seek(con, catalog, fitted, "price", "*", share=0.06)
    assert near.solution is not None and far.solution is not None
    assert near.solution.value < 0.1 < far.solution.value
    assert not near.extrapolation and "extrapolation_risk" not in _codes(near)
    assert far.extrapolation and "extrapolation_risk" in _codes(far)
    for res in (near, far):
        assert res.observed is not None
        assert res.observed.range_low == pytest.approx(-0.1)
        assert res.observed.range_high == pytest.approx(0.1)
    off = _seek(con, catalog, fitted, "price", "*", share=0.2, use_elasticity=False)
    assert off.solution is not None and off.solution.value > 0.1
    assert off.observed is None and not off.extrapolation, "the simulator does not check it either"
    demand = _seek(con, catalog, fitted, "demand", "*")
    assert demand.observed is None and not demand.extrapolation
    assert "no_observed_range" in _codes(demand)


# ---- refusals ------------------------------------------------------------------------------------


def test_profit_is_refused_without_a_number(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    for metric in catalog.profile.metrics:
        res = _seek(con, catalog, fitted, "price", "ECON", metric=metric)
        assert (res.reason == "metric_unsupported") == (metric != "revenue"), metric
        if metric != "revenue":
            assert res.status == "refused" and res.solution is None
            assert "%" not in res.message
            # E4 tested the forecast of revenue and of the signed sum, not of a single cost.
            assert ("E4" in res.message) == (metric == "profit"), metric
            # A target of this metric must not be shown as an amount of revenue.
            assert res.target is None and res.baseline is None
    with pytest.raises(ConfigError):
        _seek(con, catalog, fitted, "price", "ECON", metric="nope")


@pytest.mark.parametrize("use_elasticity", [True, False])
def test_a_price_whose_effect_is_not_measured_is_refused(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel, use_elasticity: bool
) -> None:
    weak = with_estimates(fitted, SUV=-0.1, VAN=-0.05)  # +/- 0.196 contains 0
    for key in ("SUV", "*"):
        res = _seek(con, catalog, weak, "price", key, use_elasticity=use_elasticity)
        assert res.status == "refused" and res.reason == "reaction_not_measured"
        dim = catalog.profile.dimensions["class"]
        assert dim.value_text("SUV") in res.message
        assert (dim.value_text("VAN") in res.message) == (key == "*")
    # measured groups, a selection without the weak ones, and other kinds of lever still work
    assert _seek(con, catalog, weak, "price", "ECON", share=0.004).status == "solved"
    only = {"class": ["ECON", "COMP"]}
    assert _seek(con, catalog, weak, "price", "*", filters=only).status == "solved"
    own = {"price": {"SUV": 0.0, "VAN": 0.0}}
    assert _seek(con, catalog, weak, "price", "*", share=0.004, levers=own).status == "solved"
    assert _seek(con, catalog, weak, "demand", "*").status == "solved"


def test_an_unmeasured_price_in_force_is_a_notice(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    weak = with_estimates(fitted, SUV=-0.1)
    res = _seek(con, catalog, weak, "demand", "*", levers={"price": {"SUV": 0.05}})
    note = next(n for n in res.notices if n.code == "unmeasured_in_force")
    assert res.status == "solved" and note.context == {"groups": ["SUV"]}
    calm = _seek(con, catalog, weak, "demand", "*", levers={"price": {"ECON": 0.05}})
    assert "unmeasured_in_force" not in _codes(calm)


def test_levers_that_cannot_move_revenue_are_refused(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    cost = _seek(con, catalog, fitted, "costs", "*")
    assert (cost.status, cost.reason) == ("refused", "lever_no_effect")
    outside = _seek(con, catalog, fitted, "price", "SUV", filters={"class": ["ECON"]})
    assert outside.reason == "lever_no_effect" and "lever_outside_filter" in _codes(outside)
    classes = {s[0]: 0.0 for s in fitted.segments}
    nothing_left = _seek(con, catalog, fitted, "price", "*", levers={"price": classes})
    assert nothing_left.reason == "lever_no_effect"


def test_an_unchanged_capacity_effect_is_refused_without_a_cap(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel, tmp_path: Path
) -> None:
    data: dict[str, Any] = yaml.safe_load((PROFILES / "car_rental.yaml").read_text("utf-8"))
    data["capabilities"]["capacity_cap"] = False
    path = tmp_path / "no_cap.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    no_cap = Catalog(load_registry(REGISTRY), load_profile(path))
    res = _seek(con, no_cap, fitted, "fleet", "*")
    assert res.u_cap is None
    assert (res.status, res.reason) == ("refused", "lever_no_effect")


def test_bad_requests_are_request_errors(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, fitted: FittedModel
) -> None:
    for lever, key in (("nope", "*"), ("price", "nope"), ("costs", "ECON")):
        with pytest.raises(RequestError, match="unknown lever"):
            _seek(con, catalog, fitted, lever, key)
    with pytest.raises(RequestError, match="out of range"):
        _seek(con, catalog, fitted, "price", "*", levers={"demand": {"*": 9.0}})
    for share, delta in ((None, None), (0.1, 5.0), (float("nan"), None), (None, float("inf"))):
        with pytest.raises(RequestError, match="target"):
            _seek(con, catalog, fitted, "price", "*", share=share, delta=delta)
    with pytest.raises(RequestError, match="finite"):
        _seek(con, catalog, fitted, "price", "*", share=1e308)


# ---- slider steps --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limits", "value", "expected"),
    [
        ((-0.3, 0.3, 0.01), 0.0449, 0.04),
        ((-0.3, 0.3, 0.01), -0.0451, -0.05),
        ((-0.3, 0.3, 0.01), 0.3, 0.3),
        ((-0.3, 0.3, 0.01), -0.0001, 0.0),
        ((-0.1, 0.25, 0.1), 0.25, 0.2),  # the last position of the slider, not its limit
    ],
)
def test_the_step_is_the_nearest_slider_position(
    limits: tuple[float, float, float], value: float, expected: float
) -> None:
    lo, hi, step = limits
    lever = Lever(label="L", kind="price", min=lo, max=hi, step=step, affects=["revenue"])
    assert step_value(lever, value) == expected


# ---- a profile without costs and capacity --------------------------------------------------------


def test_a_flat_profile_with_what_if_works(tmp_path: Path) -> None:
    source = tmp_path / "bookings.csv"
    _bookings(source)
    settings = make_settings(tmp_path).model_copy(update={"profiles_dir": PROFILES})
    result = run_flat(FLAT_PROFILE, source, settings=settings)
    profile = tmp_path / "variant.yaml"
    profile.write_text(yaml.safe_dump(_revenue_only_whatif()), encoding="utf-8")
    catalog = Catalog(load_registry(REGISTRY), load_profile(profile))
    con = db.connect(result.database, read_only=True, settings=settings)
    try:
        model = with_estimates(fit_model(con, catalog))
        res = _seek(con, catalog, model, "price", "*", share=0.02)
    finally:
        con.close()
    assert res.status == "solved" and res.solution is not None and res.u_cap is None
    # one elasticity and no cap: revenue follows (1 + v)^(1 - 0.7)
    assert res.solution.value == pytest.approx(1.02 ** (1 / 0.3) - 1, rel=1e-9)
    assert res.cells_capped == 0
