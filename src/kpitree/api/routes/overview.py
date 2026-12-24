"""``GET /overview``: KPI cards, weekly curve, utilisation-vs-margin matrix, headline (KB §5)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from kpitree.api.context import (
    Ctx,
    CtxDep,
    FiltersParam,
    PeriodPair,
    check_metric,
    parse_filters,
    resolve_periods,
)
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums
from kpitree.api.routes.decomposition import decomposition_maker, parse_params
from kpitree.api.schemas import NoticeOut, PeriodOut, notices_out, period_out
from kpitree.metrics.models import Catalog, split_term
from kpitree.metrics.overview import OverviewResult, overview, week_start

router = APIRouter(tags=["overview"], responses=ERROR_RESPONSES)


class SparkPoint(BaseModel):
    """A point of a KPI sparkline (comparison period)."""

    date: date
    value: Num | None


class KpiOut(BaseModel):
    """A KPI card: values in P0 and P1, the change and the sparkline."""

    id: str
    label: str
    unit: str
    higher_is_better: bool
    base: Num | None
    comparison: Num | None
    change: Num | None
    change_pct: Num | None
    sparkline: list[SparkPoint]


class WeekOut(BaseModel):
    """A week of the P0 vs P1 curve; ``*_days`` are the days of the week inside each period."""

    index: int
    base_start: date
    comparison_start: date
    base: Num | None
    comparison: Num | None
    base_days: int
    comparison_days: int


class MatrixPointOut(BaseModel):
    """A segment: x and y KPI, bubble size, share of the total size and quadrant."""

    segment: dict[str, str]
    x: Num | None
    y: Num | None
    size: Num
    size_share: Num
    quadrant: str | None


class MatrixOut(BaseModel):
    """Bubble matrix; quadrants split at the median of each axis over the segments."""

    x_kpi: str
    y_kpi: str
    size_kpi: str
    x_threshold: Num | None
    y_threshold: Num | None
    points: list[MatrixPointOut]


class TopDropOut(BaseModel):
    """Largest drop: the segment, its main factor and the filters that open it in the tree."""

    segment: dict[str, str]
    change: Num
    factor: str
    factor_label: str
    factor_effect: Num
    filters: dict[str, list[str]]


class HeadlineOut(BaseModel):
    """Automatic conclusion (a template over the decomposition, no LLM)."""

    metric_id: str
    text: str
    direction: Literal["up", "down", "flat"]
    change: Num
    change_pct: Num | None
    top_drop: TopDropOut | None


class OverviewResponse(BaseModel):
    """The Overview page."""

    profile: str
    metric_id: str
    metric_label: str
    data_version: str
    base: PeriodOut
    comparison: PeriodOut
    headline: HeadlineOut
    kpis: list[KpiOut]
    weekly: list[WeekOut]
    matrix: MatrixOut | None
    notices: list[NoticeOut]


def _segment_text(catalog: Catalog, dims: tuple[str, ...], segment: tuple[str, ...]) -> str:
    dimensions = catalog.profile.dimensions
    return " · ".join(
        f"{dimensions[d].label} {dimensions[d].value_text(v)}"
        for d, v in zip(dims, segment, strict=True)
    )


def _factor_label(catalog: Catalog, factor: str) -> str:
    return "Entry/Exit" if factor == "entry_exit" else catalog.registry.factors[factor].label


def _cause_label(catalog: Catalog, factor: str) -> str:
    """Name of the main part of a segment's drop. A shared factor is named as what it is: its
    effect in a segment comes from the whole selection, not from the segment (A-053)."""
    label = _factor_label(catalog, factor)
    return f"{label} of the whole selection" if factor in catalog.shared_factors else label


def _headline_text(catalog: Catalog, res: OverviewResult, direction: str) -> str:
    label = catalog.registry.metrics[res.metric].label
    if direction == "flat":
        text = f"{label} did not change against the previous period."
    elif res.headline_pct is None:
        verb = "rose" if direction == "up" else "fell"
        text = (
            f"{label} {verb} by {abs(res.headline_change):,.0f} against the previous period "
            "(it was 0 before)."
        )
    else:
        verb = "rose" if direction == "up" else "fell"
        text = (
            f"{label} {verb} by {abs(res.headline_pct) * 100:.1f} % "
            f"({res.headline_change:+,.0f}) against the previous period."
        )
    d = res.top_drop
    if d is not None:
        factor = _cause_label(catalog, d.factor)
        seg = _segment_text(catalog, res.dimensions, d.segment)
        text += (
            f" Largest drop: {seg} ({d.change:+,.0f}), mostly {factor} ({d.factor_effect:+,.0f})."
        )
    return text


def build_overview(ctx: Ctx, res: OverviewResult, keys: KeyMaker) -> OverviewResponse:
    """API form of the overview; every number carries its key."""
    cat = ctx.catalog
    reg = cat.registry
    cards = []
    for c in res.kpis:
        k = c.kpi.id
        cards.append(
            KpiOut(
                id=k,
                label=c.kpi.label,
                unit=c.kpi.unit,
                higher_is_better=c.kpi.higher_is_better,
                base=keys.opt(c.base, f"kpi.{k}.base"),
                comparison=keys.opt(c.comparison, f"kpi.{k}.comparison"),
                change=keys.opt(c.change, f"kpi.{k}.change"),
                change_pct=keys.opt(c.change_pct, f"kpi.{k}.change_pct"),
                sparkline=[
                    SparkPoint(date=d, value=keys.opt(v, f"spark.{k}.{i}"))
                    for i, (d, v) in enumerate(c.sparkline)
                ],
            )
        )
    weekly = [
        WeekOut(
            index=w.index,
            base_start=week_start(res.base, w.index),
            comparison_start=week_start(res.comparison, w.index),
            base=keys.opt(w.base, f"week.{w.index}.base"),
            comparison=keys.opt(w.comparison, f"week.{w.index}.comparison"),
            base_days=w.base_days,
            comparison_days=w.comparison_days,
        )
        for w in res.weekly
    ]
    ov = cat.profile.overview
    matrix = None
    if ov is not None and ov.matrix is not None:
        tx, ty = res.thresholds if res.thresholds is not None else (None, None)
        matrix = MatrixOut(
            x_kpi=ov.matrix.x,
            y_kpi=ov.matrix.y,
            size_kpi=ov.matrix.size,
            x_threshold=keys.opt(tx, "threshold.x"),
            y_threshold=keys.opt(ty, "threshold.y"),
            points=[
                MatrixPointOut(
                    segment=dict(zip(res.dimensions, p.segment, strict=True)),
                    x=keys.opt(p.x, f"matrix.{i}.x"),
                    y=keys.opt(p.y, f"matrix.{i}.y"),
                    size=keys.num(p.size, f"matrix.{i}.size"),
                    size_share=keys.num(p.size_share, f"matrix.{i}.share"),
                    quadrant=p.quadrant,
                )
                for i, p in enumerate(res.matrix)
            ],
        )
    pct = res.headline_pct
    direction: Literal["up", "down", "flat"] = (
        "flat" if res.headline_change == 0 else "up" if res.headline_change > 0 else "down"
    )
    top = res.top_drop
    top_out = None
    if top is not None:
        seg = dict(zip(res.dimensions, top.segment, strict=True))
        top_out = TopDropOut(
            segment=seg,
            change=keys.num(top.change, "headline.top_change"),
            factor=top.factor,
            factor_label=_cause_label(cat, top.factor),
            factor_effect=keys.num(top.factor_effect, "headline.top_effect"),
            filters={d: [v] for d, v in seg.items()},
        )
    return OverviewResponse(
        profile=res.profile,
        metric_id=res.metric,
        metric_label=reg.metrics[res.metric].label,
        data_version=ctx.data_version,
        base=period_out(res.base),
        comparison=period_out(res.comparison),
        headline=HeadlineOut(
            metric_id=res.metric,
            text=_headline_text(cat, res, direction),
            direction=direction,
            change=keys.num(res.headline_change, "headline.change"),
            change_pct=keys.opt(pct, "headline.pct"),
            top_drop=top_out,
        ),
        kpis=cards,
        weekly=weekly,
        matrix=matrix,
        notices=notices_out(list(res.decomposition.notices)),
    )


def run_overview(
    ctx: Ctx, metric: str, periods: PeriodPair, filters: Mapping[str, list[str]]
) -> OverviewResult:
    """The overview service on this request's connection."""
    if ctx.catalog.profile.overview is None:
        raise ApiError(422, "capability_disabled", "This profile has no overview.")
    return overview(ctx.con, ctx.catalog, metric, periods.base, periods.comparison, filters)


