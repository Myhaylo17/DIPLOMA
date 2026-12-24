"""``GET /audit/pit``: point-in-time against naive valuation (KB §4.4 E2, §5, page 5)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep, FiltersParam, parse_filters
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import (
    KeyMaker,
    Num,
    collect_nums,
    decode_filters,
    encode_filters,
    finite,
    parse_period,
    period_text,
)
from kpitree.api.schemas import NoticeOut, PeriodOut, period_out
from kpitree.metrics.audit import AuditResult, TimelineResult, audit_timeline, pit_audit
from kpitree.metrics.decomposition import Notice
from kpitree.metrics.meta import data_span
from kpitree.metrics.models import (
    AuditDef,
    Catalog,
    VersionedAttributionAudit,
    VersionedCostAudit,
)
from kpitree.metrics.sql import Period

router = APIRouter(tags=["audit"], responses=ERROR_RESPONSES)

OPEN_END = date(9999, 12, 31)
RATE_FORMULA = (
    "PIT = Σ quantity · rate of the version valid on the booking date "
    "(booking_date >= valid_from AND booking_date < valid_to); "
    "naive = Σ quantity · rate of the current version; difference = naive - PIT"
)
ATTRIBUTION_FORMULA = (
    "PIT = Σ value by the keys each record carries (those on its own date); "
    "naive = Σ value by the keys of the entity's latest version; difference = naive - PIT"
)


def _formula(a: AuditDef) -> str:
    if isinstance(a, VersionedCostAudit):
        terms = "; ".join(
            f"{c.label} = "
            + " + ".join(
                f"round({term.base_column} · ({' + '.join(term.rate_columns)}), 2)"
                for term in c.terms
            )
            for c in a.components
        )
        return (
            "PIT = revenue - stored costs (rule version valid on the day, "
            "date >= valid_from AND date < valid_to); naive = revenue - costs at the current "
            f"version on every day, per day and key: {terms}; difference = naive - PIT"
        )
    if isinstance(a, VersionedAttributionAudit):
        return ATTRIBUTION_FORMULA
    return RATE_FORMULA


class PitTotals(BaseModel):
    """Totals over the period. ``moved`` (attribution audits) is the gross value that changes
    keys; the difference of the totals is then zero unless a filter cuts a move in half."""

    quantity: Num
    pit: Num
    naive: Num
    difference: Num
    relative: Num | None
    unmatched_quantity: Num
    moved: Num | None


class PitComponent(BaseModel):
    """One cost component: as stored (PIT) and at the current rule."""

    id: str
    label: str
    pit: Num
    naive: Num
    difference: Num
    relative: Num | None


class PitValueRow(BaseModel):
    """PIT and naive values of one value of a key dimension."""

    value: str
    pit: Num
    naive: Num
    difference: Num
    relative: Num | None


class PitKeyBreakdown(BaseModel):
    """Breakdown by one key dimension."""

    key: str
    label: str
    rows: list[PitValueRow]


class PitMonthRow(BaseModel):
    """PIT and naive values of one month."""

    month: date
    pit: Num
    naive: Num
    difference: Num


class PitDiscrepancy(BaseModel):
    """One (month, key) cell with a large distortion."""

    month: date
    key: dict[str, str]
    quantity: Num
    pit: Num
    naive: Num
    difference: Num
    relative: Num | None


class PitRate(BaseModel):
    """One rate of a version."""

    id: str
    label: str
    unit: Literal["money", "share"]
    value: Num


class VersionOut(BaseModel):
    """A version of the audited table (``valid_to`` is ``null`` while the version is open)."""

    key: dict[str, str]
    version: int
    rates: list[PitRate]
    valid_from: date
    valid_to: date | None
    is_current: bool
    bookings: Num
    quantity: Num


class PitMove(BaseModel):
    """Records of one entity under keys it no longer has."""

    entity: str
    key: dict[str, str]
    current_key: dict[str, str]
    first_day: date
    last_day: date
    bookings: Num
    quantity: Num
    value: Num


class PitResponse(BaseModel):
    """PIT audit of one audited table."""

    audit: str
    label: str
    kind: Literal["versioned_rate", "versioned_cost", "versioned_attribution"]
    value_label: str
    entity_label: str | None
    keys: list[str]
    period: PeriodOut
    data_version: str
    totals: PitTotals
    components: list[PitComponent]
    by_key: list[PitKeyBreakdown]
    monthly: list[PitMonthRow]
    top_discrepancies: list[PitDiscrepancy]
    versions: list[VersionOut]
    moves: list[PitMove]
    notices: list[NoticeOut]


def pit_maker(
    profile: str, audit: str, period: Period, filters: Mapping[str, list[str]], top: int
) -> KeyMaker:
    """Key maker of a PIT response."""
    params = {"p": profile, "a": audit, "r": period_text(period), "t": str(top)}
    if filters:
        params["f"] = encode_filters(filters)
    return KeyMaker("pit", **params)


def _default_period(ctx: Ctx) -> Period:
    span = data_span(ctx.con, ctx.catalog)
    first_year = date(span.months_end.year - 1, span.months_end.month, 1)
    return Period(max(first_year, span.first_month), span.months_end)


def run_pit(
    ctx: Ctx, audit: str, period: Period, filters: Mapping[str, list[str]]
) -> tuple[AuditResult, TimelineResult]:
    """PIT values and the version timeline on this request's connection."""
    if not ctx.catalog.profile.capabilities.scd2_audit:
        raise ApiError(422, "capability_disabled", "This profile has no SCD2 audit.")
    return (
        pit_audit(ctx.con, ctx.catalog, audit, period, filters),
        audit_timeline(ctx.con, ctx.catalog, audit, period, filters),
    )


