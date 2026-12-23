"""``GET /audit/pit``: point-in-time against naive valuation (KB §4.4 E2, §5, page 5)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated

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
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

router = APIRouter(tags=["audit"], responses=ERROR_RESPONSES)

OPEN_END = date(9999, 12, 31)
PIT_FORMULA = (
    "PIT = Σ quantity · rate of the version valid on the booking date "
    "(booking_date >= valid_from AND booking_date < valid_to); "
    "naive = Σ quantity · rate of the current version; difference = naive - PIT"
)


class PitTotals(BaseModel):
    """Totals over the period (UAH)."""

    quantity: Num
    pit: Num
    naive: Num
    difference: Num
    relative: Num | None
    unmatched_quantity: Num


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


class VersionOut(BaseModel):
    """A version of the audited table (``valid_to`` is ``null`` while the version is open)."""

    key: dict[str, str]
    version: int
    rate: Num
    valid_from: date
    valid_to: date | None
    is_current: bool
    bookings: Num
    quantity: Num


class PitResponse(BaseModel):
    """PIT audit of one audited table."""

    audit: str
    label: str
    keys: list[str]
    period: PeriodOut
    data_version: str
    totals: PitTotals
    by_key: list[PitKeyBreakdown]
    monthly: list[PitMonthRow]
    top_discrepancies: list[PitDiscrepancy]
    versions: list[VersionOut]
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


# Every other number of the page is money.
NODE_UNITS = {"quantity": "days", "unmatched": "days", "bookings": "count", "relative": "share"}


def _rel(difference: float, pit: float) -> float | None:
    return finite(difference / pit) if pit != 0 else None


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
    )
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
            rate=keys.num(float(v.rate), f"version.{j}.rate"),
            valid_from=v.valid_from,
            valid_to=None if v.valid_to >= OPEN_END else v.valid_to,
            is_current=v.is_current,
            bookings=keys.num(float(v.bookings), f"version.{j}.bookings"),
            quantity=keys.num(float(v.quantity), f"version.{j}.quantity"),
        )
        for j, v in enumerate(timeline.versions)
    ]
    notices: list[Notice] = []
    if float(sum(res.unmatched_quantity)) > 0:
        notices.append(
            Notice("unmatched_quantity", "Some bookings have a key without a current version.")
        )
    return PitResponse(
        audit=res.audit,
        label=a.label,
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
    return Explanation(
        title=f"{a.label} audit: {node}",
        value=values[node],
        unit=NODE_UNITS.get(node.rsplit(".", 1)[-1], "money"),
        formula=PIT_FORMULA,
        inputs=[
            ("Audit", a.label),
            ("Period", period_text(period)),
            ("Total PIT", body.totals.pit.value),
            ("Total naive", body.totals.naive.value),
        ],
        queries=[("pit_vs_naive", res.query), ("version_timeline", timeline.query)],
        tables=[a.fact_table, a.versions_table],
        notes=[
            "Versions come from daily snapshots (SCD2); the naive method joins the current "
            "version to the whole history."
        ],
    )
