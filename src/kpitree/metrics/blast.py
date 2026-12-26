"""Blast radius of the error rules: what a rule would let through if it were off (ADR-0022 F1).

The rows an error rule quarantined would pass the gate. Their amount is a phantom value that would
enter the indicators, not lost revenue. Only the gate is modelled; the amount is read from the raw
payload that the quarantine keeps, as in :mod:`kpitree.metrics.quality`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

import duckdb

from kpitree.common.sql import statement
from kpitree.contracts.pipeline import QUARANTINE_RECORDS, DqRule
from kpitree.metrics.lineage import GATE, LineageGraph
from kpitree.metrics.meta import data_span
from kpitree.metrics.models import Catalog, ImpactDef, ProductMetric, SumMetric
from kpitree.metrics.quality import QualitySummary, quality_summary, quantity_term
from kpitree.metrics.sql import Period, Query, segment_measures_query

_FILE = "blast.sql"

Effect = Literal["direct", "partial", "reached", "unaffected"]
Status = Literal["origin", "quantified", "reached", "unaffected"]

REASONS: dict[str, str] = {
    "origin": "The selected rules are applied here.",
    "unaffected": "Not built from the rows that the selected rules would let through.",
    "reached": "Built from affected tables; the size is not known.",
    "silver": "Would receive the rows that the selected rules hold back.",
    "quarantine": "Would no longer hold the rows that the selected rules hold back.",
    "table": "Would take in the amount of the leaked rows as written, not spread by day.",
    "direct": "Reads the amount of the leaked rows.",
    "partial": "Contains the amount; the other changes of the leaked rows are not estimated.",
    "metric_reached": "Moves with the leaked rows; the size is not known.",
    "metric_unaffected": "Reads nothing that a leaked row changes.",
}


@dataclass(frozen=True)
class Impact:
    """What some rules hold back.

    Attributes:
        rows: Quarantined rows.
        rows_counted: Rows that would count in the indicators; ``None`` without an impact block.
        rows_valued: Counted rows with a usable amount in the profile's currency.
        carried: Amount of every row that could be valued, counted or not; ``None`` when none
            could (and always without a ``quality`` block).
        phantom: Amount of the counted rows that could be valued: 0 when no row counts, ``None``
            when rows count but none can be valued or without an impact block.
    """

    rows: int
    rows_counted: int | None
    rows_valued: int | None
    carried: Decimal | None
    phantom: Decimal | None

    @property
    def rows_unvalued(self) -> int | None:
        """Counted rows without a usable amount (another currency, or no amount)."""
        if self.rows_counted is None or self.rows_valued is None:
            return None
        return self.rows_counted - self.rows_valued


def _phantom(counted: int, valued: int, amount: Decimal | None) -> Decimal | None:
    if counted == 0:
        return Decimal(0)
    return amount if valued else None


def combine(parts: Sequence[Impact]) -> Impact:
    """Impact of several rules together (the rules claim distinct rows)."""
    rows = sum(p.rows for p in parts)
    carried = [p.carried for p in parts if p.carried is not None]
    total_carried = sum(carried, Decimal(0)) if carried else None
    if any(p.rows_counted is None or p.rows_valued is None for p in parts):
        return Impact(rows, None, None, total_carried, None)
    counted = sum(p.rows_counted or 0 for p in parts)
    valued = sum(p.rows_valued or 0 for p in parts)
    amounts = [p.phantom for p in parts if p.phantom is not None]
    return Impact(
        rows, counted, valued, total_carried, _phantom(counted, valued, sum(amounts, Decimal(0)))
    )


@dataclass(frozen=True)
class BlastRules:
    """The error rules with what each holds back, and the quality summary they come from.

    Attributes:
        summary: Health Score and counts over all batches.
        rules: ``(rule, impact)`` for every error rule, in the order they apply.
        impact: The profile's impact block, if any.
        queries: Executed queries.
    """

    summary: QualitySummary
    rules: tuple[tuple[DqRule, Impact], ...]
    impact: ImpactDef | None
    queries: tuple[tuple[str, Query], ...]

    def of(self, codes: Iterable[str]) -> Impact:
        """Impact of the selected rules together."""
        chosen = set(codes)
        return combine([i for r, i in self.rules if r.code in chosen])


RuleImpacts = tuple[tuple[str, Impact], ...]  # rule code and what it holds back


def impact_query(catalog: Catalog) -> Query | None:
    """Query ``blast_by_rule`` of the profile; ``None`` without a ``quality`` block.

    It reads the payload of every quarantined row, which makes it the slow part of the view. Its
    result depends on the published data and the profile only, not on a request.
    """
    quality = catalog.profile.quality
    if quality is None:
        return None
    counted = quality.impact.counted if quality.impact is not None else None
    terms = [quantity_term(i) for i in range(len(quality.quantity_fields))]
    text = statement("kpitree.metrics", _FILE, "blast_by_rule", folder="queries")
    params: dict[str, object] = {
        "amount_path": f"$.{quality.amount_field}",
        "currency_path": f"$.{quality.currency_field}" if quality.currency_field else None,
        "currency": catalog.profile.currency.code,
        "counted_path": f"$.{counted.field}" if counted else None,
        "counted_values": counted.values if counted else None,
        **{f"quantity_path_{i}": f"$.{f}" for i, f in enumerate(quality.quantity_fields)},
    }
    return Query(text.replace("{quantity}", " + ".join(terms) or "1"), params)


def rule_impacts(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> RuleImpacts:
    """What each rule with quarantined rows holds back, from :func:`impact_query`."""
    query = impact_query(catalog)
    if query is None:
        return ()
    assert catalog.profile.quality is not None
    has_impact = catalog.profile.quality.impact is not None
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    return tuple((str(r[0]), _impact(r, has_impact)) for r in rows)


def read_rules(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    held_back: Callable[[], RuleImpacts] | None = None,
) -> BlastRules:
    """Rows, amounts and the quality summary of every error rule over all batches.

    ``held_back`` supplies the result of :func:`rule_impacts`, e.g. from a cache.
    """
    summary = quality_summary(con, None, catalog.dq_rules)
    by_code = {r.code: r for r in catalog.dq_rules}
    rules = [by_code[c] for c in catalog.error_rule_order]
    quality = catalog.profile.quality
    impact = quality.impact if quality is not None else None
    queries = list(summary.queries)
    query = impact_query(catalog)
    if query is None:
        impacts = {
            c: Impact(n, None, None, None, None) for c, n in summary.quarantined_by_rule.items()
        }
    else:
        queries.append(("blast_by_rule", query))
        impacts = dict(rule_impacts(con, catalog) if held_back is None else held_back())
    nothing = (
        Impact(0, None, None, None, None) if impact is None else Impact(0, 0, 0, None, Decimal(0))
    )
    return BlastRules(
        summary,
        tuple((r, impacts.get(r.code, nothing)) for r in rules),
        impact,
        tuple(queries),
    )


def _impact(row: tuple[Any, ...], has_impact: bool) -> Impact:
    rows, counted, valued = int(row[1]), int(row[2]), int(row[3])
    if not has_impact:
        return Impact(rows, None, None, row[4], None)
    return Impact(rows, counted, valued, row[4], _phantom(counted, valued, row[5]))


@dataclass(frozen=True)
class Health:
    """Health Score now and with the selected rules off.

    Attributes:
        now: Score over all batches.
        open: Score if the selected rows passed the gate (it looks better, the data are not).
        change: ``open - now``.
    """

    now: float | None
    open: float | None
    change: float | None


def health(summary: QualitySummary, rows: int) -> Health:
    """Health Score if ``rows`` of the quarantined rows had passed the gate."""
    sel = summary.selected
    if not sel.rows_in or sel.health_score is None:
        return Health(None, None, None)
    opened = 1.0 - (sel.rows_quarantined - rows) / sel.rows_in
    return Health(sel.health_score, opened, opened - sel.health_score)


@dataclass(frozen=True)
class MetricEffect:
    """How a metric depends on the leaked rows.

    Attributes:
        effect: ``direct`` (a product metric of the impact measure), ``partial`` (a sum with such
            a term), ``reached`` (moves, size unknown) or ``unaffected``.
        sign: Sign of the amount in the metric (+1 direct, the term's sign for partial, else 0).
    """

    effect: Effect
    sign: Literal[-1, 0, 1]

    @property
    def reason(self) -> str:
        """One plain sentence on how the metric depends on the leaked rows."""
        return REASONS[
            self.effect if self.effect in ("direct", "partial") else f"metric_{self.effect}"
        ]

    def value(self, phantom: Decimal | None) -> Decimal | None:
        """Change of the metric: sign x phantom, ``None`` when it cannot be told."""
        if self.effect not in ("direct", "partial") or phantom is None:
            return None
        return phantom * self.sign


def metric_effects(
    catalog: Catalog, impact: ImpactDef | None, phantom: Decimal | None
) -> dict[str, MetricEffect]:
    """Effect of the leaked rows on every metric of the profile, in profile order."""
    out: dict[str, MetricEffect] = {}
    for mid, metric in catalog.profile.metrics.items():
        if impact is None:
            out[mid] = MetricEffect("reached", 0)
        elif not set(catalog.measures_of(mid)) & set(impact.measures):
            out[mid] = MetricEffect("unaffected", 0)
        else:
            out[mid] = _touched(catalog, impact, mid, metric, phantom)
    return out


def _touched(
    catalog: Catalog,
    impact: ImpactDef,
    mid: str,
    metric: ProductMetric | SumMetric,
    phantom: Decimal | None,
) -> MetricEffect:
    registry = catalog.registry.metrics
    found: MetricEffect | None = None
    if isinstance(metric, ProductMetric) and registry[mid].measure == impact.measure:
        found = MetricEffect("direct", 1)
    elif isinstance(metric, SumMetric):
        for term in metric.terms:
            if registry[term.metric].measure == impact.measure:
                found = MetricEffect("partial", term.sign)
    if found is None or phantom is None:
        return MetricEffect("reached", 0)
    return found


@dataclass(frozen=True)
class MetricBases:
    """Signed sum of each metric over all complete months.

    Attributes:
        values: Metric id to base, in profile order.
        query: The executed query.
    """

    values: dict[str, Decimal]
    query: Query


def metric_bases(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> MetricBases:
    """Base of every metric: what the leaked amount is compared with."""
    p = catalog.profile
    span = data_span(con, catalog)
    measures = [
        m
        for m in catalog.registry.measures
        if m in {s.measure for mid in p.metrics for s, _ in catalog.components(mid)}
    ]
    query = segment_measures_query(
        catalog, measures, [Period(span.first_month, span.months_end)], {}, p.source.monthly
    )
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    skip = 1 + len(p.segment_by)
    total = {
        m: sum((Decimal(r[skip + i] or 0) for r in rows), Decimal(0))
        for i, m in enumerate(measures)
    }
    values = {
        mid: sum((total[s.measure] * sign for s, sign in catalog.components(mid)), Decimal(0))
        for mid in p.metrics
    }
    return MetricBases(values, query)


@dataclass(frozen=True)
class NodeImpact:
    """A lineage node and what a leaked row does to it.

    Attributes:
        node_id: Id in ``GET /lineage``.
        status: ``origin``, ``quantified`` (a size is known), ``reached`` or ``unaffected``.
        rows: Change of the row count (quantified tables).
        value: Change of the amount (tables and metrics that carry it).
        partial: The value is only one part of what changes.
        reason: One plain sentence.
    """

    node_id: str
    status: Status
    rows: int | None
    value: Decimal | None
    partial: bool
    reason: str


@dataclass(frozen=True)
class EdgeImpact:
    """A lineage edge; ``shows_rows`` and ``shows_value`` mark the size of the target it repeats."""

    source: str
    target: str
    affected: bool
    shows_rows: bool
    shows_value: bool


@dataclass(frozen=True)
class BlastGraph:
    """Nodes and edges of the lineage graph, in the order of ``GET /lineage``."""

    nodes: tuple[NodeImpact, ...]
    edges: tuple[EdgeImpact, ...]


def classify_graph(
    catalog: Catalog,
    graph: LineageGraph,
    rows: int,
    phantom: Decimal | None,
    effects: dict[str, MetricEffect],
) -> BlastGraph:
    """Status and size of every node and edge for ``rows`` leaked rows of amount ``phantom``."""
    source = catalog.profile.source
    tables = {source.monthly.table, *([source.daily.table] if source.daily else [])}
    downstream = {n.id for n in graph.downstream(GATE)}
    silver = {
        e.target for e in graph.edges if e.source == GATE and graph.node(e.target).layer == "silver"
    }

    def node(nid: str, layer: str) -> NodeImpact:
        if nid == GATE:
            return NodeImpact(nid, "origin", None, None, False, REASONS["origin"])
        if nid == QUARANTINE_RECORDS.name:
            return NodeImpact(nid, "quantified", -rows, None, False, REASONS["quarantine"])
        if nid in silver:
            return NodeImpact(nid, "quantified", rows, None, False, REASONS["silver"])
        if layer == "metric":
            return _metric_node(nid, effects[nid.removeprefix("metric.")], phantom)
        if nid in tables and phantom is not None:
            return NodeImpact(nid, "quantified", None, phantom, False, REASONS["table"])
        if nid in downstream:
            return NodeImpact(nid, "reached", None, None, False, REASONS["reached"])
        return NodeImpact(nid, "unaffected", None, None, False, REASONS["unaffected"])

    nodes = tuple(node(n.id, n.layer) for n in graph.nodes)
    by_id = {n.node_id: n for n in nodes}

    def touched(nid: str) -> bool:
        return by_id[nid].status in ("quantified", "reached")

    edges = tuple(
        EdgeImpact(
            e.source,
            e.target,
            touched(e.target) and (e.source == GATE or touched(e.source)),
            e.source == GATE and by_id[e.target].rows is not None,
            e.source in tables
            and graph.node(e.target).layer == "metric"
            and by_id[e.target].value is not None,
        )
        for e in graph.edges
    )
    return BlastGraph(nodes, edges)


def _metric_node(nid: str, effect: MetricEffect, phantom: Decimal | None) -> NodeImpact:
    value = effect.value(phantom)
    if effect.effect == "unaffected":
        return NodeImpact(nid, "unaffected", None, None, False, effect.reason)
    if value is None:
        return NodeImpact(nid, "reached", None, None, False, effect.reason)
    return NodeImpact(nid, "quantified", None, value, effect.effect == "partial", effect.reason)