# Every other number of the page is money; the unit of a rate comes from the profile.
NODE_UNITS = {"quantity": "days", "unmatched": "days", "bookings": "count", "relative": "share"}


def _unit(a: AuditDef, node: str) -> str:
    last = node.rsplit(".", 1)[-1]
    if ".rate." in node:
        if isinstance(a, VersionedCostAudit):
            return next(term.unit for term in a.terms if term.id == last)
        return "money"
    return NODE_UNITS.get(last, "money")


def _rel(difference: float, pit: float) -> float | None:
    """Difference relative to ``|pit|``: a loss that deepens is a negative distortion."""
    return finite(difference / abs(pit)) if pit != 0 else None


def build_pit(
    ctx: Ctx,
    res: AuditResult,
    timeline: TimelineResult,
    period: Period,
    top: int,
    keys: KeyMaker,
) -> PitResponse:
    """API form of a PIT audit."""
    cat = ctx.catalog
    a = cat.profile.audit[res.audit]
    c = res.comparison
    pit_total, naive_total = c.total_pit, c.total_naive
    totals = PitTotals(
        quantity=keys.num(float(sum(res.quantity)), "total.quantity"),
        pit=keys.num(pit_total, "total.pit"),
        naive=keys.num(naive_total, "total.naive"),
        difference=keys.num(c.total_difference, "total.difference"),
        relative=keys.opt(c.total_relative, "total.relative"),
        unmatched_quantity=keys.num(float(sum(res.unmatched_quantity)), "total.unmatched"),
        moved=keys.num(float(sum(m.value for m in res.moves)), "total.moved")
        if isinstance(a, VersionedAttributionAudit)
        else None,
    )
    components = [
        PitComponent(
            id=part.id,
            label=part.label,
            pit=keys.num(part.pit, f"component.{part.id}.pit"),
            naive=keys.num(part.naive, f"component.{part.id}.naive"),
            difference=keys.num(part.naive - part.pit, f"component.{part.id}.difference"),
            relative=keys.opt(
                _rel(part.naive - part.pit, part.pit), f"component.{part.id}.relative"
            ),
        )
        for part in res.components
    ]
    by_key = []
    for dim in res.keys:
        rows = []
        for j, (value, (pit, naive)) in enumerate(res.by(dim).items()):
            rows.append(
                PitValueRow(
                    value=value,
                    pit=keys.num(pit, f"key.{dim}.{j}.pit"),
                    naive=keys.num(naive, f"key.{dim}.{j}.naive"),
                    difference=keys.num(naive - pit, f"key.{dim}.{j}.difference"),
                    relative=keys.opt(_rel(naive - pit, pit), f"key.{dim}.{j}.relative"),
                )
            )
        by_key.append(PitKeyBreakdown(key=dim, label=cat.profile.dimensions[dim].label, rows=rows))
    months: dict[date, list[float]] = {}
    for i, cell in enumerate(res.cells):
        m = months.setdefault(cell[0], [0.0, 0.0])  # type: ignore[arg-type]
        m[0] += float(c.pit[i])
        m[1] += float(c.naive[i])
    monthly = [
        PitMonthRow(
            month=month,
            pit=keys.num(v[0], f"month.{j}.pit"),
            naive=keys.num(v[1], f"month.{j}.naive"),
            difference=keys.num(v[1] - v[0], f"month.{j}.difference"),
        )
        for j, (month, v) in enumerate(sorted(months.items()))
    ]
    discrepancies = []
    for j, i in enumerate(c.top(top)):
        i = int(i)
        cell = res.cells[i]
        discrepancies.append(
            PitDiscrepancy(
                month=cell[0],
                key=dict(zip(res.keys, (str(v) for v in cell[1:]), strict=True)),
                quantity=keys.num(float(res.quantity[i]), f"top.{j}.quantity"),
                pit=keys.num(float(c.pit[i]), f"top.{j}.pit"),
                naive=keys.num(float(c.naive[i]), f"top.{j}.naive"),
                difference=keys.num(float(c.difference[i]), f"top.{j}.difference"),
                relative=keys.opt(finite(float(c.relative[i])), f"top.{j}.relative"),
            )
        )
    versions = [
        VersionOut(
            key=dict(zip(timeline.keys, v.key, strict=True)),
            version=v.version,
            rates=[
                PitRate(
                    id=r.id,
                    label=r.label,
                    unit="share" if r.unit == "share" else "money",
                    value=keys.num(float(r.value), f"version.{j}.rate.{r.id}"),
                )
                for r in v.rates
            ],
            valid_from=v.valid_from,
            valid_to=None if v.valid_to >= OPEN_END else v.valid_to,
            is_current=v.is_current,
            bookings=keys.num(float(v.bookings), f"version.{j}.bookings"),
            quantity=keys.num(float(v.quantity), f"version.{j}.quantity"),
        )
        for j, v in enumerate(timeline.versions)
    ]
    moves = [
        PitMove(
            entity=m.entity,
            key=dict(zip(res.keys, m.key, strict=True)),
            current_key=dict(zip(res.keys, m.current_key, strict=True)),
            first_day=m.first_day,
            last_day=m.last_day,
            bookings=keys.num(float(m.records), f"move.{j}.bookings"),
            quantity=keys.num(float(m.quantity), f"move.{j}.quantity"),
            value=keys.num(float(m.value), f"move.{j}.value"),
        )
        for j, m in enumerate(res.moves)
    ]
    notices: list[Notice] = []
    if not res.cells:
        notices.append(Notice("no_data", "No rows match the period and filters."))
    if float(sum(res.unmatched_quantity)) > 0:
        notices.append(
            Notice("unmatched_quantity", "Some records have no current version to value them at.")
        )
    if isinstance(a, VersionedAttributionAudit):
        notices.append(
            Notice(
                "records_only",
                "Only booked records are re-attributed; available capacity and utilization "
                "are not.",
            )
        )
    return PitResponse(
        audit=res.audit,
        label=a.label,
        kind=a.kind,
        value_label=a.value_label,
        entity_label=a.entity_label if isinstance(a, VersionedAttributionAudit) else None,
        components=components,
        moves=moves,
        keys=list(res.keys),
        period=period_out(period),
        data_version=ctx.data_version,
        totals=totals,
        by_key=by_key,
        monthly=monthly,
        top_discrepancies=discrepancies,
        versions=versions,
        notices=[NoticeOut(code=n.code, message=n.message, context={}) for n in notices],
    )


