"""The lineage graph matches the contracts and the profile."""

from __future__ import annotations

from kpitree.contracts import pipeline as pl
from kpitree.metrics.lineage import GATE, build_graph
from kpitree.metrics.models import Catalog


def test_every_table_is_a_node_and_every_edge_end_exists(catalog: Catalog) -> None:
    g = build_graph(catalog)
    ids = {n.id for n in g.nodes}
    assert {t.name for t in pl.PIPELINE_TABLES} <= ids and GATE in ids
    assert {"raw.bookings", "raw.dim_class"} <= ids
    assert len(ids) == len(g.nodes)
    assert all(e.source in ids and e.target in ids for e in g.edges)


def test_every_non_raw_node_has_an_input(catalog: Catalog) -> None:
    g = build_graph(catalog)
    targets = {e.target for e in g.edges}
    generated = {"dim_date", "etl_meta"}  # built from the calendar and the run, not from tables
    assert [n.id for n in g.nodes if n.layer != "raw" and n.id not in targets] == sorted(generated)


def test_upstream_of_revenue_reaches_raw_bookings(catalog: Catalog) -> None:
    g = build_graph(catalog)
    up = [n.id for n in g.upstream("metric.revenue")]
    assert up[0].startswith("raw.")
    assert {
        "raw.bookings",
        "bronze_bookings",
        GATE,
        "silver_bookings",
        "vehicle_days",
        "gold_kpi_agg",
    } <= set(up)


def test_downstream_of_quarantine_is_the_batch_summary(catalog: Catalog) -> None:
    g = build_graph(catalog)
    assert [n.id for n in g.downstream("quarantine_records")] == ["dq_batch_summary"]
    assert "dq_batch_summary" in [n.id for n in g.downstream("dq_warnings")]
