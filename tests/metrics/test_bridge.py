"""Factor bridge: the same decomposition for every month of a range (roadmap, F3)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import duckdb
import numpy as np
import pytest

from kpitree.common import db
from kpitree.common.errors import ConfigError, RequestError
from kpitree.metrics.bridge import BridgeRequest, BridgeResult, bridge, shift_month
from kpitree.metrics.decomposition import DecompositionRequest, decompose
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period


def _span(gold: duckdb.DuckDBPyConnection) -> Period:
    first, last = gold.execute("SELECT min(period), max(period) FROM gold_kpi_agg").fetchall()[0]
    return Period(first, Period.month(last).end)


@pytest.fixture
def two_years(gold: duckdb.DuckDBPyConnection) -> Iterator[duckdb.DuckDBPyConnection]:
    """The six months of tier T and the same rows 13 months later, with a gap in between."""
    con = db.connect()
    rows = gold.sql("SELECT * FROM gold_kpi_agg").to_arrow_table()
    con.register("source_rows", rows)
    con.execute("CREATE TABLE gold_kpi_agg AS SELECT * FROM source_rows")
    con.execute(
        "INSERT INTO gold_kpi_agg SELECT * REPLACE "
        "((period + INTERVAL 13 MONTH)::DATE AS period) FROM source_rows"
    )
    try:
        yield con
    finally:
        con.close()


def _same_as_pairs(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, req: BridgeRequest, res: BridgeResult
) -> None:
    for s in res.steps:
        pair = decompose(
            gold,
            catalog,
            DecompositionRequest(req.metric, s.base, s.comparison, req.filters, req.zero_mode),
        ).result
        assert s.result.factors == pair.factors
        np.testing.assert_array_equal(s.result.effects, pair.effects)
        np.testing.assert_array_equal(s.result.entry_exit, pair.entry_exit)
        assert (s.result.total_change, s.result.residual) == (pair.total_change, pair.residual)


@pytest.mark.parametrize("metric", ["revenue", "profit", "fixed_costs"])
@pytest.mark.parametrize("zero_mode", ["entry_exit", "delta"])
@pytest.mark.parametrize("filters", [{}, {"class": ["SUV"]}])
def test_every_step_is_the_decomposition_of_its_two_months(
    gold: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    metric: str,
    zero_mode: str,
    filters: dict[str, list[str]],
) -> None:
    req = BridgeRequest(metric, _span(gold), "mom", filters, zero_mode)  # type: ignore[arg-type]
    res = bridge(gold, catalog, req)
    assert res.steps
    _same_as_pairs(gold, catalog, req, res)


def test_a_chain_adds_up_from_the_first_to_the_last_month(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    span = _span(gold)
    res = bridge(gold, catalog, BridgeRequest("profit", span, "mom"))
    assert res.omitted == (span.start,)  # the first month has nothing before it
    assert res.steps[0].base.start == span.start and res.steps[-1].comparison.end == span.end
    for a, b in zip(res.steps, res.steps[1:], strict=False):
        assert a.comparison == b.base
    t = res.totals
    assert t is not None
    first, last = res.steps[0].result, res.steps[-1].result
    assert t.base == first.v0.sum() and t.comparison == last.v1.sum()
    parts = sum(t.effects.values()) + t.entry_exit
    scale = sum(s.result.scale for s in res.steps)
    assert parts == pytest.approx(t.comparison - t.base, abs=1e-9 * scale)
    assert abs(t.residual) <= 1e-9 * scale


def test_a_year_over_year_bridge_has_no_total_and_leaves_out_months_without_a_year_before(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    span = _span(gold)
    req = BridgeRequest("revenue", span, "yoy")
    res = bridge(gold, catalog, req)
    assert res.totals is None
    n = (span.end.year - span.start.year) * 12 + span.end.month - span.start.month
    assert len(res.omitted) == min(12, n) and len(res.steps) == max(0, n - 12)
    if res.omitted:
        assert "months_omitted" in [x.code for x in res.notices]
    for s in res.steps:
        assert s.base.start == s.comparison.start.replace(year=s.comparison.start.year - 1)
    _same_as_pairs(gold, catalog, req, res)


def test_year_over_year_steps_and_a_gap_in_the_data(
    two_years: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    span = _span(two_years)
    req = BridgeRequest("profit", Period(shift_month(span.start, 12), span.end), "yoy")
    res = bridge(two_years, catalog, req)
    assert len(res.steps) == 7 and res.omitted == () and res.totals is None
    # The first comparison month and the last base month have no rows at all.
    assert "months_without_rows" in [n.code for n in res.notices]
    entered, left = res.steps[-1].result, res.steps[0].result
    assert left.entry_exit.sum() == left.total_change != 0
    assert entered.entry_exit.sum() == entered.total_change != 0
    _same_as_pairs(two_years, catalog, req, res)


def test_a_chain_over_a_gap_still_adds_up(
    two_years: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    res = bridge(two_years, catalog, BridgeRequest("revenue", _span(two_years), "mom"))
    t = res.totals
    assert t is not None and len(res.steps) == 18
    scale = sum(s.result.scale for s in res.steps)
    assert abs(t.residual) <= 1e-9 * scale
    assert sum(t.effects.values()) + t.entry_exit == pytest.approx(t.change, abs=1e-9 * scale)


def test_bad_ranges(gold: duckdb.DuckDBPyConnection, catalog: Catalog) -> None:
    span = _span(gold)
    with pytest.raises(RequestError, match="whole months"):
        inside = Period(span.start.replace(day=2), span.end)
        bridge(gold, catalog, BridgeRequest("profit", inside, "mom"))
    with pytest.raises(RequestError, match="outside"):
        early = Period(shift_month(span.start, -1), span.end)
        bridge(gold, catalog, BridgeRequest("profit", early, "mom"))
    with pytest.raises(RequestError, match="too many"):
        long = Period(date(2001, 1, 1), span.end)
        bridge(gold, catalog, BridgeRequest("profit", long, "mom"))
    with pytest.raises(ConfigError):
        bridge(gold, catalog, BridgeRequest("nope", span, "mom"))


@pytest.mark.parametrize("step", ["mom", "yoy"])
def test_steps_leave_out_segments_without_rows_in_either_month(
    two_years: duckdb.DuckDBPyConnection, catalog: Catalog, step: str
) -> None:
    """Segments that come and go: each step has exactly the segments of its own two months."""
    two_years.execute("DELETE FROM gold_kpi_agg WHERE class_id = 'SUV' AND month(period) % 3 = 0")
    two_years.execute("DELETE FROM gold_kpi_agg WHERE class_id = 'VAN' AND year(period) = 2023")
    span = _span(two_years)
    req = BridgeRequest("profit", span, step)  # type: ignore[arg-type]
    res = bridge(two_years, catalog, req)
    assert len({s.result.v0.size for s in res.steps}) > 1
    _same_as_pairs(two_years, catalog, req, res)
