"""Scenario backtest service on tier-T data copies: no leakage, replayed levers, the split of the
error and the cases that have no replay (ADR-0022 F4). The engine's own laws are in
tests/engine/test_backtest.py."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pytest
import yaml

from _support import FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.errors import EngineError, RequestError
from kpitree.common.settings import Settings
from kpitree.engine.whatif import Levers, point_delta
from kpitree.etl.flat import run_flat
from kpitree.etl.paths import RunPaths
from kpitree.metrics import backtest as service
from kpitree.metrics.backtest import (
    BacktestDetail,
    OutcomeRow,
    resolve_horizon,
    run_backtest,
)
from kpitree.metrics.models import Catalog, load_profile, load_registry
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import (
    add_months,
    engine_model,
    fit_model,
    history_profit,
    read_baseline,
    whatif_def,
)
from metrics.test_whatif_revenue_only import HEADER, _revenue_only_whatif

Variant = Callable[..., AbstractContextManager[duckdb.DuckDBPyConnection]]
DEFAULT = Period(date(2023, 5, 1), date(2023, 7, 1))  # tier T has six months: H = 6 // 3 = 2
RELATIVE = 1e-12
LATER = "period >= DATE '2023-05-01'"


def _scale(**factors: float) -> str:
    sets = ", ".join(f"{c} = {c} * {f}" for c, f in factors.items())
    return f"UPDATE gold_kpi_agg SET {sets} WHERE {LATER}"


@pytest.fixture(scope="module")
def con(gold_t: tuple[RunPaths, Settings]) -> Iterator[duckdb.DuckDBPyConnection]:
    paths, cfg = gold_t
    connection = db.connect(paths.analytic_db, read_only=True, settings=cfg)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def variant(gold_t: tuple[RunPaths, Settings], tmp_path: Path) -> Variant:
    """``variant(*sql)``: a read-only connection to a copy of the data with the statements run."""
    paths, cfg = gold_t
    count = 0

    @contextmanager
    def make(*statements: str) -> Iterator[duckdb.DuckDBPyConnection]:
        nonlocal count
        count += 1
        copy = tmp_path / f"copy{count}.duckdb"
        shutil.copyfile(paths.analytic_db, copy)
        writer = db.connect(copy, settings=cfg)
        try:
            for sql in statements:
                writer.execute(sql)
            writer.execute("CHECKPOINT")
        finally:
            writer.close()
        reader = db.connect(copy, read_only=True, settings=cfg)
        try:
            yield reader
        finally:
            reader.close()

    return make


def _run(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    horizon: Period | None = DEFAULT,
    filters: dict[str, list[str]] | None = None,
) -> BacktestDetail:
    result = run_backtest(con, catalog, horizon, filters or {}, salt="test")
    assert result.detail is not None, result.message
    return result.detail


def _figures(d: BacktestDetail) -> tuple[object, ...]:
    """Everything a detail reports as plain values (its LMDI arrays are not comparable with ==)."""
    return (d.base, d.training, d.season_matched, d.revenue, d.profit, d.levers, d.elasticity,
            d.groups, d.segments, d.seed)  # fmt: skip


def _term(o: OutcomeRow, term: str) -> float:
    return next((t.value for t in o.terms if t.id == term), 0.0)


def _closes(o: OutcomeRow) -> None:
    """predicted + terms = actual, to float64 rounding of the larger side."""
    scale = max(abs(o.actual), abs(o.predicted), 1.0)
    assert abs(o.residual) <= RELATIVE * scale
    assert o.error == pytest.approx(sum(t.value for t in o.terms), rel=1e-9, abs=1e-6)


# ---- no leakage --------------------------------------------------------------------------------


def test_the_horizon_does_not_reach_the_forecast_elasticity(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    before = _run(con, catalog)
    with variant(_scale(rented_days=0.4, revenue=3.0)) as other:
        after = _run(other, catalog)
    assert [e.group for e in before.elasticity] == [e.group for e in after.elasticity]
    for a, b in zip(before.elasticity, after.elasticity, strict=True):
        assert (a.estimate, a.low, a.high) == (b.estimate, b.low, b.high)
    assert [e.hindsight for e in before.elasticity] != [e.hindsight for e in after.elasticity]
    assert before.revenue.actual != pytest.approx(after.revenue.actual)
    assert before.training == after.training == Period(date(2023, 1, 1), DEFAULT.start)
    # The same holds for the fit the service uses: it sees only the months before the cut.
    one = fit_model(con, catalog, until=DEFAULT.start)
    with variant(_scale(rented_days=0.4, revenue=3.0)) as other:
        two = fit_model(other, catalog, until=DEFAULT.start)
    assert np.array_equal(one.fit.estimate, two.fit.estimate)
    assert np.array_equal(one.fit.cov, two.fit.cov)


def test_months_after_the_horizon_change_nothing(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    horizon = Period(date(2023, 4, 1), date(2023, 6, 1))
    before = _run(con, catalog, horizon)
    with variant(
        "UPDATE gold_kpi_agg SET rented_days = rented_days * 0.3, revenue = revenue * 5 "
        "WHERE period >= DATE '2023-06-01'"
    ) as other:
        after = _run(other, catalog, horizon)
    assert before.revenue == after.revenue
    assert before.profit == after.profit
    assert before.elasticity == after.elasticity
    assert before.levers == after.levers


def test_a_run_is_deterministic(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> None:
    assert _figures(_run(con, catalog)) == _figures(_run(con, catalog))


# ---- zero levers and the point delta -----------------------------------------------------------


def test_a_horizon_equal_to_its_base_replays_zero_levers_and_reproduces_it(
    gold_t: tuple[RunPaths, Settings], catalog: Catalog, variant: Variant
) -> None:
    copy_base = (
        "INSERT INTO gold_kpi_agg SELECT * REPLACE (CAST(period + INTERVAL 2 MONTH AS DATE) "
        "AS period) FROM gold_kpi_agg WHERE period >= DATE '2023-03-01' "
        "AND period < DATE '2023-05-01'"
    )
    with variant(f"DELETE FROM gold_kpi_agg WHERE {LATER}", copy_base) as other:
        d = _run(other, catalog)
    assert d.base == Period(date(2023, 3, 1), DEFAULT.start)
    assert [r.value for r in d.levers] == [pytest.approx(0.0, abs=1e-12)] * len(d.levers)
    for o in (d.revenue, d.profit):
        assert o is not None
        assert o.predicted == pytest.approx(o.base, rel=1e-12)
        assert o.actual == pytest.approx(o.base, rel=1e-12)
        assert o.error == pytest.approx(0.0, abs=1e-6)
        # The cost rule of the data moves the revenue share on 2023-05-01 while the costs stay as
        # they were, so the rates trade places (a cell whose unit cost changes sign is booked as
        # entry/exit): the components may be non-zero but they cancel.
        assert _term(o, "volume") == pytest.approx(0.0, abs=1e-6)
        assert _term(o, "price") == pytest.approx(0.0, abs=1e-6)
        assert _term(o, "cost_drift") + _term(o, "entry_exit") == pytest.approx(0.0, abs=1e-6)
        assert all(m.predicted == pytest.approx(m.actual, rel=1e-12) for m in o.months)


def test_the_forecast_is_the_base_plus_the_point_delta_of_the_replayed_levers(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    d = _run(con, catalog)
    w = whatif_def(catalog)
    fit = fit_model(con, catalog, until=DEFAULT.start)
    base, segments, _, _ = read_baseline(con, catalog, w, d.base, {}, fit.fit.groups)
    assert segments == d.segments  # no segment opens or closes: the arrays line up
    dims = catalog.profile.segment_by
    arrays = {"price": np.zeros(len(segments)), "capacity": np.zeros(len(segments))}
    for r in d.levers:
        assert r.value is not None
        by = w.levers[r.lever].by
        mask = np.array([by is None or s[dims.index(by)] == r.key for s in segments])
        arrays[r.kind][mask] = r.value
    z = np.zeros(len(segments))
    levers = Levers(arrays["price"], arrays["capacity"], z, z.copy())
    d_revenue, d_profit = point_delta(base, levers, engine_model(catalog, fit.fit))
    assert d.revenue.base == pytest.approx(float(base.revenue.sum()), rel=RELATIVE)
    assert d.revenue.predicted == pytest.approx(d.revenue.base + d_revenue, rel=1e-9)
    assert d.profit is not None and d_profit is not None
    assert d.profit.base == pytest.approx(float(history_profit(base).sum()), rel=RELATIVE)
    assert d.profit.predicted == pytest.approx(d.profit.base + d_profit, rel=1e-9)


# ---- the split of the error --------------------------------------------------------------------


def test_the_terms_add_up_to_the_error_whatever_happened(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    statements = {
        "none": [],
        "demand": [_scale(rented_days=1.2, revenue=1.2, variable_costs=1.2)],
        "price": [_scale(revenue=1.1)],
        "rates": [_scale(variable_costs=1.3, fixed_costs=1.3)],
        "capacity": [_scale(available_days=1.2)],
        "closed": [
            f"DELETE FROM gold_kpi_agg WHERE {LATER} AND class_id = 'SUV' AND branch_id = 'BR01'"
        ],
        "no_rentals": [
            f"UPDATE gold_kpi_agg SET rented_days = 0, revenue = 0 WHERE {LATER} "
            "AND class_id = 'VAN' AND branch_id = 'BR02'"
        ],
    }
    for name, sql in statements.items():
        with variant(*sql) as other:
            d = _run(other, catalog)
        _closes(d.revenue)
        assert d.profit is not None, name
        _closes(d.profit)
        for o in (d.revenue, d.profit):
            assert sum(m.actual for m in o.months) == pytest.approx(o.actual, rel=RELATIVE)
            assert sum(m.predicted for m in o.months) == pytest.approx(o.predicted, rel=RELATIVE)


def test_a_planted_demand_change_lands_in_volume(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    plain = _run(con, catalog)
    with variant(_scale(rented_days=1.2, revenue=1.2, variable_costs=1.2)) as other:
        moved = _run(other, catalog)
    planted = 0.2 * plain.revenue.actual
    for o, o0 in ((moved.revenue, plain.revenue), (moved.profit, plain.profit)):
        assert o is not None and o0 is not None
        gain = _term(o, "volume") - _term(o0, "volume")
        assert gain > 0
        assert abs(_term(o, "price") - _term(o0, "price")) < 0.05 * gain
    assert _term(moved.revenue, "volume") - _term(plain.revenue, "volume") == pytest.approx(
        planted, rel=0.05
    )


def test_a_planted_rate_change_lands_in_cost_drift(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    plain = _run(con, catalog)
    assert plain.profit is not None
    with variant(_scale(fixed_costs=1.3)) as other:
        fixed = _run(other, catalog)
    with variant(_scale(variable_costs=1.3)) as other:
        variable = _run(other, catalog)
    for moved in (fixed, variable):
        assert moved.profit is not None
        assert moved.revenue == plain.revenue  # costs do not touch the revenue split
        shift = moved.profit.error - plain.profit.error
        assert shift < 0
        drift = _term(moved.profit, "cost_drift") - _term(plain.profit, "cost_drift")
        assert drift / shift > 0.9
        for t in ("volume", "price"):
            assert abs(_term(moved.profit, t) - _term(plain.profit, t)) < 0.1 * abs(shift)
    # fixed costs of the horizon grew by 30 %: the shift is that amount, to the cent
    assert fixed.profit is not None
    horizon_fixed = con.execute(
        f"SELECT sum(fixed_costs) FROM gold_kpi_agg WHERE {LATER}"
    ).fetchone()
    assert horizon_fixed is not None
    assert fixed.profit.error - plain.profit.error == pytest.approx(
        -0.3 * float(horizon_fixed[0]), rel=1e-6
    )


def test_a_planted_price_change_the_forecast_replays_leaves_the_demand_gap_alone(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    """Prices are replayed, so a 10 % rise that sells as many days as before is not a surprise
    of the price; it shows as lever 0.1 and the error is the elasticity miss (price component)."""
    plain = _run(con, catalog)
    with variant(_scale(revenue=1.1)) as other:
        moved = _run(other, catalog)
    assert all(
        m.value is not None and p.value is not None and m.value > p.value
        for m, p in zip(moved.levers, plain.levers, strict=True)
        if m.kind == "price"
    )
    assert moved.revenue.actual == pytest.approx(1.1 * plain.revenue.actual, rel=1e-6)  # cents
    assert abs(_term(moved.revenue, "price")) > abs(_term(plain.revenue, "price"))


# ---- levers ------------------------------------------------------------------------------------


def test_levers_are_one_per_key_in_the_order_of_the_profile(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    d = _run(con, catalog)
    w = whatif_def(catalog)
    price_id = next(i for i, lv in w.levers.items() if lv.kind == "price")
    cap_id = next(i for i, lv in w.levers.items() if lv.kind == "capacity")
    classes = sorted({s[0] for s in d.segments})
    branches = sorted({s[1] for s in d.segments})
    assert [(r.lever, r.key) for r in d.levers] == [
        *((price_id, k) for k in classes),
        *((cap_id, k) for k in branches),
    ]
    for r in d.levers:
        lv = w.levers[r.lever]
        assert r.kind == lv.kind and r.label == lv.label
        assert r.outside_slider == (r.value is not None and not lv.min <= r.value <= lv.max)
        assert (r.extrapolated is None) == (r.kind == "capacity")


def test_a_lever_out_of_the_slider_is_flagged_and_not_clipped(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    with variant(_scale(available_days=2.0)) as other:
        d = _run(other, catalog)
    w = whatif_def(catalog)
    capacity = [r for r in d.levers if r.kind == "capacity"]
    assert capacity
    cap_max = max(lv.max for lv in w.levers.values() if lv.kind == "capacity")
    assert all(r.value is not None and r.value > cap_max and r.outside_slider for r in capacity)


def test_a_key_without_cells_to_measure_stays_at_zero_and_is_reported(
    catalog: Catalog, variant: Variant
) -> None:
    """A class with no rentals in the horizon has no price change to replay."""
    with variant(
        f"UPDATE gold_kpi_agg SET rented_days = 0, revenue = 0 WHERE {LATER} AND class_id = 'VAN'"
    ) as other:
        result = run_backtest(other, catalog, DEFAULT, {})
    assert result.detail is not None
    van = next(r for r in result.detail.levers if r.key == "VAN")
    assert van.value is None and van.extrapolated is False
    assert "levers_not_replayed" in {n.code for n in result.notices}
    _closes(result.detail.revenue)


# ---- segments that open and close --------------------------------------------------------------


def test_a_segment_that_closed_leaves_an_entry_exit_term(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    plain = _run(con, catalog)
    with variant(
        f"DELETE FROM gold_kpi_agg WHERE {LATER} AND class_id = 'SUV' AND branch_id = 'BR01'"
    ) as other:
        d = _run(other, catalog)
    assert d.segments == plain.segments  # the segment is still in the base
    assert d.revenue.actual < plain.revenue.actual
    assert d.revenue.predicted == pytest.approx(plain.revenue.predicted, rel=0.05)
    _closes(d.revenue)
    assert d.profit is not None
    _closes(d.profit)
    assert "entry_exit" in [t.id for t in d.revenue.terms]
    assert _term(d.revenue, "entry_exit") < 0


def test_a_segment_that_opened_is_forecast_at_zero(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, variant: Variant
) -> None:
    plain = _run(con, catalog)
    base_months = "period >= DATE '2023-03-01' AND period < DATE '2023-05-01'"
    with variant(
        f"DELETE FROM gold_kpi_agg WHERE {base_months} AND class_id = 'SUV' AND branch_id = 'BR01'"
    ) as other:
        d = _run(other, catalog)
    assert d.segments == plain.segments  # present in the horizon, so in the union
    assert d.revenue.base < plain.revenue.base
    assert d.revenue.predicted < plain.revenue.predicted
    assert d.revenue.actual == pytest.approx(plain.revenue.actual, rel=RELATIVE)
    _closes(d.revenue)
    assert d.profit is not None
    _closes(d.profit)
    assert _term(d.revenue, "entry_exit") > 0


# ---- filters -----------------------------------------------------------------------------------


def test_filters_narrow_the_replay_but_not_the_model(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    plain = _run(con, catalog)
    one = _run(con, catalog, filters={"class": ["SUV"]})
    assert [e.group for e in one.elasticity] == ["SUV"]
    assert one.elasticity[0] == next(e for e in plain.elasticity if e.group == "SUV")
    assert [g.group for g in one.groups] == ["SUV"]
    assert {s[0] for s in one.segments} == {"SUV"}
    assert 0 < one.revenue.actual < plain.revenue.actual
    _closes(one.revenue)
    both = _run(con, catalog, filters={"class": ["SUV", "VAN"], "branch": ["BR01"]})
    assert [e.group for e in both.elasticity] == ["SUV", "VAN"]
    assert {s[1] for s in both.segments} == {"BR01"}


@pytest.mark.parametrize(
    "filters",
    [{"class": ["NOPE"]}, {"nothing": ["x"]}, {"class": []}],
)
def test_a_bad_filter_or_an_empty_selection_is_a_request_error(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, filters: dict[str, list[str]]
) -> None:
    with pytest.raises(RequestError):
        run_backtest(con, catalog, DEFAULT, filters)


# ---- horizons ----------------------------------------------------------------------------------


def _months_table(n: int) -> duckdb.DuckDBPyConnection:
    """A database that has only the months of the monthly table, as far as the horizon cares."""
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE gold_kpi_agg (period DATE)")
    for i in range(n):
        con.execute("INSERT INTO gold_kpi_agg VALUES (?)", [add_months(date(2021, 1, 1), i)])
    return con


@pytest.mark.parametrize(
    ("months", "length"), [(36, 12), (24, 8), (12, 4), (6, 2), (4, 1), (13, 4), (40, 12)]
)
def test_the_default_horizon_is_the_last_third_of_the_months_up_to_twelve(
    catalog: Catalog, months: int, length: int
) -> None:
    con = _months_table(months)
    first, end = date(2021, 1, 1), add_months(date(2021, 1, 1), months)
    assert resolve_horizon(con, catalog, None) == Period(add_months(end, -length), end)
    assert first < add_months(end, -length)


def test_three_months_have_no_default_horizon_and_say_so(catalog: Catalog) -> None:
    con = _months_table(3)
    assert resolve_horizon(con, catalog, None) is None
    result = run_backtest(con, catalog, None, {})
    assert result.status == "insufficient_history" and result.detail is None
    assert result.horizon is None
    assert result.message == "Fewer than 4 complete months of data."
    assert result.notices == ()


def test_the_default_horizon_of_the_tier_t_data_matches_its_rule(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    assert resolve_horizon(con, catalog, None) == DEFAULT
    d = _run(con, catalog, resolve_horizon(con, catalog, None))
    assert d.base == Period(date(2023, 3, 1), DEFAULT.start)
    assert d.season_matched is False
    assert d.training == Period(date(2023, 1, 1), DEFAULT.start)
    assert [m.month for m in d.revenue.months] == [date(2023, 5, 1), date(2023, 6, 1)]
    assert [m.base_month for m in d.revenue.months] == [date(2023, 3, 1), date(2023, 4, 1)]


def test_a_horizon_outside_the_data_is_a_request_error(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    for horizon in (
        Period(date(2023, 5, 1), date(2023, 8, 1)),
        Period(date(2022, 11, 1), date(2023, 2, 1)),
    ):
        with pytest.raises(RequestError):
            resolve_horizon(con, catalog, horizon)
        with pytest.raises(RequestError):
            run_backtest(con, catalog, horizon, {})


def test_too_little_training_is_insufficient_history(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    result = run_backtest(con, catalog, Period(date(2023, 3, 1), date(2023, 5, 1)), {})
    assert result.status == "insufficient_history" and result.detail is None
    assert result.message == "Fewer than 3 months before the horizon."
    assert result.horizon == Period(date(2023, 3, 1), date(2023, 5, 1))


def test_unidentified_elasticities_are_insufficient_history(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> object:
        raise EngineError("not identified")

    monkeypatch.setattr(service, "fit_model", fail)
    result = run_backtest(con, catalog, DEFAULT, {})
    assert result.status == "insufficient_history" and result.detail is None
    assert result.message == "The elasticities are not identified on these months."


def test_a_year_earlier_is_the_base_when_the_data_reach_back(
    gold_t: tuple[RunPaths, Settings], catalog: Catalog, variant: Variant
) -> None:
    """Eighteen months made of the six repeated: the last six are predicted from the first six."""
    again = (
        "INSERT INTO gold_kpi_agg SELECT * REPLACE (CAST(period + INTERVAL {m} MONTH AS DATE) "
        "AS period, rented_days * {k} AS rented_days, revenue * {k} AS revenue, "
        "available_days * {k} AS available_days, variable_costs * {k} AS variable_costs, "
        "fixed_costs * {k} AS fixed_costs) FROM gold_kpi_agg WHERE period < DATE '2023-07-01'"
    )
    with variant(again.format(m=6, k=1.03), again.format(m=12, k=1.07)) as other:
        horizon = resolve_horizon(other, catalog, None)
        assert horizon == Period(date(2024, 1, 1), date(2024, 7, 1))
        result = run_backtest(other, catalog, horizon, {})
    assert result.detail is not None, result.message
    d = result.detail
    assert d.season_matched is True
    assert d.base == Period(date(2023, 1, 1), date(2023, 7, 1))
    assert d.training == Period(date(2023, 1, 1), date(2024, 1, 1))
    assert [m.base_month for m in d.revenue.months] == [
        add_months(m.month, -12) for m in d.revenue.months
    ]
    assert "season_not_matched" not in {n.code for n in result.notices}
    _closes(d.revenue)
    assert d.profit is not None
    _closes(d.profit)


def test_the_months_right_before_are_the_base_otherwise_and_the_notice_says_so(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    result = run_backtest(con, catalog, DEFAULT, {})
    assert result.detail is not None and result.detail.season_matched is False
    codes = [n.code for n in result.notices]
    assert "season_not_matched" in codes
    assert codes[:4] == ["known_decisions", "no_trend", "hindsight_estimate", "interval_scope"]


def test_the_interval_is_ordered_and_depends_on_the_data_version_only(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    a = run_backtest(con, catalog, DEFAULT, {}, salt="v1")
    b = run_backtest(con, catalog, DEFAULT, {}, salt="v1")
    c = run_backtest(con, catalog, DEFAULT, {}, salt="v2")
    assert a.detail is not None and b.detail is not None and c.detail is not None
    assert _figures(a.detail) == _figures(b.detail)
    assert a.detail.seed != c.detail.seed
    for o in (a.detail.revenue, a.detail.profit):
        assert o is not None
        assert all(m.low <= m.high for m in o.months)
        assert o.months_inside == sum(m.low <= m.actual <= m.high for m in o.months)


# ---- a profile with revenue only ---------------------------------------------------------------


def _year_of_bookings(path: Path) -> None:
    """Two hotels and two room types, twelve consecutive months; a dearer month sells fewer."""
    names = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]  # fmt: skip
    rows = []
    for i, month in enumerate(names):
        for j, hotel in enumerate(("City Hotel", "Resort Hotel")):
            for k, room in enumerate(("A", "D")):
                step = (i * 3 + j * 5 + k * 7) % 4
                price = 80 + 10 * step
                for n in range(8 - step):
                    day = 2 + n * 3
                    rows.append(f"{hotel},0,2016,{month},{day},0,2,2,0,0,{room},{price}.00,7")
    rows.append("City Hotel,0,2016,December,31,0,1,2,0,0,A,90.00,7")  # completes the last month
    path.write_text("\n".join([HEADER + ",lead_time", *rows]) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def revenue_only(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[duckdb.DuckDBPyConnection, Catalog]]:
    root = tmp_path_factory.mktemp("revenue_only")
    source = root / "bookings.csv"
    _year_of_bookings(source)
    settings = make_settings(root).model_copy(update={"profiles_dir": PROFILES})
    result = run_flat(FLAT_PROFILE, source, settings=settings)
    assert result.rows_quarantined == 0
    profile = root / "variant.yaml"
    profile.write_text(yaml.safe_dump(_revenue_only_whatif()), encoding="utf-8")
    catalog = Catalog(load_registry(REGISTRY), load_profile(profile))
    con = db.connect(result.database, read_only=True, settings=settings)
    try:
        yield con, catalog
    finally:
        con.close()


def test_a_revenue_only_profile_has_a_revenue_split_and_no_profit(
    revenue_only: tuple[duckdb.DuckDBPyConnection, Catalog],
) -> None:
    con, catalog = revenue_only
    horizon = resolve_horizon(con, catalog, None)
    assert horizon == Period(date(2016, 10, 1), date(2017, 1, 1))
    result = run_backtest(con, catalog, horizon, {})
    assert result.detail is not None, result.message
    d = result.detail
    assert d.profit is None and d.profit_fit is None
    assert [t.id for t in d.revenue.terms][:2] == ["volume", "price"]
    assert "cost_drift" not in [t.id for t in d.revenue.terms]
    assert d.base == Period(date(2016, 7, 1), horizon.start)  # the data do not reach a year back
    _closes(d.revenue)
    assert [r.kind for r in d.levers] == ["price"] * len(d.levers)
    assert {r.key for r in d.levers} == {"A", "D"}


def test_without_a_base_period_the_replay_says_so(
    revenue_only: tuple[duckdb.DuckDBPyConnection, Catalog],
) -> None:
    con, catalog = revenue_only
    horizon = Period(date(2016, 5, 1), date(2016, 10, 1))  # five months after three of training
    result = run_backtest(con, catalog, horizon, {})
    assert result.status == "insufficient_history" and result.detail is None
    assert result.message == "No base period: the data do not reach back far enough."
    assert result.horizon == horizon


def test_the_elasticity_model_of_a_request_reaches_both_fits(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E4 compares two models; the application never asks for the second one (A-025)."""
    seen: list[str] = []

    def spy(c: duckdb.DuckDBPyConnection, k: Catalog, effects: str, **kw: date) -> object:
        seen.append(effects)
        return fit_model(c, k, **kw)

    monkeypatch.setattr(service, "fit_model", spy)
    default = _run(con, catalog)
    run_backtest(con, catalog, DEFAULT, {}, salt="test", time_effects="group_period")
    assert seen == ["period", "period", "group_period", "group_period"]
    monkeypatch.undo()
    assert _figures(_run(con, catalog)) == _figures(default)
