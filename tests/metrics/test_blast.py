"""Blast radius of the error rules on a hand-made quarantine (ADR-0022 F1)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal

import duckdb
import pytest

from kpitree.metrics.blast import (
    Impact,
    MetricEffect,
    classify_graph,
    combine,
    health,
    metric_bases,
    metric_effects,
    read_rules,
)
from kpitree.metrics.lineage import GATE, build_graph
from kpitree.metrics.models import Catalog
from kpitree.metrics.quality import quarantine_value


def _payload(status: object = "completed", price: object = 100, currency: object = "UAH") -> str:
    row = {"status": status, "price_total": price, "currency": currency}
    return json.dumps({k: v for k, v in row.items() if v != "<missing>"})


@pytest.fixture
def con() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE quarantine_records (rule_code VARCHAR, batch_id VARCHAR, raw_payload VARCHAR)"
    )
    c.execute(
        "CREATE TABLE dq_batch_summary (batch_id VARCHAR, rows_in BIGINT, rows_ok BIGINT, "
        "rows_warned BIGINT, rows_quarantined BIGINT, health_score DOUBLE)"
    )
    c.execute("CREATE TABLE dq_warnings (rule_code VARCHAR, batch_id VARCHAR)")
    c.execute("CREATE TABLE dq_alerts (x INTEGER)")
    c.execute("CREATE TABLE gold_kpi_agg (x INTEGER)")
    yield c
    c.close()


def _add(con: duckdb.DuckDBPyConnection, rule: str, payload: str, batch: str = "B1") -> None:
    con.execute("INSERT INTO quarantine_records VALUES (?, ?, ?)", [rule, batch, payload])


def _summary(con: duckdb.DuckDBPyConnection, rows_in: int, quarantined: int) -> None:
    con.execute(
        "INSERT INTO dq_batch_summary VALUES ('B1', ?, ?, 0, ?, ?)",
        [rows_in, rows_in - quarantined, quarantined, 1 - quarantined / rows_in],
    )


def _fill(con: duckdb.DuckDBPyConnection) -> None:
    """R01: counted with spaces around the flag, counted by number, not counted, foreign,
    no amount, malformed. R03: one counted row. R07 holds nothing countable."""
    _add(con, "R01", _payload(" completed ", "100.50"))
    _add(con, "R01", _payload("completed", 20))
    _add(con, "R01", _payload("cancelled", 1000))
    _add(con, "R01", _payload("completed", 40, "USD"))
    _add(con, "R01", _payload("completed", "<missing>"))
    _add(con, "R01", _payload(None, 5))
    _add(con, "R01", "not json at all")
    _add(con, "R03", _payload("completed", 0.25))
    _add(con, "R07", _payload("cancelled", 70))
    _summary(con, 100, 9)


def test_counts_against_a_hand_made_quarantine(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _fill(con)
    read = read_rules(con, catalog)
    by_code = {r.code: i for r, i in read.rules}
    assert by_code["R01"] == Impact(7, 4, 2, Decimal("1125.50"), Decimal("120.50"))
    assert by_code["R01"].rows_unvalued == 2
    assert by_code["R03"] == Impact(1, 1, 1, Decimal("0.25"), Decimal("0.25"))
    assert by_code["R07"] == Impact(1, 0, 0, Decimal("70.00"), Decimal(0))
    assert by_code["R10"] == Impact(0, 0, 0, None, Decimal(0))


def test_rules_come_in_the_order_the_gate_applies_them(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    read = read_rules(con, catalog)
    assert tuple(r.code for r, _ in read.rules) == catalog.error_rule_order
    assert {r.severity for r, _ in read.rules} == {"error"}


def test_carried_is_the_materiality_of_data_quality(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _fill(con)
    quality = catalog.profile.quality
    assert quality is not None
    material = dict(quarantine_value(con, None, quality, "UAH", catalog.dq_rules).rules)
    for rule, impact in read_rules(con, catalog).rules:
        expected = material[rule.code].value if rule.code in material else None
        assert impact.carried == expected


def test_phantom_is_zero_without_counted_rows_and_unknown_without_a_valued_one(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _add(con, "R01", _payload("completed", "<missing>"))
    _add(con, "R03", _payload("completed", 5, "USD"))
    _add(con, "R07", _payload("cancelled", 5))
    _summary(con, 10, 3)
    read = read_rules(con, catalog)
    by_code = {r.code: i for r, i in read.rules}
    assert by_code["R01"].phantom is None and by_code["R01"].rows_unvalued == 1
    assert by_code["R03"].phantom is None and by_code["R03"].carried is None
    assert by_code["R07"].phantom == 0 and by_code["R07"].carried == Decimal("5.00")
    assert read.of(["R01", "R07"]).phantom is None
    assert read.of(["R07"]).phantom == 0
    assert read.of(["R01", "R03"]).phantom is None


def test_selected_rules_add_up(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> None:
    _fill(con)
    read = read_rules(con, catalog)
    total = read.of(["R03", "R01", "R03"])
    assert total == Impact(8, 5, 3, Decimal("1125.75"), Decimal("120.75"))
    assert combine([i for _, i in read.rules]).rows == 9


def test_a_profile_without_an_impact_block_only_counts_rows(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _fill(con)
    quality = catalog.profile.quality
    assert quality is not None
    bare = Catalog(
        catalog.registry,
        catalog.profile.model_copy(update={"quality": quality.model_copy(update={"impact": None})}),
    )
    read = read_rules(con, bare)
    assert read.impact is None
    by_code = {r.code: i for r, i in read.rules}
    assert by_code["R01"] == Impact(7, None, None, Decimal("1125.50"), None)
    total = read.of(["R01", "R03"])
    assert (total.rows, total.rows_counted, total.rows_unvalued, total.phantom) == (
        8,
        None,
        None,
        None,
    )
    assert total.carried == Decimal("1125.75")
    effects = metric_effects(bare, None, None)
    assert {e.effect for e in effects.values()} == {"reached"}
    graph = build_graph(bare)
    blast = classify_graph(bare, graph, 8, None, effects)
    assert {
        n.status
        for n in blast.nodes
        if n.node_id in {m.id for m in graph.nodes if m.layer == "metric"}
    } == {"reached"}


def test_a_profile_without_a_quality_block_has_rows_from_the_summary(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _fill(con)
    bare = Catalog(catalog.registry, catalog.profile.model_copy(update={"quality": None}))
    read = read_rules(con, bare)
    by_code = {r.code: i for r, i in read.rules}
    assert by_code["R01"] == Impact(7, None, None, None, None)
    assert by_code["R10"] == Impact(0, None, None, None, None)
    assert [name for name, _ in read.queries].count("blast_by_rule") == 0
    assert read.of(["R01", "R03"]) == Impact(8, None, None, None, None)


def test_health_opens_by_the_selected_rows(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    _fill(con)
    read = read_rules(con, catalog)
    h = health(read.summary, 8)
    assert h.now == pytest.approx(0.91)
    assert h.open == pytest.approx(0.99)
    assert h.change == pytest.approx(0.08)
    assert health(read.summary, 0).change == pytest.approx(0.0)


def test_health_of_no_rows_is_undefined(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> None:
    h = health(read_rules(con, catalog).summary, 0)
    assert (h.now, h.open, h.change) == (None, None, None)


def test_the_query_text_does_not_depend_on_the_request(
    con: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    first = dict(read_rules(con, catalog).queries)["blast_by_rule"]
    _fill(con)
    second = dict(read_rules(con, catalog).queries)["blast_by_rule"]
    assert first.sql == second.sql and first.params == second.params
    assert "completed" not in first.sql and "price_total" not in first.sql
    assert first.params["counted_values"] == ["completed"]


def test_fixed_costs_are_unaffected_and_profit_is_partial_with_sign_plus(
    catalog: Catalog,
) -> None:
    impact = catalog.profile.quality.impact if catalog.profile.quality else None
    assert impact is not None
    effects = metric_effects(catalog, impact, Decimal(10))
    assert effects["revenue"] == MetricEffect("direct", 1)
    assert effects["variable_costs"].effect == "reached"
    assert effects["fixed_costs"].effect == "unaffected"
    assert effects["profit"] == MetricEffect("partial", 1)
    assert effects["profit"].value(Decimal(10)) == 10
    assert effects["variable_costs"].value(Decimal(10)) is None
    assert list(effects) == list(catalog.profile.metrics)


def test_an_unknown_amount_makes_direct_and_partial_metrics_reached(catalog: Catalog) -> None:
    impact = catalog.profile.quality.impact if catalog.profile.quality else None
    effects = metric_effects(catalog, impact, None)
    assert {m: e.effect for m, e in effects.items()} == {
        "revenue": "reached",
        "variable_costs": "reached",
        "fixed_costs": "unaffected",
        "profit": "reached",
    }


def test_a_cost_measure_enters_profit_with_a_minus_sign(catalog: Catalog) -> None:
    quality = catalog.profile.quality
    assert quality is not None and quality.impact is not None
    moved = quality.impact.model_copy(
        update={"measure": "variable_costs", "moves": ["rented_days"]}
    )
    other = Catalog(
        catalog.registry,
        catalog.profile.model_copy(
            update={"quality": quality.model_copy(update={"impact": moved})}
        ),
    )
    effects = metric_effects(other, moved, Decimal(4))
    assert effects["variable_costs"] == MetricEffect("direct", 1)
    assert effects["revenue"].effect == "reached"
    assert effects["fixed_costs"].effect == "unaffected"
    assert effects["profit"] == MetricEffect("partial", -1)
    assert effects["profit"].value(Decimal(4)) == -4


def test_statuses_of_the_graph(catalog: Catalog) -> None:
    impact = catalog.profile.quality.impact if catalog.profile.quality else None
    graph = build_graph(catalog)
    phantom = Decimal("12.5")
    effects = metric_effects(catalog, impact, phantom)
    blast = classify_graph(catalog, graph, 7, phantom, effects)
    assert [n.node_id for n in blast.nodes] == [n.id for n in graph.nodes]
    assert [(e.source, e.target) for e in blast.edges] == [
        (e.source, e.target) for e in graph.edges
    ]
    status = {n.node_id: n for n in blast.nodes}
    assert [n for n, s in status.items() if s.status == "origin"] == [GATE]
    assert (status["silver_bookings"].status, status["silver_bookings"].rows) == ("quantified", 7)
    assert (status["quarantine_records"].status, status["quarantine_records"].rows) == (
        "quantified",
        -7,
    )
    for table in ("gold_kpi_daily", "gold_kpi_agg"):
        assert (status[table].status, status[table].value) == ("quantified", phantom)
    assert status["fact_bookings"].status == "reached"
    assert status["vehicle_days"].status == "reached"
    assert status["raw.bookings"].status == "unaffected"
    assert status["dim_tariffs"].status == "unaffected"
    assert (status["metric.revenue"].status, status["metric.revenue"].partial) == (
        "quantified",
        False,
    )
    assert (status["metric.profit"].status, status["metric.profit"].partial) == ("quantified", True)
    assert status["metric.variable_costs"].status == "reached"
    assert status["metric.fixed_costs"].status == "unaffected"
    assert all(n.reason.endswith(".") for n in blast.nodes)


def test_edges_follow_the_affected_nodes(catalog: Catalog) -> None:
    impact = catalog.profile.quality.impact if catalog.profile.quality else None
    graph = build_graph(catalog)
    phantom = Decimal(1)
    blast = classify_graph(catalog, graph, 3, phantom, metric_effects(catalog, impact, phantom))
    edge = {(e.source, e.target): e for e in blast.edges}
    assert not edge[("bronze_bookings", GATE)].affected
    assert edge[(GATE, "silver_bookings")].affected and edge[(GATE, "silver_bookings")].shows_rows
    assert edge[(GATE, "quarantine_records")].shows_rows
    assert not edge[(GATE, "dq_warnings")].shows_rows
    assert not edge[("dim_tariffs", "fact_bookings")].affected
    assert edge[("silver_bookings", "fact_bookings")].affected
    assert edge[("gold_kpi_agg", "metric.revenue")].shows_value
    assert not edge[("gold_kpi_agg", "metric.variable_costs")].shows_value
    assert not edge[("gold_kpi_agg", "metric.fixed_costs")].affected
    assert not any(e.shows_value for e in blast.edges if e.source == GATE)


def test_no_phantom_leaves_the_tables_reached_and_the_rows_known(catalog: Catalog) -> None:
    impact = catalog.profile.quality.impact if catalog.profile.quality else None
    graph = build_graph(catalog)
    blast = classify_graph(catalog, graph, 2, None, metric_effects(catalog, impact, None))
    status = {n.node_id: n for n in blast.nodes}
    assert status["gold_kpi_agg"].status == "reached" and status["gold_kpi_agg"].value is None
    assert status["silver_bookings"].rows == 2
    assert status["metric.revenue"].status == "reached"


def test_metric_bases_are_signed_sums_of_the_monthly_table(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    bases = metric_bases(gold, catalog)
    revenue, variable, fixed = (
        gold.execute(f"SELECT sum(CAST({c} AS DECIMAL(38, 2))) FROM gold_kpi_agg").fetchone()
        for c in ("revenue", "variable_costs", "fixed_costs")
    )
    assert revenue and variable and fixed
    assert list(bases.values) == list(catalog.profile.metrics)
    assert bases.values["revenue"] == pytest.approx(revenue[0], abs=Decimal("0.01"))
    assert bases.values["profit"] == pytest.approx(
        revenue[0] - variable[0] - fixed[0], abs=Decimal("0.05")
    )
