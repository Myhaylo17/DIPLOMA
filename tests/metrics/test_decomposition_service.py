"""Decomposition and PIT audit on a published tier-T gold database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import duckdb
import numpy as np
import pytest

from kpitree.common.errors import RequestError
from kpitree.engine.lmdi import RESIDUAL_RTOL, ZERO_MODES
from kpitree.metrics import sql
from kpitree.metrics.audit import pit_audit
from kpitree.metrics.decomposition import DecompositionRequest, decompose
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period


def months(gold: duckdb.DuckDBPyConnection) -> list[date]:
    return [
        r[0] for r in gold.execute("SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1").fetchall()
    ]


def total(gold: duckdb.DuckDBPyConnection, column: str, period: date) -> Decimal:
    # column comes from this test's literal list, never from input
    value: Decimal = gold.execute(
        f"SELECT sum({column}) FROM gold_kpi_agg WHERE period = $p", {"p": period}
    ).fetchall()[0][0]
    return value


@pytest.mark.parametrize("mode", ZERO_MODES)
@pytest.mark.parametrize("metric", ["revenue", "variable_costs", "fixed_costs", "profit"])
def test_effects_add_up_to_the_change_in_gold(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, metric: str, mode: str
) -> None:
    m = months(gold)
    base, comparison = m[0], m[-1]
    r = decompose(
        gold,
        catalog,
        DecompositionRequest(metric, Period.month(base), Period.month(comparison), zero_mode=mode),  # type: ignore[arg-type]
    )
    assert r.grain == "monthly" and r.table == "gold_kpi_agg"
    if metric == "profit":
        want = sum(
            sign * (total(gold, c, comparison) - total(gold, c, base))
            for c, sign in (("revenue", 1), ("variable_costs", -1), ("fixed_costs", -1))
        )
        assert want == total(gold, "profit", comparison) - total(gold, "profit", base)
    else:
        want = total(gold, metric, comparison) - total(gold, metric, base)
    assert r.result.total_change == pytest.approx(float(want), abs=0.005)
    assert r.result.relative_residual <= RESIDUAL_RTOL
    assert abs(r.result.residual) < 0.005  # "Residual: 0.00 UAH"
    assert len(r.segments) == len(set(r.segments)) > 1


def test_profit_keeps_demand_mix_and_fleet_mix_apart(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    r = decompose(
        gold, catalog, DecompositionRequest("profit", Period.month(m[0]), Period.month(m[1]))
    )
    assert r.result.factors == (
        "capacity",
        "utilization",
        "demand_mix",
        "price",
        "variable_rate",
        "fleet_mix",
        "overhead_rate",
    )
    assert [c.metric for c in r.result.components] == ["revenue", "variable_costs", "fixed_costs"]


def test_whole_months_give_the_same_sums_from_the_daily_table(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    periods = [Period.month(m[0]), Period(m[1], Period.month(m[2]).end)]
    measures = catalog.measures_of("profit")
    src = catalog.profile.source
    assert src.daily is not None
    monthly = gold.execute(
        *_q(sql.segment_measures_query(catalog, measures, periods, {}, src.monthly))
    ).fetchall()
    daily = gold.execute(
        *_q(sql.segment_measures_query(catalog, measures, periods, {}, src.daily))
    ).fetchall()
    assert len(monthly) == len(daily)
    for a, b in zip(monthly, daily, strict=True):
        assert a[:3] == b[:3]
        np.testing.assert_allclose([float(x) for x in a[3:]], [float(x) for x in b[3:]], rtol=1e-12)
        assert a[5:] == b[5:]  # money columns are exact decimals


def _q(query: sql.Query) -> tuple[str, dict[str, object]]:
    return query.sql, dict(query.params)


def test_ranges_inside_a_month_use_the_daily_table(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    first = months(gold)[1]
    base = Period(first, date(first.year, first.month, 15))
    comparison = Period(date(first.year, first.month, 15), date(first.year, first.month, 28))
    r = decompose(gold, catalog, DecompositionRequest("revenue", base, comparison))
    assert (r.grain, r.table) == ("daily", "gold_kpi_daily")
    assert r.result.relative_residual <= RESIDUAL_RTOL
    assert [n.code for n in r.notices] == ["period_length_mismatch"]  # 14 vs 13 days
    assert r.notices[0].context == {"base_days": 14, "comparison_days": 13}


def test_months_of_different_length_warn_instead_of_failing(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    feb = next(p for p in months(gold) if p.month == 2)
    r = decompose(
        gold,
        catalog,
        DecompositionRequest("revenue", Period.month(feb), Period.month(date(feb.year, 3, 1))),
    )
    assert [n.code for n in r.notices] == ["period_length_mismatch"]
    assert r.notices[0].context == {"base_days": 28, "comparison_days": 31}


def test_filters_and_aggregation_by_dimension(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    req = DecompositionRequest("revenue", Period.month(m[0]), Period.month(m[-1]))
    full = decompose(gold, catalog, req)
    by_class = full.by_dimension("class")
    assert sum(v["comparison"] - v["base"] for v in by_class.values()) == pytest.approx(
        full.result.total_change
    )
    one = sorted(by_class)[0]
    part = decompose(
        gold, catalog, DecompositionRequest("revenue", req.base, req.comparison, {"class": [one]})
    )
    assert {s[0] for s in part.segments} == {one}
    assert part.result.total_change == pytest.approx(
        by_class[one]["comparison"] - by_class[one]["base"]
    )
    assert part.queries[1].params["f_class"] == [one]


def test_a_hostile_filter_value_matches_nothing(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    r = decompose(
        gold,
        catalog,
        DecompositionRequest(
            "revenue", Period.month(m[0]), Period.month(m[1]), {"class": ["x') OR 1=1 --"]}
        ),
    )
    assert r.segments == () and "no_data" in [n.code for n in r.notices]
    assert r.result.total_change == 0.0


def test_a_period_outside_the_data_is_a_request_error(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    last = months(gold)[-1]
    later = Period.month(Period.month(last).end)
    with pytest.raises(RequestError, match="outside"):
        decompose(gold, catalog, DecompositionRequest("revenue", Period.month(last), later))


def test_pit_audit_values_billing_days_at_pit_and_current_tariffs(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    period = Period(m[0], Period.month(m[-1]).end)
    a = pit_audit(gold, catalog, "tariffs", period)
    pit_sql, naive_sql = gold.execute(
        """
        SELECT sum(f.billing_days * f.tariff_price_per_day), sum(f.billing_days * v.price_per_day)
        FROM fact_bookings f
        JOIN dim_tariffs v ON v.class_id = f.class_id AND v.branch_id = f.branch_id AND v.is_current
        WHERE f.status = 'completed' AND f.booking_date >= $s AND f.booking_date < $e
        """,
        {"s": period.start, "e": period.end},
    ).fetchall()[0]
    assert a.comparison.total_pit == pytest.approx(float(pit_sql), abs=0.005)
    assert a.comparison.total_naive == pytest.approx(float(naive_sql), abs=0.005)
    assert sum(a.unmatched_quantity) == 0
    assert a.comparison.total_difference != 0  # tariffs changed during the window
    by_class = a.by("class")
    assert sum(p for p, _ in by_class.values()) == pytest.approx(a.comparison.total_pit)
    assert "completed" not in a.query.sql and a.query.params["row_value"] == "completed"
