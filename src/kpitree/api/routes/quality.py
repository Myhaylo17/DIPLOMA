"""``GET /quality/summary`` and ``GET /quality/quarantine`` (KB §3.11, §5, page 6)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums
from kpitree.metrics.quality import (
    HEALTH_SLA,
    QualitySummary,
    QuarantineValue,
    RejectedValue,
    quality_summary,
    quarantine_page,
    quarantine_value,
)

router = APIRouter(tags=["quality"], responses=ERROR_RESPONSES)

HEALTH_FORMULA = "Health Score = 1 - rows_quarantined / rows_in (per batch; KB §3.11)"
NEGATIVE_MARGIN_NOTE = (
    "A negative margin is a business fact, not a data error: it is an alert on gold (R09) and "
    "never a quarantine reason."
)
MATERIALITY_NOTE = (
    "Value carried by rejected rows, as the source wrote it. It is not lost revenue: a duplicate "
    "loses nothing, a cancelled record earns nothing, an implausible amount is counted as "
    "written, and the value of a record is not revenue spread by day."
)
BatchParam = Annotated[str | None, Query(description="Bronze batch id; all batches when omitted.")]


class BatchOut(BaseModel):
    """Counts of one batch (or the sum over all)."""

    batch_id: str
    rows_in: Num
    rows_ok: Num
    rows_warned: Num
    rows_quarantined: Num
    health_score: Num | None


class HealthOut(BaseModel):
    """Health Score of the selection against the SLA line."""

    score: Num | None
    sla: Num
    meets_sla: bool | None


class SankeyNode(BaseModel):
    """A node of the Bronze → DQ Gate → Silver/Quarantine diagram."""

    id: str
    label: str
    kind: Literal["bronze", "gate", "silver", "quarantine"]


class SankeyLink(BaseModel):
    """A flow of rows; ``rule_code`` names the rule for a quarantine link."""

    source: str
    target: str
    rows: Num
    share_of_batch: Num | None
    rule_code: str | None


class Sankey(BaseModel):
    """Data of the Sankey diagram."""

    nodes: list[SankeyNode]
    links: list[SankeyLink]


class RuleOut(BaseModel):
    """A rule of the catalog with the rows it caught in the selection.

    ``title``, ``checks``, ``risk`` and ``action`` explain the rule in plain words.
    """

    code: str
    name: str
    severity: str
    description: str
    title: str
    checks: str
    risk: str
    action: str
    rows: Num


class AlertsOut(BaseModel):
    """R09: segment-months with negative profit."""

    negative_margin_cells: Num
    total_cells: Num
    note: str


class MaterialityCounts(BaseModel):
    """Rejected rows by whether they can be valued; the three counts add up to the rejected rows.

    ``value`` is ``None`` when no row could be valued.
    """

    value: Num | None
    rows_valued: Num
    rows_other_currency: Num
    rows_no_amount: Num


class MaterialityRuleOut(MaterialityCounts):
    """One error rule with rejected rows."""

    rule_code: str


class MaterialityOut(BaseModel):
    """Value carried by rejected rows; not lost revenue (ADR-0021)."""

    note: str
    total: MaterialityCounts
    rules: list[MaterialityRuleOut]


class QualitySummaryResponse(BaseModel):
    """Health Score, per-batch history, rules and Sankey data."""

    data_version: str
    batch_id: str | None
    batches: list[BatchOut]
    selected: BatchOut
    health: HealthOut
    sankey: Sankey
    rules: list[RuleOut]
    alerts: AlertsOut | None
    materiality: MaterialityOut | None


class QuarantineItem(BaseModel):
    """One quarantined row with its raw source payload."""

    batch_id: str
    detected_batch_id: str
    source_table: str
    extract_seq: int
    booking_id: int
    rule_code: str
    rule_name: str
    severity: str
    reason: str
    detected_at: datetime
    raw_payload: dict[str, Any]


class QuarantineResponse(BaseModel):
    """A page of the quarantine (``total`` counts rows of the filter)."""

    data_version: str
    total: int
    limit: int
    offset: int
    items: list[QuarantineItem]


def _read(ctx: Ctx, batch_id: str | None) -> tuple[QualitySummary, QuarantineValue | None]:
    s = quality_summary(ctx.con, batch_id, ctx.catalog.dq_rules)
    profile = ctx.catalog.profile
    if profile.quality is None:
        return s, None
    return s, quarantine_value(
        ctx.con,
        batch_id,
        profile.quality,
        profile.currency.code,
        ctx.catalog.dq_rules,
        profile.ingest,
    )


def quality_maker(profile: str, batch_id: str | None) -> KeyMaker:
    """Key maker of a quality summary."""
    return KeyMaker("dq", p=profile, **({"b": batch_id} if batch_id else {}))


def _batch(keys: KeyMaker, b: Any, prefix: str) -> BatchOut:
    return BatchOut(
        batch_id=b.batch_id,
        rows_in=keys.num(b.rows_in, f"{prefix}.rows_in"),
        rows_ok=keys.num(b.rows_ok, f"{prefix}.rows_ok"),
        rows_warned=keys.num(b.rows_warned, f"{prefix}.rows_warned"),
        rows_quarantined=keys.num(b.rows_quarantined, f"{prefix}.rows_quarantined"),
        health_score=keys.opt(b.health_score, f"{prefix}.health"),
    )


def _counts(keys: KeyMaker, prefix: str, c: RejectedValue) -> MaterialityCounts:
    return MaterialityCounts(
        value=keys.opt(None if c.value is None else float(c.value), f"{prefix}.value"),
        rows_valued=keys.num(c.rows_valued, f"{prefix}.valued"),
        rows_other_currency=keys.num(c.rows_other_currency, f"{prefix}.other_currency"),
        rows_no_amount=keys.num(c.rows_no_amount, f"{prefix}.no_amount"),
    )


def _materiality(keys: KeyMaker, v: QuarantineValue) -> MaterialityOut:
    return MaterialityOut(
        note=MATERIALITY_NOTE,
        total=_counts(keys, "mat.total", v.total),
        rules=[
            MaterialityRuleOut(rule_code=code, **dict(_counts(keys, f"mat.{code}", c)))
            for code, c in v.rules
        ],
    )


def build_quality(
    ctx: Ctx, s: QualitySummary, keys: KeyMaker, value: QuarantineValue | None
) -> QualitySummaryResponse:
    """API form of the quality summary; ``value`` is ``None`` for a profile without ``quality``."""
    sel = s.selected
    nodes = [
        SankeyNode(id="bronze", label="Bronze", kind="bronze"),
        SankeyNode(id="dq_gate", label="DQ Gate", kind="gate"),
        SankeyNode(id="silver", label="Silver / Gold", kind="silver"),
    ]
    links = [
        SankeyLink(
            source="bronze",
            target="dq_gate",
            rows=keys.num(sel.rows_in, "link.in"),
            share_of_batch=keys.opt(1.0 if sel.rows_in else None, "link.in.share"),
            rule_code=None,
        ),
        SankeyLink(
            source="dq_gate",
            target="silver",
            rows=keys.num(sel.rows_ok, "link.ok"),
            share_of_batch=keys.opt(
                sel.rows_ok / sel.rows_in if sel.rows_in else None, "link.ok.share"
            ),
            rule_code=None,
        ),
    ]
    rules = []
    for r in s.rules:
        count = (
            s.quarantined_by_rule.get(r.code, 0)
            if r.severity == "error"
            else s.warned_by_rule.get(r.code, 0)
            if r.severity == "warning"
            else s.alert_cells
        )
        rules.append(
            RuleOut(
                code=r.code,
                name=r.name,
                severity=r.severity,
                description=r.description,
                title=r.title,
                checks=r.checks,
                risk=r.risk,
                action=r.action,
                rows=keys.num(count, f"rule.{r.code}"),
            )
        )
        if r.severity == "error" and s.quarantined_by_rule.get(r.code, 0) > 0:
            nodes.append(
                SankeyNode(id=f"quarantine.{r.code}", label=f"{r.code} {r.name}", kind="quarantine")
            )
            links.append(
                SankeyLink(
                    source="dq_gate",
                    target=f"quarantine.{r.code}",
                    rows=keys.num(count, f"link.{r.code}"),
                    share_of_batch=keys.opt(
                        count / sel.rows_in if sel.rows_in else None, f"link.{r.code}.share"
                    ),
                    rule_code=r.code,
                )
            )
    return QualitySummaryResponse(
        data_version=ctx.data_version,
        batch_id=s.batch_id,
        batches=[_batch(keys, b, f"batch.{i}") for i, b in enumerate(s.batches)],
        selected=_batch(keys, sel, "sel"),
        health=HealthOut(
            score=keys.opt(sel.health_score, "sel.health"),
            sla=keys.num(HEALTH_SLA, "sla"),
            meets_sla=None if sel.health_score is None else sel.health_score >= HEALTH_SLA,
        ),
        sankey=Sankey(nodes=nodes, links=links),
        rules=rules,
        # A profile without an alert rule has nothing to report here (no costs, no margin).
        alerts=AlertsOut(
            negative_margin_cells=keys.num(s.alert_cells, "alerts.negative"),
            total_cells=keys.num(s.total_cells, "alerts.cells"),
            note=NEGATIVE_MARGIN_NOTE,
        )
        if any(r.severity == "alert" for r in s.rules)
        else None,
        materiality=None if value is None else _materiality(keys, value),
    )


@router.get(
    "/quality/summary", operation_id="quality_summary", response_model=QualitySummaryResponse
)
def get_summary(ctx: CtxDep, batch_id: BatchParam = None) -> QualitySummaryResponse:
    """Health Score, Sankey data (Bronze → DQ Gate → Silver or the rule that quarantined),
    rule counts, the R09 alert count and the value carried by rejected rows for one batch or
    all batches."""
    s, value = _read(ctx, batch_id)
    return build_quality(ctx, s, quality_maker(ctx.catalog.profile.id, batch_id), value)


@router.get(
    "/quality/quarantine", operation_id="quality_quarantine", response_model=QuarantineResponse
)
def get_quarantine(
    ctx: CtxDep,
    batch_id: BatchParam = None,
    rule_code: Annotated[str | None, Query(description="Rule code such as R03.")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> QuarantineResponse:
    """Paginated quarantine with the raw source row as JSON, in extract order."""
    page = quarantine_page(
        ctx.con,
        batch_id=batch_id,
        rule_code=rule_code,
        limit=limit,
        offset=offset,
        rules=ctx.catalog.dq_rules,
    )
    return QuarantineResponse(
        data_version=ctx.data_version,
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        items=[QuarantineItem(**vars(r)) for r in page.rows],
    )


def _explain_materiality(
    ctx: Ctx, body: QualitySummaryResponse, v: QuarantineValue, batch: str | None, node: str
) -> Explanation:
    quality = ctx.catalog.profile.quality
    assert quality is not None
    kind = node.rsplit(".", 1)[-1]
    quantity = f" x ({' + '.join(quality.quantity_fields)})" if quality.quantity_fields else ""
    code = ctx.catalog.profile.currency.code
    usable = quality.amount_field + (
        f" and {', '.join(quality.quantity_fields)}" if quality.quantity_fields else ""
    )
    other = (
        f"Rejected rows whose {quality.currency_field} is not {code} or is missing; "
        "they are counted, never summed."
        if quality.currency_field
        else f"Always 0: the payload has no currency field, every amount is in {code}."
    )
    formulas = {
        "value": (
            f"value = Σ {quality.amount_field}{quantity} over the rows counted as valued; "
            + (
                f"a row whose {quality.currency_field} is not {code} is not summed."
                if quality.currency_field
                else f"every amount is taken to be in {code}."
            )
        ),
        "valued": f"Rejected rows in {code} with {usable} present, readable and not negative.",
        "other_currency": other,
        "no_amount": f"Rejected rows in {code} where {usable} is missing, unreadable or negative.",
    }
    scope = "all rejected rows" if node.startswith("mat.total.") else "one rule"
    return Explanation(
        title=f"Rejected rows, {kind.replace('_', ' ')} ({scope})",
        value=collect_nums(body)[node],
        unit="money" if kind == "value" else "count",
        formula=formulas[kind],
        inputs=[
            ("Batch", batch or "all"),
            ("Amount field", quality.amount_field),
            ("Quantity fields", ", ".join(quality.quantity_fields) or "none"),
            ("Currency field", quality.currency_field or "none"),
            ("Currency", code),
        ],
        queries=[("quarantine_value", v.query)],
        tables=["quarantine_records"],
        notes=[MATERIALITY_NOTE],
    )


def explain_quality(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/quality/summary`` by recomputing it."""
    batch = params.get("b")
    s, value = _read(ctx, batch)
    body = build_quality(ctx, s, quality_maker(ctx.catalog.profile.id, batch), value)
    values = collect_nums(body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    if value is not None and node.startswith("mat."):
        return _explain_materiality(ctx, body, value, batch, node)
    is_ratio = node.endswith(("health", "share")) or node == "sla"
    sel = s.selected
    order = ", ".join(ctx.catalog.error_rule_order)
    formula = (
        HEALTH_FORMULA
        if node.endswith("health") or node == "sla"
        else (
            "Rows counted per batch from the DQ gate; error rules apply in order and a row is "
            f"quarantined by the first rule it fails ({order})."
        )
    )
    return Explanation(
        title=f"Data quality: {node}",
        value=values[node],
        unit="share" if is_ratio else "count",
        formula=formula,
        inputs=[
            ("Batch", s.batch_id or "all"),
            ("Rows in", float(sel.rows_in)),
            ("Rows accepted", float(sel.rows_ok)),
            ("Rows quarantined", float(sel.rows_quarantined)),
        ],
        queries=list(s.queries),
        tables=["dq_batch_summary", "quarantine_records", "dq_warnings", "dq_alerts"],
        notes=[NEGATIVE_MARGIN_NOTE] if body.alerts else [],
    )
