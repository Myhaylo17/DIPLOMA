"""Lineage graph Raw -> Bronze -> DQ Gate -> Silver -> Gold -> Metrics (KB §5, §6.4 page 7).

The edges are static: they describe what ``etl/sql/*.sql`` and ``quality/sql/rules.sql`` read.
Tables and columns come from the contracts, metrics from the profile, so a renamed table breaks
``tests/metrics/test_lineage.py`` instead of silently leaving the graph stale.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from kpitree.contracts import pipeline as pl
from kpitree.contracts import schemas as raw
from kpitree.metrics.models import Catalog

GATE = "dq_gate"
LAYER_ORDER = ("raw", "bronze", "dq_gate", "silver", "gold", "dq", "metric")


@dataclass(frozen=True)
class LineageNode:
    """A table, the DQ gate or a metric.

    Attributes:
        id: Table name (``raw.<name>`` for a source extract), ``dq_gate`` or ``metric.<id>``.
        label: Short name for the graph.
        layer: One of :data:`LAYER_ORDER`.
        description: What a row is (tables) or what the node does.
        columns: Column names (tables only).
    """

    id: str
    label: str
    layer: str
    description: str
    columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class LineageEdge:
    """``source`` is read to build ``target``."""

    source: str
    target: str
    note: str


@dataclass(frozen=True)
class LineageGraph:
    """Nodes and edges of the pipeline for one profile."""

    nodes: tuple[LineageNode, ...]
    edges: tuple[LineageEdge, ...]

    def node(self, node_id: str) -> LineageNode:
        """Node by id.

        Raises:
            KeyError: for an unknown id.
        """
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def has(self, node_id: str) -> bool:
        """Whether a node exists."""
        return any(n.id == node_id for n in self.nodes)

    def _walk(self, start: str, *, up: bool) -> list[str]:
        seen: dict[str, None] = {}
        queue = deque([start])
        while queue:
            current = queue.popleft()
            for e in self.edges:
                a, b = (e.target, e.source) if up else (e.source, e.target)
                if a == current and b not in seen:
                    seen[b] = None
                    queue.append(b)
        return list(seen)

    def upstream(self, node_id: str) -> list[LineageNode]:
        """Every node ``node_id`` depends on, in pipeline order (raw first)."""
        ids = set(self._walk(node_id, up=True))
        return self._ordered(ids)

    def downstream(self, node_id: str) -> list[LineageNode]:
        """Every node that depends on ``node_id`` (impact analysis), in pipeline order."""
        return self._ordered(set(self._walk(node_id, up=False)))

    def _ordered(self, ids: set[str]) -> list[LineageNode]:
        picked = [n for n in self.nodes if n.id in ids]
        return sorted(picked, key=lambda n: LAYER_ORDER.index(n.layer))


def _table_node(spec: raw.TableSpec, layer: str) -> LineageNode:
    prefix = "raw." if layer == "raw" else ""
    return LineageNode(prefix + spec.name, spec.name, layer, spec.grain, tuple(spec.schema.names))


# (source, target, note): what the target reads from the source.
_EDGES: tuple[tuple[str, str, str], ...] = (
    ("raw.bookings", "bronze_bookings", "append with lineage columns"),
    ("raw.tariff_snapshots", "bronze_tariff_snapshots", "append with lineage columns"),
    ("raw.cost_rule_snapshots", "bronze_cost_rule_snapshots", "append with lineage columns"),
    ("raw.fleet_events", "bronze_fleet_events", "append with lineage columns"),
    ("raw.maintenance", "bronze_maintenance", "append with lineage columns"),
    ("raw.dim_class", "bronze_dim_class", "append with lineage columns"),
    ("raw.dim_branch", "bronze_dim_branch", "append with lineage columns"),
    ("bronze_bookings", GATE, "rules R01-R07 applied in order; R08 flags; R09 on gold"),
    ("dim_tariffs", GATE, "R04 and R08 read the derived tariff versions"),
    ("dim_fleet", GATE, "R06 reads the derived fleet versions"),
    (GATE, "silver_bookings", "rows that pass every error rule"),
    (GATE, "quarantine_records", "first failed error rule, raw payload kept"),
    (GATE, "dq_warnings", "R08 price outside the tariff band"),
    ("bronze_bookings", "dq_batch_summary", "rows in per batch"),
    ("quarantine_records", "dq_batch_summary", "rows quarantined per batch"),
    ("bronze_tariff_snapshots", "dim_tariffs", "SCD2 from daily snapshots"),
    ("bronze_cost_rule_snapshots", "dim_cost_rules", "SCD2 from daily snapshots"),
    ("bronze_fleet_events", "dim_fleet", "SCD2 from events"),
    ("bronze_maintenance", "silver_maintenance", "cleaned maintenance windows"),
    ("dim_fleet", "vehicle_days", "fleet version per vehicle and local day"),
    ("silver_maintenance", "vehicle_days", "in-service days (A-016)"),
    ("silver_bookings", "vehicle_days", "rentals prorated by local day"),
    ("dim_date", "vehicle_days", "local day boundaries (Europe/Kyiv)"),
    ("silver_bookings", "fact_bookings", "accepted bookings"),
    (
        "dim_tariffs",
        "fact_bookings",
        "point-in-time tariff: booking_date >= valid_from AND < valid_to",
    ),
    ("vehicle_days", "gold_kpi_daily", "available days, rented days, prorated revenue"),
    ("silver_bookings", "gold_kpi_daily", "bookings count"),
    ("dim_cost_rules", "gold_kpi_daily", "point-in-time cost rules (A-001)"),
    ("gold_kpi_daily", "gold_kpi_agg", "sum over complete months"),
    ("gold_kpi_agg", "dq_alerts", "R09 negative segment-month margin"),
    ("bronze_dim_class", "dim_class", "copy"),
    ("bronze_dim_branch", "dim_branch", "copy"),
)


def build_graph(catalog: Catalog) -> LineageGraph:
    """Pipeline graph with the profile's metrics as the last layer."""
    nodes: list[LineageNode] = [_table_node(t, "raw") for t in raw.RAW_TABLES]
    nodes += [_table_node(t, "bronze") for t in pl.BRONZE_TABLES]
    nodes.append(
        LineageNode(
            GATE,
            "DQ Gate",
            "dq_gate",
            "Rules " + ", ".join(r.code for r in pl.DQ_RULES) + " (KB §3.11)",
        )
    )
    nodes += [_table_node(t, "silver") for t in pl.SILVER_TABLES]
    nodes += [_table_node(t, "gold") for t in pl.GOLD_TABLES]
    nodes += [_table_node(t, "dq") for t in pl.DQ_TABLES]
    edges = [LineageEdge(*e) for e in _EDGES]
    source = catalog.profile.source
    for mid, definition in catalog.registry.metrics.items():
        if mid not in catalog.profile.metrics:
            continue
        nid = f"metric.{mid}"
        nodes.append(LineageNode(nid, definition.label, "metric", f"Metric {mid}"))
        edges.append(LineageEdge(source.monthly.table, nid, "whole months"))
        if source.daily is not None:
            edges.append(LineageEdge(source.daily.table, nid, "any date range"))
    return LineageGraph(tuple(nodes), tuple(edges))
