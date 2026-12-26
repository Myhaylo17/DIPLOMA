"""What-If service on a published tier-T gold database, and the profile's what-if section."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest
import yaml

from _support import PROFILES, REGISTRY
from kpitree.common.errors import ConfigError, RequestError
from kpitree.engine.whatif import QUANTILES, Baseline, BreakEven
from kpitree.metrics.models import Catalog, load_profile, load_registry
from kpitree.metrics.whatif import (
    FittedModel,
    ModelCache,
    Robustness,
    Unmeasured,
    Verdict,
    WhatIfRequest,
    WhatIfResult,
    _price_bar_notice,
    fit_model,
    reaction_unmeasured,
    simulate_scenario,
    unmeasured_groups,
    unmeasured_of,
    verdict_of,
)


def _profile_dict() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(
        (PROFILES / "car_rental.yaml").read_text(encoding="utf-8")
    )
    return data


def _load(tmp_path: Path, data: dict[str, Any]) -> Catalog:
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return Catalog(load_registry(REGISTRY), load_profile(path))


@pytest.fixture
def model(gold: duckdb.DuckDBPyConnection, catalog: Catalog) -> FittedModel:
    return fit_model(gold, catalog)


def run(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel, **kw: Any
) -> WhatIfResult:
    return simulate_scenario(gold, catalog, WhatIfRequest(**kw), model)


def last_year(gold: duckdb.DuckDBPyConnection, column: str) -> float:
    # column comes from this test's literals, never from input
    value: float = gold.execute(
        f"SELECT sum({column})::DOUBLE FROM gold_kpi_agg "
        "WHERE period > (SELECT max(period) FROM gold_kpi_agg) - INTERVAL 12 MONTH"
    ).fetchall()[0][0]
    return value


# ---- profile section --------------------------------------------------------------------------


def test_shipped_profile_has_whatif(catalog: Catalog) -> None:
    w = catalog.profile.whatif
    assert w is not None and w.u_cap == 0.92 and w.n_draws == 1000
    assert {lv.kind for lv in w.levers.values()} == {"price", "capacity", "demand", "cost"}
    assert w.levers["costs"].affects == ["profit"]
    assert {"dim_cost_rules", "maintenance_pct"} <= catalog.allow_list


def test_revenue_only_profile_needs_no_cost_fields(tmp_path: Path) -> None:
    """A hotel-like profile (Phase 7) declares a what-if without capacity or costs."""
    data = {
        "id": "hotel_like",
        "label": "Hotel",
        "data_label": "Real data",
        "currency": {"code": "EUR", "symbol": "€"},
        "source": {
            "monthly": {"table": "hotel_kpi_agg", "time_column": "period"},
            "measures": {"rented_days": "room_nights", "revenue": "revenue"},
        },
        "dimensions": {"room_type": {"column": "room_type", "label": "Room type"}},
        "segment_by": ["room_type"],
        "default_metric": "revenue",
        "metrics": {"revenue": {"factors": ["volume", "demand_mix", "price"]}},
        "capabilities": {"scd2_audit": False, "whatif": True, "capacity_cap": False},
        "whatif": {
            "elasticity": {
                "quantity": "rented_days",
                "revenue": "revenue",
                "group_by": "room_type",
            },
            "levers": {
                "price": {
                    "label": "Price",
                    "kind": "price",
                    "by": "room_type",
                    "min": -0.2,
                    "max": 0.2,
                    "step": 0.01,
                    "affects": ["revenue"],
                }
            },
        },
    }
    cat = _load(tmp_path, data)
    assert cat.profile.whatif is not None and not cat.profile.whatif.costs.any


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("whatif"),
        lambda d: d["whatif"].pop("capacity"),
        lambda d: d["whatif"]["costs"].pop("variable"),
        lambda d: d["whatif"].update(costs={}),
        lambda d: d["whatif"]["elasticity"].update(group_by="colour"),
        lambda d: d["whatif"]["elasticity"].update(quantity="nights"),
        lambda d: d["whatif"]["levers"]["price"].update(min=0.05),
        lambda d: d["whatif"]["levers"]["price"].update(min=-1.0),
        lambda d: d["whatif"]["levers"]["price"].update(by="colour"),
        lambda d: d["whatif"]["levers"]["price"].update(kind="tax"),
        lambda d: d["whatif"].update(u_cap=1.5),
        lambda d: d["whatif"]["costs"]["revenue_share"].update(table="Bad Table"),
        lambda d: d["whatif"].update(extra=1),
    ],
)
def test_invalid_whatif_sections_are_rejected(tmp_path: Path, change: Any) -> None:
    data = _profile_dict()
    change(data)
    with pytest.raises(ConfigError, match="invalid profile"):
        _load(tmp_path, data)


# ---- fit ---------------------------------------------------------------------------------------


def test_fit_on_gold(model: FittedModel, gold: duckdb.DuckDBPyConnection) -> None:
    fit = model.fit
    n_months = gold.execute("SELECT count(DISTINCT period) FROM gold_kpi_agg").fetchall()[0][0]
    assert fit.groups == ("COMP", "ECON", "PREM", "SUV", "VAN")
    assert fit.n_periods == n_months
    assert fit.n_cells + fit.n_dropped == len(model.segments) * n_months
    assert np.all(np.isfinite(fit.estimate)) and np.all(fit.se > 0) and fit.sigma > 0
    assert np.all(fit.log_price_low <= 0) and np.all(fit.log_price_high >= 0)
    assert "$start" in model.query.sql


def test_model_cache_fits_once_per_data_version(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    cache = ModelCache()
    a = cache.get(gold, catalog, "v1")
    assert cache.get(gold, catalog, "v1") is a
    assert cache.get(gold, catalog, "v2") is not a


# ---- simulation --------------------------------------------------------------------------------


def test_no_levers_reproduce_the_last_twelve_months(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model)
    assert r.revenue.baseline == pytest.approx(last_year(gold, "revenue"), rel=1e-12)
    assert r.profit is not None
    assert r.profit.baseline == pytest.approx(last_year(gold, "profit"), rel=1e-9)
    for s in (r.revenue, r.profit):
        assert s.point == 0.0 and s.change.median == 0.0 and s.change.probability_positive == 0
    assert len(r.horizon) == 12 and r.horizon[0].year == r.baseline_months[0].year + 1
    assert r.n_draws == 1000 and not r.extrapolation_risk


def test_identical_levers_identical_output(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    lev = {"price": {"SUV": 0.05}, "fleet": {"*": 0.1}}
    a = run(gold, catalog, model, levers=lev)
    b = run(gold, catalog, model, levers={"fleet": {"*": 0.1}, "price": {"SUV": 0.05}})
    assert a.seed == b.seed
    assert a.revenue == b.revenue and a.profit == b.profit
    assert a.fan_revenue == b.fan_revenue and a.tornado == b.tornado
    c = run(gold, catalog, model, levers={"price": {"SUV": 0.06}, "fleet": {"*": 0.1}})
    assert c.seed != a.seed


def test_star_key_and_explicit_override(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    every = run(gold, catalog, model, levers={"price": {"*": 0.05}})
    spelled = run(
        gold,
        catalog,
        model,
        levers={"price": {c: 0.05 for c in ("COMP", "ECON", "PREM", "SUV", "VAN")}},
    )
    assert every.revenue.point == pytest.approx(spelled.revenue.point, rel=1e-12)
    mixed = run(gold, catalog, model, levers={"price": {"*": 0.05, "SUV": 0.0}})
    no_suv = run(
        gold, catalog, model, levers={"price": {c: 0.05 for c in ("COMP", "ECON", "PREM", "VAN")}}
    )
    assert mixed.revenue.point == pytest.approx(no_suv.revenue.point, rel=1e-12)


def test_cost_lever_moves_profit_only(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, levers={"costs": {"*": 0.1}})
    assert r.revenue.point == 0.0 and r.revenue.change.quantiles[0.975] == 0.0
    assert r.profit is not None and r.profit.point < 0
    costs = last_year(gold, "variable_costs") + last_year(gold, "fixed_costs")
    assert r.profit.point == pytest.approx(-0.1 * costs, rel=1e-9)


def test_intervals_fan_and_probability(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, levers={"price": {"*": -0.1}})
    ch = r.revenue.change
    lo95, hi95 = ch.interval(0.95)
    lo50, hi50 = ch.interval(0.50)
    assert lo95 <= lo50 <= ch.median <= hi50 <= hi95
    assert 0 <= ch.probability_positive <= 1
    assert [f.month for f in r.fan_revenue] == list(r.horizon)
    for f in r.fan_revenue:
        assert list(f.level) == list(QUANTILES)
        assert f.level[0.025] <= f.level[0.5] <= f.level[0.975]
    total_median_of_months = sum(f.change[0.5] for f in r.fan_revenue)
    assert np.sign(total_median_of_months) == np.sign(ch.median)


@pytest.mark.parametrize("levers", [{}, {"price": {"SUV": 0.05}, "fleet": {"*": -0.1}}])
@pytest.mark.parametrize("filters", [{}, {"class": ["SUV"]}])
def test_the_monthly_baseline_is_the_history_whatever_the_levers(
    gold: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    model: FittedModel,
    levers: dict[str, dict[str, float]],
    filters: dict[str, list[str]],
) -> None:
    # Audit H2: it was the mean of the noisy draws and moved with every slider.
    r = run(gold, catalog, model, levers=levers, filters=filters)
    classes = filters.get("class") or [
        str(c) for (c,) in gold.execute("SELECT DISTINCT class_id FROM gold_kpi_agg").fetchall()
    ]
    rows = gold.execute(
        "SELECT period, sum(revenue)::DOUBLE, sum(profit)::DOUBLE FROM gold_kpi_agg "
        "WHERE class_id IN (SELECT unnest($classes)) GROUP BY period ORDER BY period",
        {"classes": classes},
    ).fetchall()
    # Tier T has fewer than twelve months; the months before its first one are zero.
    known = {period: (revenue, profit) for period, revenue, profit in rows}
    history = [known.get(m, (0.0, 0.0)) for m in r.baseline_months]
    assert sum(1 for h in history if h[0] > 0) == min(len(rows), 12)
    assert r.fan_profit is not None and r.profit is not None
    for i, fan in ((0, r.fan_revenue), (1, r.fan_profit)):
        assert [f.baseline for f in fan] == pytest.approx([h[i] for h in history], abs=0.005)
    assert sum(f.baseline for f in r.fan_revenue) == pytest.approx(r.revenue.baseline)
    assert sum(f.baseline for f in r.fan_profit) == pytest.approx(r.profit.baseline)


def test_tornado_reports_revenue_and_profit(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model)
    bars = r.tornado
    assert [b.rank for b in bars] == list(range(1, len(bars) + 1))
    n_classes, n_branches = len(model.fit.groups), len({s[1] for s in r.segments})
    assert len(bars) == 2 * n_classes + n_branches + 1
    cost = next(b for b in bars if b.lever == "costs")
    assert cost.revenue_low == cost.revenue_high == 0.0
    assert cost.profit_low is not None and cost.profit_high is not None
    assert cost.profit_low > 0 > cost.profit_high
    spreads = [abs((b.profit_high or 0) - (b.profit_low or 0)) for b in bars]
    assert spreads == sorted(spreads, reverse=True)


def test_a_price_bar_says_when_the_reaction_is_not_measured(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    """Audit A1-08: such a bar was ranked by its point estimate without a word."""
    # Tier T measures no group; here all but SUV are exact.
    exact = np.zeros_like(model.fit.cov)
    k = model.fit.groups.index("SUV")
    exact[k, k] = model.fit.cov[k, k]
    model = replace(model, fit=replace(model.fit, cov=exact))
    assert unmeasured_groups(model.fit) == {"SUV"}
    for b in run(gold, catalog, model).tornado:
        assert b.unmeasured == (b.lever == "price" and b.key == "SUV")
        assert b.notice == (
            f"Class {b.key}: the bar is a point estimate, because the data do not show how demand "
            "reacts to the price."
            if b.unmeasured
            else None
        )
    off = run(gold, catalog, model, use_elasticity=False).tornado
    assert not any(b.unmeasured or b.notice for b in off)


def test_the_mark_does_not_move_the_tornado(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    exact = replace(model, fit=replace(model.fit, cov=np.zeros_like(model.fit.cov)))
    marked, plain = run(gold, catalog, model).tornado, run(gold, catalog, exact).tornado
    assert any(b.unmeasured for b in marked) and not any(b.unmeasured for b in plain)
    assert [replace(b, notice=None) for b in marked] == list(plain)


def test_a_bar_over_several_groups_names_those_with_rentals(
    gold: duckdb.DuckDBPyConnection, model: FittedModel, tmp_path: Path
) -> None:
    data = _profile_dict()
    del data["whatif"]["levers"]["price"]["by"]
    data["dimensions"]["class"]["value_labels"] = {"SUV": "Large"}
    catalog = _load(tmp_path, data)
    w = catalog.profile.whatif
    assert w is not None
    wide = model.fit.cov + 100 * np.eye(len(model.fit.groups))  # nothing is measured
    fit = replace(model.fit, cov=wide)
    bar = next(b for b in run(gold, catalog, replace(model, fit=fit)).tornado if b.lever == "price")
    names = ", ".join("Large (SUV)" if g == "SUV" else g for g in model.fit.groups)
    assert bar.key == "*" and bar.notice is not None
    assert bar.notice.startswith(f"Class {names}: the bar is a point estimate")

    n = len(fit.groups)
    rented = np.ones((n, 2))
    rented[fit.groups.index("SUV")] = 0.0
    base = Baseline(np.arange(n), rented, rented, rented)
    everything = np.ones(n, dtype=bool)
    notice = _price_bar_notice(catalog, w, base, fit, everything)
    assert notice is not None and "SUV" not in notice
    only = np.arange(n) == fit.groups.index("SUV")
    assert _price_bar_notice(catalog, w, base, fit, only) is None


def test_extrapolation_flag(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    fit = model.fit
    k = fit.groups.index("SUV")
    inside = float(np.expm1(fit.log_price_high[k])) * 0.5
    outside = min(0.3, float(np.expm1(fit.log_price_high[k])) + 0.01)
    assert not run(gold, catalog, model, levers={"price": {"SUV": inside}}).extrapolation_risk
    r = run(gold, catalog, model, levers={"price": {"SUV": outside}})
    assert r.extrapolation_risk and r.extrapolation[0].key == "SUV"
    assert any(n.code == "extrapolation_risk" for n in r.notices)
    off = run(gold, catalog, model, levers={"price": {"SUV": outside}}, use_elasticity=False)
    assert not off.extrapolation_risk and any(n.code == "elasticity_off" for n in off.notices)
    assert off.revenue.point == pytest.approx(outside * _suv_revenue(gold), rel=1e-9)


def _suv_revenue(gold: duckdb.DuckDBPyConnection) -> float:
    value: float = gold.execute(
        "SELECT sum(revenue)::DOUBLE FROM gold_kpi_agg WHERE class_id = 'SUV' "
        "AND period > (SELECT max(period) FROM gold_kpi_agg) - INTERVAL 12 MONTH"
    ).fetchall()[0][0]
    return value


def test_filters_restrict_the_baseline(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, filters={"class": ["SUV"]})
    assert {s[0] for s in r.segments} == {"SUV"}
    assert r.revenue.baseline == pytest.approx(_suv_revenue(gold), rel=1e-12)
    baseline_query = r.queries[1]
    assert "SUV" not in baseline_query.sql and baseline_query.params["f_class"] == ["SUV"]


@pytest.mark.parametrize(
    "levers",
    [
        {"tax": {"*": 0.1}},
        {"price": {"TRUCK": 0.1}},
        {"costs": {"BR01": 0.1}},
        {"price": {"SUV": 0.9}},
        {"price": {"SUV": float("nan")}},
    ],
)
def test_bad_levers_are_rejected(
    gold: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    model: FittedModel,
    levers: dict[str, dict[str, float]],
) -> None:
    with pytest.raises(RequestError):
        run(gold, catalog, model, levers=levers)


def test_disabled_profile_refuses(
    gold: duckdb.DuckDBPyConnection, tmp_path: Path, model: FittedModel
) -> None:
    data = _profile_dict()
    data["capabilities"]["whatif"] = False
    cat = _load(tmp_path, data)
    with pytest.raises(RequestError, match="disabled"):
        fit_model(gold, cat)
    with pytest.raises(RequestError, match="disabled"):
        simulate_scenario(gold, cat, WhatIfRequest(), model)


def test_seed_differs_between_selections_and_idle_keys_are_noted(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    suv = run(gold, catalog, model, levers={"price": {"*": 0.1}}, filters={"class": ["SUV"]})
    econ = run(gold, catalog, model, levers={"price": {"*": 0.1}}, filters={"class": ["ECON"]})
    assert suv.seed != econ.seed
    idle = run(gold, catalog, model, levers={"price": {"ECON": 0.1}}, filters={"class": ["SUV"]})
    assert idle.revenue.point == 0.0
    notice = next(n for n in idle.notices if n.code == "lever_outside_filter")
    assert notice.context["levers"] == ["price:ECON"]


def test_fleet_alone_adds_no_revenue_in_the_service(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, levers={"fleet": {"*": 0.5}})
    assert r.revenue.point == 0.0 and r.revenue.change.quantiles[0.975] == 0.0
    assert r.revenue.change.quantiles[0.025] == 0.0
    fan_baseline = sum(f.baseline for f in r.fan_revenue)
    assert fan_baseline == pytest.approx(r.revenue.baseline, rel=0.01)


# ---- decision robustness (ADR-0020, amendment) -------------------------------------------------


@pytest.mark.parametrize(
    ("estimate", "se", "crossings", "gains_below", "expected"),
    [
        (-0.5, 0.1, (-1.0,), False, "holds"),
        (-1.5, 0.1, (-1.0,), False, "fails"),
        (-1.5, 0.1, (-1.0,), True, "holds"),
        (-1.1, 0.1, (-1.0,), False, "undecided"),
        (-0.1, 0.2, (-1.0,), False, "unmeasured"),
        (-0.8, 0.5, (-1.0,), False, "unmeasured"),  # the interval has both 0 and the break-even
        (-0.5, 0.1, (), True, "holds"),
        (-0.5, 0.1, (), False, "fails"),
        (-1.5, 0.1, (-2.0, -1.0), False, "holds"),
        (-1.5, 0.3, (-2.0, -1.0), False, "undecided"),
        (0.8, 0.1, (-1.0,), False, "holds"),
    ],
)
def test_verdicts(
    estimate: float, se: float, crossings: tuple[float, ...], gains_below: bool, expected: str
) -> None:
    assert verdict_of(estimate, se, BreakEven(crossings, gains_below)) == expected


def test_robustness_covers_the_moved_groups_and_adds_up(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    levers = {"price": {"SUV": 0.1, "ECON": -0.05, "VAN": 0.0}, "fleet": {"*": 0.1}}
    r = run(gold, catalog, model, levers=levers)
    assert [(x.group, x.price_change) for x in r.robustness] == [
        ("ECON", pytest.approx(-0.05)),
        ("SUV", pytest.approx(0.1)),
    ]
    fleet_only = run(gold, catalog, model, levers={"fleet": {"*": 0.1}})
    assert r.profit is not None and fleet_only.profit is not None
    assert sum(x.effect for x in r.robustness) == pytest.approx(
        r.profit.point - fleet_only.profit.point, rel=1e-9
    )
    assert fleet_only.robustness == ()


def test_robustness_needs_the_elasticity(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, levers={"price": {"*": 0.1}}, use_elasticity=False)
    assert r.robustness == ()


def test_different_price_changes_in_one_group_are_reported_not_guessed(
    gold: duckdb.DuckDBPyConnection, model: FittedModel, tmp_path: Path
) -> None:
    data = _profile_dict()
    data["whatif"]["levers"]["local"] = {**data["whatif"]["levers"]["price"], "by": "branch"}
    catalog = _load(tmp_path, data)
    r = run(gold, catalog, model, levers={"local": {"BR01": 0.1}})
    assert r.robustness == () and "robustness_mixed_prices" in [n.code for n in r.notices]
    assert run(gold, catalog, model, levers={"local": {"*": 0.1}}).robustness != ()


# ---- unmeasured price reactions (ADR-0021, decision D) -----------------------------------------


def _entry(group: str, effect: float, verdict: Verdict) -> Robustness:
    return Robustness(
        group=group,
        price_change=0.1,
        effect=effect,
        break_even=BreakEven((-1.0,), False),
        verdict=verdict,
        margin_se=None if verdict == "unmeasured" else 1.0,
    )


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        ([_entry("A", -4.0, "unmeasured"), _entry("B", 6.0, "holds")], Unmeasured(("A",), False)),
        ([_entry("A", -6.0, "unmeasured"), _entry("B", 4.0, "holds")], Unmeasured(("A",), True)),
        ([_entry("A", 5.0, "unmeasured"), _entry("B", -5.0, "fails")], Unmeasured(("A",), True)),
        ([_entry("A", 0.0, "unmeasured"), _entry("B", 3.0, "holds")], Unmeasured(("A",), False)),
        (
            [
                _entry("A", 1.0, "unmeasured"),
                _entry("B", -2.0, "unmeasured"),
                _entry("C", 1.0, "holds"),
            ],
            Unmeasured(("A", "B"), True),
        ),
        ([_entry("A", 0.0, "unmeasured"), _entry("B", 0.0, "holds")], Unmeasured(("A",), False)),
        ([_entry("A", 7.0, "holds"), _entry("B", 2.0, "undecided")], None),
        ([], None),
    ],
    ids=[
        "below half",
        "above half",
        "exactly half, signs differ",
        "unmeasured effect zero",
        "two groups",
        "all effects zero",
        "none unmeasured",
        "no entries",
    ],
)
def test_unmeasured_groups_and_whether_they_lead(
    entries: list[Robustness], expected: Unmeasured | None
) -> None:
    assert unmeasured_of(entries) == expected


def test_unmeasured_follows_the_robustness_of_a_run(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    r = run(gold, catalog, model, levers={"price": {"*": 0.1}})
    assert r.unmeasured == unmeasured_of(r.robustness)
    assert r.unmeasured is not None
    assert r.unmeasured.groups == tuple(x.group for x in r.robustness if x.verdict == "unmeasured")


def test_unmeasured_is_absent_without_a_price_reaction_to_report(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, model: FittedModel
) -> None:
    assert (
        run(gold, catalog, model, levers={"price": {"*": 0.1}}, use_elasticity=False).unmeasured
        is None
    )
    assert run(gold, catalog, model).unmeasured is None
    assert (
        run(gold, catalog, model, levers={"fleet": {"*": 0.1}, "costs": {"*": 0.05}}).unmeasured
        is None
    )


@pytest.mark.parametrize(
    ("estimate", "se", "expected"),
    [
        (-1.0, 0.5, False),
        (-0.98, 0.5, True),
        (0.0, 0.0, True),
        (0.3, 0.1, False),
        (-0.06, 0.17, True),
    ],
)
def test_a_reaction_is_unmeasured_when_its_interval_contains_zero(
    estimate: float, se: float, expected: bool
) -> None:
    assert reaction_unmeasured(estimate, se) is expected