def _audit_id(cat: Catalog, audit_id: str | None) -> str:
    if not cat.profile.capabilities.scd2_audit:
        raise ApiError(422, "capability_disabled", "This profile has no SCD2 audit.")
    aid = audit_id or next(iter(cat.profile.audit), None)
    if aid is None or aid not in cat.profile.audit:
        raise ApiError(
            422, "unknown_audit", "The profile has no such audit.", details={"audit": str(aid)}
        )
    return aid


@router.get("/audit/pit", operation_id="audit_pit", response_model=PitResponse)
def get_pit(
    ctx: CtxDep,
    audit_id: str | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
    top: Annotated[int, Query(ge=1, le=100, description="Rows of the discrepancy table.")] = 10,
) -> PitResponse:
    """PIT (truth) against naive valuation: totals, by key, by month, top discrepancies and the
    version timeline with the bookings each version priced.

    The period is half-open; by default the last twelve complete months.
    """
    aid = _audit_id(ctx.catalog, audit_id)
    if (period_from is None) != (period_to is None):
        raise ApiError(422, "invalid_period", "Give both ends of the period, or neither.")
    period = Period(period_from, period_to) if period_from and period_to else _default_period(ctx)
    flt = parse_filters(filters)
    res, timeline = run_pit(ctx, aid, period, flt)
    return build_pit(
        ctx, res, timeline, period, top, pit_maker(ctx.catalog.profile.id, aid, period, flt, top)
    )


def explain_pit(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/audit/pit`` by recomputing it."""
    try:
        aid, period, top = params["a"], parse_period(params["r"]), int(params["t"])
    except (KeyError, ValueError) as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc
    flt = decode_filters(params.get("f", ""))
    aid = _audit_id(ctx.catalog, aid)
    res, timeline = run_pit(ctx, aid, period, flt)
    keys = pit_maker(ctx.catalog.profile.id, aid, period, flt, top)
    body = build_pit(ctx, res, timeline, period, top, keys)
    values = collect_nums(body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    a = ctx.catalog.profile.audit[aid]
    queries = [("pit_vs_naive", res.query)]
    if timeline.query is not None:
        queries.append(("version_timeline", timeline.query))
    if res.moves_query is not None:
        queries.append(("moves", res.moves_query))
    source = a.actual_table if isinstance(a, VersionedCostAudit) else a.fact_table
    return Explanation(
        title=f"{a.label} audit: {node}",
        value=values[node],
        unit=_unit(a, node),
        formula=_formula(a),
        inputs=[
            ("Audit", a.label),
            ("Period", period_text(period)),
            ("Total PIT", body.totals.pit.value),
            ("Total naive", body.totals.naive.value),
        ],
        queries=queries,
        tables=[source, a.versions_table],
        notes=[
            "Versions come from daily snapshots (SCD2); the naive method joins the current "
            "version to the whole history."
        ],
    )
