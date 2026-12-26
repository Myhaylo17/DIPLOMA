"""``GET /lineage/blast-radius``: what a disabled quality rule would let through (ADR-0022 F1)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums
from kpitree.api.routes.quality import HEALTH_FORMULA
from kpitree.api.schemas import NoticeOut
from kpitree.metrics.blast import (
    BlastRules,
    Impact,
    MetricBases,
    MetricEffect,
    classify_graph,
    health,
    metric_bases,
    metric_effects,
    read_rules,
    rule_impacts,
)
from kpitree.metrics.lineage import build_graph
from kpitree.metrics.models import Catalog
from kpitree.metrics.quality import HEALTH_SLA

router = APIRouter(tags=["lineage"], responses=ERROR_RESPONSES)


class BlastRuleOut(BaseModel):
    """An error rule with the rows it holds back."""

    code: str
    title: str
    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastTotalsOut(BaseModel):
    """The selected rules together."""

    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastHealthOut(BaseModel):
    """Health Score now and with the selected rules off; the second one looks better."""

    now: Num | None
    open: Num | None
    change: Num | None
    sla: Num


class BlastNodeOut(BaseModel):
    """A lineage node; `id` is that of `GET /lineage`."""

    id: str
    label: str
    layer: str
    status: Literal["origin", "quantified", "reached", "unaffected"]
    rows: Num | None
    value: Num | None
    partial: bool
    reason: str


class BlastEdgeOut(BaseModel):
    """A lineage edge, in the order of `GET /lineage`."""

    source: str
    target: str
    affected: bool
    rows: Num | None
    value: Num | None


class BlastMetricOut(BaseModel):
    """A metric of the profile over all complete months."""

    id: str
    label: str
    unit: str
    effect: Literal["direct", "partial", "reached", "unaffected"]
    base: Num
    value: Num | None
    share: Num | None
    reason: str


class BlastOut(BaseModel):
    """Impact of the selected rules."""

    totals: BlastTotalsOut
    health: BlastHealthOut
    nodes: list[BlastNodeOut]
    edges: list[BlastEdgeOut]
    metrics: list[BlastMetricOut]


class BlastResponse(BaseModel):
    """Catalogue of the error rules and, with a selection, what they hold back."""

    profile: str
    data_version: str
    measure: str | None
    measure_label: str | None
    rules: list[BlastRuleOut]  # every error rule in Catalog.error_rule_order, also with 0 rows
    selected: list[str]  # same order, without repeats
    blast: BlastOut | None  # None without a selection
    notices: list[NoticeOut]


@router.get(
    "/lineage/blast-radius", operation_id="lineage_blast_radius", response_model=BlastResponse
)
def get_blast_radius(
    ctx: CtxDep,
    rules: Annotated[
        list[str] | None,
        Query(description="Codes of error rules to switch off; repeat the parameter for several."),
    ] = None,
) -> BlastResponse:
    """Rows and value that the selected error rules hold back, along the lineage graph.

    The amount is a phantom value that would enter the KPI, not lost revenue. Without `rules` only
    the catalogue of the rules is returned.
    """
    return _compute(ctx, _selection(ctx.catalog, rules)).body


NOTICES = {
    "first_rule_only": (
        "A row is stored under the first rule it failed and later rules are not run again, so "
        "the amount is an upper bound for the rows it values."
    ),
    "gate_only": (
        "Only the gate is modelled: leaked rows could make other rows fail, and later checks "
        "could stop the publication."
    ),
    "not_prorated": (
        "The value of a record is not spread by day, and some records may lie outside the "
        "complete months, so the share is indicative."
    ),
    "duplicates_as_written": "Duplicates and implausible amounts count as written.",
    "score_looks_better": (
        "With a rule off the Health Score rises, because fewer rows are rejected. "
        "The data are worse."
    ),
    "no_impact_block": (
        "The profile does not say how a leaked row changes the indicators, so only the rows and "
        "the Health Score are shown."
    ),
}


@dataclass(frozen=True)
class _Computed:
    body: BlastResponse
    rules: BlastRules
    bases: MetricBases | None
    selected: tuple[str, ...]


def _selection(catalog: Catalog, requested: Sequence[str] | None) -> tuple[str, ...]:
    """Requested codes without repeats, in the order the rules apply."""
    asked = {c.strip() for c in requested or [] if c.strip()}
    order = catalog.error_rule_order
    unknown = sorted(asked - set(order))
    if unknown:
        raise ApiError(
            422,
            "unknown_rule",
            "Only the error rules of this profile can be switched off.",
            details={"rules": unknown},
        )
    return tuple(c for c in order if c in asked)


@dataclass(frozen=True)
class _Counts:
    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


def _counts(keys: KeyMaker, prefix: str, i: Impact) -> _Counts:
    def count(value: int | None, field: str) -> Num | None:
        return keys.opt(None if value is None else float(value), f"{prefix}.{field}")

    def money(value: Decimal | None, field: str) -> Num | None:
        return keys.opt(None if value is None else float(value), f"{prefix}.{field}")

    return _Counts(
        keys.num(i.rows, f"{prefix}.rows"),
        count(i.rows_counted, "rows_counted"),
        count(i.rows_valued, "rows_valued"),
        count(i.rows_unvalued, "rows_unvalued"),
        money(i.carried, "carried"),
        money(i.phantom, "phantom"),
    )


def _notices(catalog: Catalog, total: Impact, has_impact: bool) -> list[NoticeOut]:
    codes = ["gate_only", "score_looks_better"]
    if has_impact:
        codes = [
            "first_rule_only",
            "gate_only",
            "not_prorated",
            "duplicates_as_written",
            *codes[1:],
        ]
    out = [NoticeOut(code=c, message=NOTICES[c], context={}) for c in codes]
    unvalued = total.rows_unvalued
    if unvalued:
        currency = catalog.profile.currency.code
        out.append(
            NoticeOut(
                code="unvalued_rows",
                message=(
                    f"Rows that would count but have no usable amount in {currency}: {unvalued}. "
                    "They are not in the amount, so the upper bound does not cover them."
                ),
                context={"rows": unvalued, "currency": currency},
            )
        )
    if not has_impact:
        out.append(
            NoticeOut(code="no_impact_block", message=NOTICES["no_impact_block"], context={})
        )
    return out


def _blast(
    ctx: Ctx, keys: KeyMaker, read: BlastRules, selected: tuple[str, ...], bases: MetricBases
) -> tuple[BlastOut, list[NoticeOut]]:
    catalog = ctx.catalog
    total = read.of(selected)
    totals = BlastTotalsOut(**vars(_counts(keys, "total", total)))
    h = health(read.summary, total.rows)
    effects = metric_effects(catalog, read.impact, total.phantom)
    graph = build_graph(catalog)
    impact = classify_graph(catalog, graph, total.rows, total.phantom, effects)
    rows_num: dict[str, Num | None] = {}
    value_num: dict[str, Num | None] = {}
    nodes = []
    for n, lineage in zip(impact.nodes, graph.nodes, strict=True):
        rows_num[n.node_id] = keys.opt(
            None if n.rows is None else float(n.rows), f"node.{n.node_id}.rows"
        )
        value_num[n.node_id] = keys.opt(
            None if n.value is None else float(n.value), f"node.{n.node_id}.value"
        )
        nodes.append(
            BlastNodeOut(
                id=n.node_id,
                label=lineage.label,
                layer=lineage.layer,
                status=n.status,
                rows=rows_num[n.node_id],
                value=value_num[n.node_id],
                partial=n.partial,
                reason=n.reason,
            )
        )
    edges = [
        BlastEdgeOut(
            source=e.source,
            target=e.target,
            affected=e.affected,
            rows=rows_num[e.target] if e.shows_rows else None,
            value=value_num[e.target] if e.shows_value else None,
        )
        for e in impact.edges
    ]
    out = BlastOut(
        totals=totals,
        health=BlastHealthOut(
            now=keys.opt(h.now, "health.now"),
            open=keys.opt(h.open, "health.open"),
            change=keys.opt(h.change, "health.change"),
            sla=keys.num(HEALTH_SLA, "health.sla"),
        ),
        nodes=nodes,
        edges=edges,
        metrics=_metrics(ctx, keys, effects, bases, total.phantom),
    )
    return out, _notices(catalog, total, read.impact is not None)


def _metrics(
    ctx: Ctx,
    keys: KeyMaker,
    effects: dict[str, MetricEffect],
    bases: MetricBases,
    phantom: Decimal | None,
) -> list[BlastMetricOut]:
    registry = ctx.catalog.registry.metrics
    out = []
    for mid, effect in effects.items():
        base = bases.values[mid]
        value = effect.value(phantom)
        share = None if value is None or base == 0 else float(value / abs(base))
        out.append(
            BlastMetricOut(
                id=mid,
                label=registry[mid].label,
                unit=registry[mid].unit,
                effect=effect.effect,
                base=keys.num(float(base), f"metric.{mid}.base"),
                value=keys.opt(None if value is None else float(value), f"metric.{mid}.value"),
                share=keys.opt(share, f"metric.{mid}.share"),
                reason=effect.reason,
            )
        )
    return out


def _compute(ctx: Ctx, selected: tuple[str, ...]) -> _Computed:
    """The response for the selected codes (checked, in rule order)."""
    catalog = ctx.catalog
    read = read_rules(
        ctx.con,
        catalog,
        held_back=lambda: ctx.state.held_back.get(
            catalog.profile.id, ctx.data_version, None, lambda: rule_impacts(ctx.con, catalog)
        ),
    )
    catalogue = KeyMaker("blast", p=catalog.profile.id)
    impact = read.impact
    label = catalog.registry.measures[impact.measure].label if impact is not None else None
    bases = metric_bases(ctx.con, catalog) if selected else None
    blast = notices = None
    if bases is not None:
        keys = KeyMaker("blast", p=catalog.profile.id, r=",".join(selected))
        blast, notices = _blast(ctx, keys, read, selected, bases)
    body = BlastResponse(
        profile=catalog.profile.id,
        data_version=ctx.data_version,
        measure=impact.measure if impact is not None else None,
        measure_label=label,
        rules=[
            BlastRuleOut(
                code=r.code, title=r.title, **vars(_counts(catalogue, f"rule.{r.code}", i))
            )
            for r, i in read.rules
        ],
        selected=list(selected),
        blast=blast,
        notices=notices or [],
    )
    return _Computed(body, read, bases, selected)


def _selection_of_key(catalog: Catalog, text: str | None) -> tuple[str, ...]:
    try:
        return _selection(catalog, text.split(",") if text else None)
    except ApiError as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc


def _unit(ctx: Ctx, scope: str, field: str) -> str:
    if field in ("carried", "phantom"):
        return "money"
    if scope == "health":
        return "points" if field == "change" else "share"
    if scope.startswith("metric."):
        metric = scope.removeprefix("metric.")
        return (
            ctx.catalog.registry.metrics[metric].unit
            if field == "base"
            else ("share" if field == "share" else "money")
        )
    return "money" if field == "value" else "count"


def _formula(ctx: Ctx, c: _Computed, scope: str, field: str, value: float) -> str:
    catalog = ctx.catalog
    quality = catalog.profile.quality
    impact = c.rules.impact
    code = catalog.profile.currency.code
    amount = ""
    if quality is not None:
        amount = quality.amount_field + (
            f" x ({' + '.join(quality.quantity_fields)})" if quality.quantity_fields else ""
        )
    who = (
        f"rule {scope.removeprefix('rule.')}"
        if scope.startswith("rule.")
        else f"the selected rules ({', '.join(c.selected)})"
    )
    counted = (
        f"{impact.counted.field} in {', '.join(impact.counted.values)}"
        if impact is not None and impact.counted is not None
        else "every row counts"
    )
    if scope == "health":
        return {
            "open": "open = 1 - (rows_quarantined - rows of the selected rules) / rows_in",
            "change": "change = open - now (in points of the Health Score)",
        }.get(field, HEALTH_FORMULA)
    if scope.startswith("node."):
        node = scope.removeprefix("node.")
        if field == "rows":
            verb = "enter" if value >= 0 else "leave"
            return f"Rows of the selected rules ({', '.join(c.selected)}) {verb} {node}."
        return f"Phantom amount of the selected rules, added to what {node} holds."
    if scope.startswith("metric."):
        metric = scope.removeprefix("metric.")
        return {
            "base": f"Signed sum of {metric} over all complete months of the monthly table.",
            "value": f"value = sign x phantom of the selected rules, in the unit of {metric}.",
            "share": "share = value / |base|",
        }[field]
    return {
        "rows": f"Rows quarantined under {who}, over all batches.",
        "rows_counted": f"Rows of {who} where {counted}.",
        "rows_valued": f"Counted rows of {who} with a usable amount in {code}.",
        "rows_unvalued": "rows_counted - rows_valued: counted rows without a usable amount.",
        "carried": f"carried = Σ {amount} over the rows of {who} that can be valued",
        "phantom": (
            f"phantom = Σ {amount} over the quarantined rows of {who} with {counted}, in {code}"
        ),
    }[field]


def explain_blast(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/lineage/blast-radius`` by recomputing it."""
    catalog = ctx.catalog
    c = _compute(ctx, _selection_of_key(catalog, params.get("r")))
    values = collect_nums(c.body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    scope, _, field = node.rpartition(".")
    quality = catalog.profile.quality
    impact = c.rules.impact
    inputs: list[tuple[str, float | str | None]] = [
        ("Rules", ", ".join(c.selected) or "none"),
        ("Currency", catalog.profile.currency.code),
    ]
    if quality is not None:
        inputs.append(("Amount field", quality.amount_field))
        inputs.append(("Quantity fields", ", ".join(quality.quantity_fields) or "none"))
    if impact is not None and impact.counted is not None:
        inputs.append(
            ("Counts when", f"{impact.counted.field} in {', '.join(impact.counted.values)}")
        )
    queries = list(c.rules.queries)
    tables = ["quarantine_records"]
    if scope == "health":
        tables = ["dq_batch_summary", "quarantine_records"]
    elif scope.startswith("node.") and build_graph(catalog).has(scope.removeprefix("node.")):
        tables.append(scope.removeprefix("node."))
    elif scope.startswith("metric."):
        tables.append(catalog.profile.source.monthly.table)
        if c.bases is not None:
            queries.append(("metric_base", c.bases.query))
    return Explanation(
        title=f"Blast radius: {node}",
        value=values[node],
        unit=_unit(ctx, scope, field),
        formula=_formula(ctx, c, scope, field, values[node]),
        inputs=inputs,
        queries=queries,
        tables=tables,
        notes=[n.message for n in c.body.notices],
    )
