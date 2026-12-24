"""PIT audits of cost rules and of fleet attribution (A-029, ADR-0020)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import duckdb
import pytest

from kpitree.common.errors import RequestError
from kpitree.metrics import sql
from kpitree.metrics.audit import audit_timeline, pit_audit
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

CENT = Decimal("0.01")


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _all(con: duckdb.DuckDBPyConnection, table: str, column: str) -> Period:
    row = con.execute(f"SELECT min({column}), max({column}) FROM {table}").fetchone()
    assert row is not None
    return Period(row[0], date.fromordinal(row[1].toordinal() + 1))


def _rows(con: duckdb.DuckDBPyConnection, query: str) -> list[dict[str, Any]]:
    cur = con.execute(query)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def test_cost_formula_reproduces_gold_to_the_cent(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    """With the version valid on each day, the rebuilt costs are the stored ones exactly."""
    period = _all(gold, "gold_kpi_daily", "date")
    query = sql.audit_query(catalog, "costs", period, {}, at_record_date=True)
    cur = gold.execute(query.sql, dict(query.params))
    names = [d[0] for d in cur.description]
    cells = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
    assert cells
    for cell in cells:
        for side in ("variable", "fixed"):
            assert cell[f"naive_{side}"] == cell[f"pit_{side}"], cell
        assert cell["naive"] == cell["pit"]
        assert cell["unmatched_quantity"] == 0
    # The invariant is only worth something if more than one version priced the rows.
    versions = gold.execute("SELECT count(DISTINCT version) FROM dim_cost_rules").fetchone()
    assert versions is not None and versions[0] > 1


def test_cost_audit_applies_the_current_rule_to_every_day(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    period = _all(gold, "gold_kpi_daily", "date")
    result = pit_audit(gold, catalog, "costs", period)
    current = {
        (r["class_id"], r["branch_id"]): r
        for r in _rows(gold, "SELECT * FROM dim_cost_rules WHERE is_current")
    }
    pit, naive = Decimal(0), Decimal(0)
    variable, fixed = Decimal(0), Decimal(0)
    for r in _rows(gold, "SELECT * FROM gold_kpi_daily"):
        rule = current[(r["class_id"], r["branch_id"])]
        days = Decimal(str(r["available_days"])).quantize(Decimal("0.000001"), ROUND_HALF_UP)
        v = _cents(r["bookings_count"] * rule["variable_cost_per_rental"]) + _cents(
            r["revenue"] * rule["maintenance_pct"]
        )
        f = _cents(days * (rule["dpu_per_day"] + rule["fixed_daily_overhead"]))
        pit += r["profit"]
        naive += r["revenue"] - v - f
        variable += v
        fixed += f
    assert result.comparison.total_pit == pytest.approx(float(pit), abs=0.005)
    assert result.comparison.total_naive == pytest.approx(float(naive), abs=0.005)
    parts = {c.id: c for c in result.components}
    assert parts["variable"].naive == pytest.approx(float(variable), abs=0.005)
    assert parts["fixed"].naive == pytest.approx(float(fixed), abs=0.005)
    assert result.comparison.total_difference != 0


def test_cost_timeline_has_one_rate_per_term_and_prices_every_day(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    period = _all(gold, "gold_kpi_daily", "date")
    timeline = audit_timeline(gold, catalog, "costs", period)
    assert [r.id for r in timeline.versions[0].rates] == ["per_rental", "maintenance", "per_day"]
    assert [r.unit for r in timeline.versions[0].rates] == ["money", "share", "money"]
    result = pit_audit(gold, catalog, "costs", period)
    assert sum(v.quantity for v in timeline.versions) == pytest.approx(sum(result.quantity))


def test_fleet_pit_keys_are_those_on_the_rental_date(
    gold: duckdb.DuckDBPyConnection,
) -> None:
    """The fact columns the audit calls PIT agree with the fleet history at the start."""
    row = gold.execute(
        "SELECT count(*), count(*) FILTER (WHERE d.vehicle_id IS NULL "
        "OR d.class_id <> f.class_id OR d.branch_id <> f.branch_id) "
        "FROM fact_bookings f LEFT JOIN dim_fleet d ON d.vehicle_id = f.vehicle_id "
        "AND f.start_ts >= d.valid_from AND f.start_ts < d.valid_to "
        "WHERE f.status = 'completed'"
    ).fetchone()
    assert row is not None
    assert row[0] > 0 and row[1] == 0


def test_fleet_audit_moves_value_without_changing_the_total(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    period = _all(gold, "fact_bookings", "pickup_date")
    result = pit_audit(gold, catalog, "fleet", period)
    latest: dict[int, tuple[str, str]] = {}
    for r in _rows(gold, "SELECT * FROM dim_fleet ORDER BY vehicle_id, version"):
        latest[r["vehicle_id"]] = (r["class_id"], r["branch_id"])
    pit: dict[str, Decimal] = defaultdict(Decimal)
    naive: dict[str, Decimal] = defaultdict(Decimal)
    moved = Decimal(0)
    for r in _rows(gold, "SELECT * FROM fact_bookings WHERE status = 'completed'"):
        now = latest[r["vehicle_id"]]
        pit[r["branch_id"]] += r["price_total"]
        naive[now[1]] += r["price_total"]
        if now != (r["class_id"], r["branch_id"]):
            moved += r["price_total"]
    assert result.comparison.total_difference == pytest.approx(0, abs=0.005)
    by_branch = result.by("branch")
    for branch in pit:
        assert by_branch[branch] == pytest.approx((float(pit[branch]), float(naive[branch])))
    assert moved > 0
    assert sum(m.value for m in result.moves) == moved
    assert all(m.key != m.current_key for m in result.moves)


def test_fleet_filter_applies_to_the_key_of_each_side(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    period = _all(gold, "fact_bookings", "pickup_date")
    move = pit_audit(gold, catalog, "fleet", period).moves[0]
    old = move.key[1]
    result = pit_audit(gold, catalog, "fleet", period, {"branch": [old]})
    assert {str(c[2]) for c in result.cells} == {old}
    # What the branch loses in the naive view is the difference of its own two totals.
    assert result.comparison.total_difference != 0
    assert all(old in (m.key[1], m.current_key[1]) for m in result.moves)


def test_fleet_audit_has_no_version_timeline(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    period = _all(gold, "fact_bookings", "pickup_date")
    assert audit_timeline(gold, catalog, "fleet", period).versions == ()
    with pytest.raises(RequestError):
        sql.audit_timeline_query(catalog, "fleet", period, {})
    with pytest.raises(RequestError):
        sql.audit_moves_query(catalog, "costs", period, {})


def test_a_vehicle_that_left_the_fleet_keeps_its_last_keys(catalog: Catalog) -> None:
    """No version of a removed vehicle is flagged current; its last one stands for today."""
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE dim_fleet (vehicle_id BIGINT, version INTEGER, class_id VARCHAR, "
        "branch_id VARCHAR, is_current BOOLEAN)"
    )
    con.execute(
        "INSERT INTO dim_fleet VALUES (1, 1, 'ECON', 'BR01', false), (1, 2, 'ECON', 'BR02', false)"
    )
    con.execute(
        "CREATE TABLE fact_bookings (vehicle_id BIGINT, class_id VARCHAR, branch_id VARCHAR, "
        "pickup_date DATE, status VARCHAR, price_total DECIMAL(12, 2), billing_days INTEGER)"
    )
    con.execute(
        "INSERT INTO fact_bookings VALUES (1, 'ECON', 'BR01', '2025-01-05', 'completed', 100, 2), "
        "(1, 'ECON', 'BR02', '2025-02-05', 'completed', 40, 1), "
        "(1, 'ECON', 'BR02', '2025-02-06', 'cancelled', 999, 9)"
    )
    con.execute("CREATE TABLE gold_kpi_agg (period DATE)")
    con.execute("INSERT INTO gold_kpi_agg VALUES ('2025-01-01'), ('2025-02-01')")
    period = Period(date(2025, 1, 1), date(2025, 3, 1))
    result = pit_audit(con, catalog, "fleet", period)
    assert result.by("branch") == {"BR01": (100.0, 0.0), "BR02": (40.0, 140.0)}
    assert float(sum(result.unmatched_quantity)) == 0
    [move] = result.moves
    assert (move.entity, move.key, move.current_key) == ("1", ("ECON", "BR01"), ("ECON", "BR02"))
    assert (move.records, move.quantity, move.value) == (1, 2, 100)