@router.get("/overview", operation_id="overview", response_model=OverviewResponse)
def get_overview(
    ctx: CtxDep,
    metric_id: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
) -> OverviewResponse:
    """KPI cards with sparklines, the weekly P0 vs P1 curve of `metric_id`, the utilisation vs
    margin matrix and an automatic headline with a link to the largest drop."""
    metric = check_metric(ctx.catalog, metric_id)
    periods = resolve_periods(ctx, base_from, base_to, period_from, period_to)
    flt = parse_filters(filters)
    res = run_overview(ctx, metric, periods, flt)
    keys = decomposition_maker("overview", ctx.catalog.profile.id, metric, periods, flt, None)
    return build_overview(ctx, res, keys)


def explain_overview(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/overview`` by recomputing it."""
    metric, periods, flt, _ = parse_params(params)
    metric = check_metric(ctx.catalog, metric)
    res = run_overview(ctx, metric, periods, flt)
    keys = decomposition_maker("overview", ctx.catalog.profile.id, metric, periods, flt, None)
    body = build_overview(ctx, res, keys)
    values = collect_nums(body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    cat = ctx.catalog
    ov = cat.profile.overview
    assert ov is not None
    parts = node.split(".")
    unit: str | None = None
    formula = ""
    title = f"Overview: {node}"
    if parts[0] in ("kpi", "spark"):
        kpi = next(k for k in ov.kpis if k.id == parts[1])
        unit = kpi.unit
        name = cat.registry.measure_name
        num = " ".join(
            ("- " if split_term(t)[0] < 0 else "+ ") + f"Σ {name(split_term(t)[1])}"
            for t in kpi.numerator
        ).lstrip("+ ")
        formula = f"{kpi.id} = {num}"
        if kpi.denominator:
            den = " + ".join(f"Σ {name(split_term(t)[1])}" for t in kpi.denominator)
            formula = f"{kpi.id} = ({num}) / ({den})"
        title = f"{kpi.label}: " + (
            "value of a day in P1" if parts[0] == "spark" else parts[2].replace("_", " ")
        )
        if parts[0] == "kpi" and parts[2] == "change_pct":
            unit, formula = "share", "(P1 - P0) / |P0|; " + formula
        elif parts[0] == "kpi" and parts[2] == "change" and unit == "share":
            unit = "points"
    elif parts[0] == "week":
        unit = cat.registry.metrics[metric].unit
        formula = f"Σ over the days of week {parts[1]} (7 days from the period start) of {metric}"
        title = f"{cat.registry.metrics[metric].label} in week {parts[1]}: {parts[2]}"
    elif parts[0] in ("matrix", "threshold"):
        formula = (
            "x and y are KPIs of the segment in P1; size share = size / Σ size; a quadrant is "
            "high on an axis at or above the median of the segments (A-026)"
        )
        title = f"Matrix: {node}"
        assert ov.matrix is not None
        axes = {"x": ov.matrix.x, "y": ov.matrix.y, "size": ov.matrix.size}
        units = {k.id: k.unit for k in ov.kpis}
        unit = "share" if parts[-1] == "share" else units[axes[parts[-1]]]
    else:
        formula = "Change of the metric between P0 and P1 and its largest segment drop (LMDI)"
        unit = "share" if node.endswith("pct") else cat.registry.metrics[metric].unit
        title = f"Headline: {node}"
    dec = res.decomposition
    tables = {dec.table}
    if cat.profile.source.daily is not None:
        tables.add(cat.profile.source.daily.table)
    return Explanation(
        title=title,
        value=values[node],
        unit=unit,
        formula=formula,
        inputs=[
            ("Metric", metric),
            ("P0", f"{periods.base.start}..{periods.base.end}"),
            ("P1", f"{periods.comparison.start}..{periods.comparison.end}"),
        ],
        queries=list(res.queries),
        tables=sorted(tables),
        notes=[n.message for n in dec.notices],
    )
