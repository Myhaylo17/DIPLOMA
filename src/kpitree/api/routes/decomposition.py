"""``GET /decomposition`` and ``GET /decomposition/compare`` (KB §4.2, §5)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

import numpy as np
from fastapi import APIRouter, Query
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
from kpitree.api.schemas import NoticeOut, PeriodOut, notices_out, period_out
from kpitree.metrics.bridge import (
    BridgeRequest,
    BridgeResult,
    bridge,
    shift_month,
)
from kpitree.metrics.compare import (
    METHOD_FORMULAS,
    METHOD_LABELS,
    ComparisonResult,
    compare_methods,
)
from kpitree.metrics.decomposition import DecompositionRequest, DecompositionResult, decompose
from kpitree.metrics.drivers import ENTRY_EXIT, Driver, rank_drivers
from kpitree.metrics.meta import TreeNode, data_span, factor_formula, metric_formula, metric_tree
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

router = APIRouter(tags=["decomposition"], responses=ERROR_RESPONSES)

ZeroModeParam = Annotated[
    Literal["entry_exit", "delta"],
    Query(description="LMDI zero handling: `entry_exit` (default) or `delta` (1e-10)."),
]
LMDI_FORMULA = (
    "effect_ik = L(V_i^1, V_i^0) · ln(x_ik^1 / x_ik^0), L(a, b) = (a - b) / (ln a - ln b) "
    "(Ang 2005, LMDI-I); the factor effects and the entry/exit term add up to the change"
)
TOP_SEGMENTS = 3
BRIDGE_MONTHS = 12  # range of a bridge without dates
StepModeParam = Annotated[
    Literal["mom", "yoy"],
    Query(description="Base of a month: the month before (`mom`) or a year before (`yoy`)."),
]

# ---- response models -------------------------------------------------------------------------


class TopSegment(BaseModel):
    """A segment with its effect on a step (the three largest by absolute value)."""

    segment: dict[str, str]
    effect: Num


class StepOut(BaseModel):
    """One step of the waterfall: a factor (or the entry/exit term) and its effect."""

    id: str
    label: str
    symbol: str | None
    kind: Literal["factor", "entry_exit"]
    value: Num
    share_of_change: Num | None
    formula: str
    top_segments: list[TopSegment]


class TreeValueOut(BaseModel):
    """A node of the KPI tree with its values for the two periods.

    ``base`` and ``comparison`` are set for metric nodes; ``change`` is the node's own change
    (the effect, for a factor); ``contribution`` is its signed effect on the requested metric.
    """

    id: str
    label: str
    parent: str | None
    kind: Literal["metric", "factor"]
    sign: int
    formula: str
    base: Num | None
    comparison: Num | None
    change: Num
    contribution: Num
    share_of_parent: Num | None


class SegmentRow(BaseModel):
    """Effects of one segment."""

    key: dict[str, str]
    base: Num
    comparison: Num
    change: Num
    entry_exit: Num
    effects: dict[str, Num]


class DimensionRow(BaseModel):
    """Effects summed over one value of a dimension (LMDI is additive over segments)."""

    value: str
    base: Num
    comparison: Num
    change: Num
    entry_exit: Num
    effects: dict[str, Num]


class DimensionBreakdown(BaseModel):
    """Breakdown by one dimension."""

    dimension: str
    label: str
    rows: list[DimensionRow]


class DriverValueOut(BaseModel):
    """A value of a dimension with its effect on one factor and its share of the gross movement."""

    value: str
    effect: Num
    share: Num


class DriverGroupOut(BaseModel):
    """Where a factor moved, by one dimension: rises and falls of all values, the largest values
    and the net effect of the values that are not listed (``null`` when all are)."""

    dimension: str
    label: str
    rises: Num
    falls: Num
    values: list[DriverValueOut]
    other: Num | None


class DriverOut(BaseModel):
    """A factor (or the entry/exit term) ranked by the size of its total effect.

    An accounting split of the change, not evidence of a cause. `shared`: the factor has one value
    for the whole selection, so it cannot be located and has no `groups`.
    """

    id: str
    label: str
    kind: Literal["factor", "entry_exit"]
    shared: bool
    effect: Num
    groups: list[DriverGroupOut]


class DecompositionResponse(BaseModel):
    """Waterfall, tree and segment tables of one metric between two periods."""

    profile: str
    metric_id: str
    metric_label: str
    unit: str
    zero_mode: str
    grain: str
    table: str
    data_version: str
    base: PeriodOut
    comparison: PeriodOut
    base_value: Num
    comparison_value: Num
    change: Num
    change_pct: Num | None
    residual: Num
    relative_residual: Num
    steps: list[StepOut]
    tree: list[TreeValueOut]
    segments: list[SegmentRow]
    by_dimension: list[DimensionBreakdown]
    drivers: list[DriverOut]
    notices: list[NoticeOut]


class FactorRef(BaseModel):
    """A factor column of the comparison."""

    id: str
    label: str
    symbol: str


class MethodOut(BaseModel):
    """One method's attribution of the change.

    ``elapsed_us`` is a measured timing: it differs on every call and has no explain key.
    """

    method: str
    label: str
    formula: str
    effects: dict[str, Num]
    entry_exit: Num
    residual: Num
    relative_residual: Num
    order_spread: Num
    permutations: int
    elapsed_us: float


class CompareResponse(BaseModel):
    """LMDI, Laspeyres, Paasche, Shapley and sequential substitution side by side."""

    profile: str
    metric_id: str
    metric_label: str
    data_version: str
    base: PeriodOut
    comparison: PeriodOut
    base_value: Num
    comparison_value: Num
    change: Num
    factors: list[FactorRef]
    methods: list[MethodOut]
    notices: list[NoticeOut]


class BridgeStepOut(BaseModel):
    """One month against its base month; the keys are those of ``/decomposition`` of the pair."""

    base: PeriodOut
    comparison: PeriodOut
    base_value: Num
    comparison_value: Num
    change: Num
    effects: dict[str, Num]
    entry_exit: Num
    residual: Num


class BridgeTotalsOut(BaseModel):
    """Sums over the chain: ``change`` is the last value minus the first one."""

    base_value: Num
    comparison_value: Num
    change: Num
    effects: dict[str, Num]
    entry_exit: Num
    residual: Num


class BridgeResponse(BaseModel):
    """Factor effects of a metric for every month of a range.

    ``totals`` is ``null`` for ``yoy``: the steps overlap and have no meaningful sum. ``omitted``
    lists the months without a base month in the data.
    """

    profile: str
    metric_id: str
    metric_label: str
    unit: str
    step: str
    zero_mode: str
    table: str
    data_version: str
    period: PeriodOut
    factors: list[FactorRef]
    steps: list[BridgeStepOut]
    totals: BridgeTotalsOut | None
    omitted: list[str]
    notices: list[NoticeOut]


# ---- keys ------------------------------------------------------------------------------------


def decomposition_maker(
    kind: str,
    profile: str,
    metric: str,
    periods: PeriodPair,
    filters: Mapping[str, list[str]],
    zero_mode: str | None,
) -> KeyMaker:
    """Key maker of a decomposition-like response."""
    params = {
        "p": profile,
        "m": metric,
        "b": period_text(periods.base),
        "c": period_text(periods.comparison),
    }
    if zero_mode is not None:
        params["zm"] = zero_mode
    if filters:
        params["f"] = encode_filters(filters)
    return KeyMaker(kind, **params)


def parse_params(params: Mapping[str, str]) -> tuple[str, PeriodPair, dict[str, list[str]], str]:
    try:
        metric, b, c = params["m"], params["b"], params["c"]
    except KeyError as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc
    return (
        metric,
        PeriodPair(parse_period(b), parse_period(c)),
        decode_filters(params.get("f", "")),
        params.get("zm", "entry_exit"),
    )


# ---- builders --------------------------------------------------------------------------------


def _ratio(value: float, whole: float) -> float | None:
    return finite(value / whole) if whole != 0 else None


def _subtree(catalog: Catalog, metric: str) -> list[TreeNode]:
    nodes = {n.id: n for n in metric_tree(catalog)}

    def under(n: TreeNode) -> bool:
        cur: TreeNode | None = n
        while cur is not None:
            if cur.id == metric:
                return True
            cur = nodes.get(cur.parent) if cur.parent else None
        return False

    return [n for n in nodes.values() if under(n)]


def _tree_values(
    res: DecompositionResult, catalog: Catalog, metric: str
) -> dict[str, dict[str, float | None]]:
    """``{node id: {base, comparison, change, contribution, share_of_parent}}`` of the subtree."""
    r = res.result
    total = r.total_change
    out: dict[str, dict[str, float | None]] = {
        metric: {
            "base": float(r.v0.sum()),
            "comparison": float(r.v1.sum()),
            "change": total,
            "contribution": total,
            "share_of_parent": None,
        }
    }
    for comp in r.components:
        d = comp.decomposition
        change = d.total_change
        cid = comp.metric
        if cid != metric:
            out[cid] = {
                "base": float(d.v0.sum()),
                "comparison": float(d.v1.sum()),
                "change": change,
                "contribution": comp.sign * change,
                "share_of_parent": _ratio(comp.sign * change, total),
            }
        for k, fid in enumerate(d.factors):
            effect = float(d.factor_totals[k])
            out[f"{cid}.{fid}"] = {
                "base": None,
                "comparison": None,
                "change": effect,
                "contribution": comp.sign * effect,
                "share_of_parent": _ratio(effect, change),
            }
    return out


def _seg(res: DecompositionResult, i: int) -> dict[str, str]:
    return dict(zip(res.dimensions, res.segments[i], strict=True))


def run_decomposition(
    ctx: Ctx, metric: str, periods: PeriodPair, filters: Mapping[str, list[str]], zero_mode: str
) -> DecompositionResult:
    """The decomposition service on this request's connection."""
    request = DecompositionRequest(
        metric=metric,
        base=periods.base,
        comparison=periods.comparison,
        filters=filters,
        zero_mode=zero_mode,  # type: ignore[arg-type]
    )
    return decompose(ctx.con, ctx.catalog, request)


def _driver_out(cat: Catalog, driver: Driver, keys: KeyMaker) -> DriverOut:
    is_factor = driver.id != ENTRY_EXIT
    groups = []
    for g in driver.groups:
        node = f"drv.{driver.id}.{g.dimension}"
        groups.append(
            DriverGroupOut(
                dimension=g.dimension,
                label=cat.profile.dimensions[g.dimension].label,
                rises=keys.num(g.rises, f"{node}.rises"),
                falls=keys.num(g.falls, f"{node}.falls"),
                values=[
                    DriverValueOut(
                        value=v.value,
                        effect=keys.num(v.effect, f"{node}.{j}.effect"),
                        share=keys.num(v.share, f"{node}.{j}.share"),
                    )
                    for j, v in enumerate(g.top)
                ],
                other=keys.opt(g.other, f"{node}.other"),
            )
        )
    return DriverOut(
        id=driver.id,
        label=cat.registry.factors[driver.id].label if is_factor else "Entry/Exit",
        kind="factor" if is_factor else "entry_exit",
        shared=driver.shared,
        effect=keys.num(driver.effect, f"step.{driver.id}"),
        groups=groups,
    )


def build_decomposition(
    ctx: Ctx, res: DecompositionResult, keys: KeyMaker
) -> DecompositionResponse:
    """API form of a decomposition; every number carries its key."""
    cat = ctx.catalog
    r = res.result
    reg = cat.registry
    metric = res.request.metric
    totals = r.factor_totals
    total = r.total_change
    base_total, cmp_total = float(r.v0.sum()), float(r.v1.sum())
    steps: list[StepOut] = []
    for k, fid in enumerate(r.factors):
        eff = r.effects[:, k]
        order = np.argsort(-np.abs(eff), kind="stable")[:TOP_SEGMENTS]
        steps.append(
            StepOut(
                id=fid,
                label=reg.factors[fid].label,
                symbol=reg.factors[fid].symbol,
                kind="factor",
                value=keys.num(float(totals[k]), f"step.{fid}"),
                share_of_change=keys.opt(_ratio(float(totals[k]), total), f"share.{fid}"),
                formula=factor_formula(cat, fid),
                top_segments=[
                    TopSegment(
                        segment=_seg(res, int(i)), effect=keys.num(float(eff[i]), f"top.{fid}.{j}")
                    )
                    for j, i in enumerate(order)
                    if eff[i] != 0
                ],
            )
        )
    ee = float(r.entry_exit.sum())
    steps.append(
        StepOut(
            id="entry_exit",
            label="Entry/Exit",
            symbol=None,
            kind="entry_exit",
            value=keys.num(ee, "step.entry_exit"),
            share_of_change=keys.opt(_ratio(ee, total), "share.entry_exit"),
            formula="change of segments that exist in one period only (LMDI mode entry_exit)",
            top_segments=[],
        )
    )
    values = _tree_values(res, cat, metric)
    tree = []
    for n in _subtree(cat, metric):
        v = values[n.id]
        base_v, cmp_v = v["base"], v["comparison"]
        tree.append(
            TreeValueOut(
                id=n.id,
                label=n.label,
                parent=n.parent if n.id != metric else None,
                kind="metric" if n.kind == "metric" else "factor",
                sign=n.sign,
                formula=n.formula,
                base=None if base_v is None else keys.num(base_v, f"tree.{n.id}.base"),
                comparison=None if cmp_v is None else keys.num(cmp_v, f"tree.{n.id}.comparison"),
                change=keys.num(v["change"] or 0.0, f"tree.{n.id}.change"),
                contribution=keys.num(v["contribution"] or 0.0, f"tree.{n.id}.contribution"),
                share_of_parent=keys.opt(v["share_of_parent"], f"tree.{n.id}.share"),
            )
        )
    segments = [
        SegmentRow(
            key=_seg(res, i),
            base=keys.num(float(r.v0[i]), f"seg.{i}.base"),
            comparison=keys.num(float(r.v1[i]), f"seg.{i}.comparison"),
            change=keys.num(float(r.v1[i] - r.v0[i]), f"seg.{i}.change"),
            entry_exit=keys.num(float(r.entry_exit[i]), f"seg.{i}.entry_exit"),
            effects={
                f: keys.num(float(r.effects[i, k]), f"seg.{i}.fx.{f}")
                for k, f in enumerate(r.factors)
            },
        )
        for i in range(len(res.segments))
    ]
    breakdowns = []
    for dim in res.dimensions:
        rows = []
        for j, (value, row) in enumerate(res.by_dimension(dim).items()):
            rows.append(
                DimensionRow(
                    value=value,
                    base=keys.num(row["base"], f"dim.{dim}.{j}.base"),
                    comparison=keys.num(row["comparison"], f"dim.{dim}.{j}.comparison"),
                    change=keys.num(row["comparison"] - row["base"], f"dim.{dim}.{j}.change"),
                    entry_exit=keys.num(row["entry_exit"], f"dim.{dim}.{j}.entry_exit"),
                    effects={f: keys.num(row[f], f"dim.{dim}.{j}.fx.{f}") for f in r.factors},
                )
            )
        breakdowns.append(
            DimensionBreakdown(dimension=dim, label=cat.profile.dimensions[dim].label, rows=rows)
        )
    return DecompositionResponse(
        profile=res.profile,
        metric_id=metric,
        metric_label=reg.metrics[metric].label,
        unit=reg.metrics[metric].unit,
        zero_mode=res.request.zero_mode,
        grain=res.grain,
        table=res.table,
        data_version=ctx.data_version,
        base=period_out(res.request.base),
        comparison=period_out(res.request.comparison),
        base_value=keys.num(base_total, "base"),
        comparison_value=keys.num(cmp_total, "comparison"),
        change=keys.num(total, "change"),
        change_pct=keys.opt(_ratio(total, abs(base_total)), "change_pct"),
        residual=keys.num(r.residual, "residual"),
        relative_residual=keys.num(r.relative_residual, "rel_residual"),
        steps=steps,
        tree=tree,
        segments=segments,
        by_dimension=breakdowns,
        drivers=[_driver_out(cat, d, keys) for d in rank_drivers(res, cat.shared_factors)],
        notices=notices_out(list(res.notices)),
    )


@router.get("/decomposition", operation_id="decomposition", response_model=DecompositionResponse)
def get_decomposition(
    ctx: CtxDep,
    metric_id: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
    zero_mode: ZeroModeParam = "entry_exit",
) -> DecompositionResponse:
    """LMDI decomposition of a metric between P0 `[base_from, base_to)` and P1
    `[period_from, period_to)`: waterfall steps (residual 0.00), tree nodes, segment tables and
    the ranked change drivers.

    Without dates P1 is the last complete month and P0 the month before it.
    """
    metric = check_metric(ctx.catalog, metric_id)
    periods = resolve_periods(ctx, base_from, base_to, period_from, period_to)
    flt = parse_filters(filters)
    res = run_decomposition(ctx, metric, periods, flt, zero_mode)
    keys = decomposition_maker("decomp", ctx.catalog.profile.id, metric, periods, flt, zero_mode)
    return build_decomposition(ctx, res, keys)


def run_compare(
    ctx: Ctx, metric: str, periods: PeriodPair, filters: Mapping[str, list[str]]
) -> ComparisonResult:
    """The method comparison on this request's connection."""
    request = DecompositionRequest(metric, periods.base, periods.comparison, filters)
    return compare_methods(ctx.con, ctx.catalog, request)


def build_compare(ctx: Ctx, res: ComparisonResult, keys: KeyMaker) -> CompareResponse:
    """API form of a method comparison."""
    reg = ctx.catalog.registry
    methods = []
    for row in res.rows:
        m = row.method
        methods.append(
            MethodOut(
                method=m,
                label=METHOD_LABELS[m],
                formula=METHOD_FORMULAS[m],
                effects={f: keys.num(v, f"m.{m}.fx.{f}") for f, v in row.effects.items()},
                entry_exit=keys.num(row.entry_exit, f"m.{m}.entry_exit"),
                residual=keys.num(row.residual, f"m.{m}.residual"),
                relative_residual=keys.num(row.relative_residual, f"m.{m}.rel_residual"),
                order_spread=keys.num(row.order_spread, f"m.{m}.spread"),
                permutations=row.permutations,
                elapsed_us=row.elapsed_us,
            )
        )
    metric = res.request.metric
    return CompareResponse(
        profile=res.profile,
        metric_id=metric,
        metric_label=reg.metrics[metric].label,
        data_version=ctx.data_version,
        base=period_out(res.request.base),
        comparison=period_out(res.request.comparison),
        base_value=keys.num(res.base_value, "base"),
        comparison_value=keys.num(res.comparison_value, "comparison"),
        change=keys.num(res.total_change, "change"),
        factors=[
            FactorRef(id=f, label=reg.factors[f].label, symbol=reg.factors[f].symbol)
            for f in res.factors
        ],
        methods=methods,
        notices=notices_out(list(res.notices)),
    )


@router.get(
    "/decomposition/compare", operation_id="decomposition_compare", response_model=CompareResponse
)
def get_compare(
    ctx: CtxDep,
    metric_id: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
) -> CompareResponse:
    """LMDI (both zero modes), Laspeyres, Paasche, Shapley and sequential substitution on the
    same data: effects per factor, residual and the spread over all factor orders."""
    metric = check_metric(ctx.catalog, metric_id)
    periods = resolve_periods(ctx, base_from, base_to, period_from, period_to)
    flt = parse_filters(filters)
    res = run_compare(ctx, metric, periods, flt)
    keys = decomposition_maker("compare", ctx.catalog.profile.id, metric, periods, flt, None)
    return build_compare(ctx, res, keys)


# ---- bridge ----------------------------------------------------------------------------------


def _bridge_period(ctx: Ctx, period_from: date | None, period_to: date | None) -> Period:
    """The given range, or the last :data:`BRIDGE_MONTHS` complete months that the data have."""
    if (period_from is None) != (period_to is None):
        raise ApiError(422, "invalid_period", "Give both ends of the range (from and to).")
    if period_from and period_to:
        return Period(period_from, period_to)
    span = data_span(ctx.con, ctx.catalog)
    return Period(
        max(span.first_month, shift_month(span.months_end, -BRIDGE_MONTHS)), span.months_end
    )


def bridge_maker(profile: str, req: BridgeRequest) -> KeyMaker:
    """Key maker of the totals; the steps use the keys of ``/decomposition``."""
    params = {
        "p": profile,
        "m": req.metric,
        "r": period_text(req.period),
        "s": req.step,
        "zm": req.zero_mode,
    }
    if req.filters:
        params["f"] = encode_filters(req.filters)
    return KeyMaker("bridge", **params)


def build_bridge(ctx: Ctx, res: BridgeResult) -> BridgeResponse:
    """API form of a bridge. A step carries the keys of the two-period decomposition it is, so
    Explain shows the same number as the page of that pair."""
    reg = ctx.catalog.registry
    req = res.request
    filters = {k: list(v) for k, v in req.filters.items()}
    steps = []
    for s in res.steps:
        r = s.result
        keys = decomposition_maker(
            "decomp",
            res.profile,
            req.metric,
            PeriodPair(s.base, s.comparison),
            filters,
            req.zero_mode,
        )
        totals = r.factor_totals
        steps.append(
            BridgeStepOut(
                base=period_out(s.base),
                comparison=period_out(s.comparison),
                base_value=keys.num(float(r.v0.sum()), "base"),
                comparison_value=keys.num(float(r.v1.sum()), "comparison"),
                change=keys.num(r.total_change, "change"),
                effects={
                    f: keys.num(float(totals[j]), f"step.{f}") for j, f in enumerate(r.factors)
                },
                entry_exit=keys.num(float(r.entry_exit.sum()), "step.entry_exit"),
                residual=keys.num(r.residual, "residual"),
            )
        )
    t = res.totals
    own = bridge_maker(res.profile, req)
    return BridgeResponse(
        profile=res.profile,
        metric_id=req.metric,
        metric_label=reg.metrics[req.metric].label,
        unit=reg.metrics[req.metric].unit,
        step=req.step,
        zero_mode=req.zero_mode,
        table=res.table,
        data_version=ctx.data_version,
        period=period_out(req.period),
        factors=[
            FactorRef(id=f, label=reg.factors[f].label, symbol=reg.factors[f].symbol)
            for f in res.factors
        ],
        steps=steps,
        totals=None
        if t is None
        else BridgeTotalsOut(
            base_value=own.num(t.base, "total.base"),
            comparison_value=own.num(t.comparison, "total.comparison"),
            change=own.num(t.change, "total.change"),
            effects={f: own.num(v, f"total.fx.{f}") for f, v in t.effects.items()},
            entry_exit=own.num(t.entry_exit, "total.entry_exit"),
            residual=own.num(t.residual, "total.residual"),
        ),
        omitted=[m.isoformat() for m in res.omitted],
        notices=notices_out(list(res.notices)),
    )


@router.get(
    "/decomposition/bridge", operation_id="decomposition_bridge", response_model=BridgeResponse
)
def get_bridge(
    ctx: CtxDep,
    metric_id: str | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    step: StepModeParam = "mom",
    filters: FiltersParam = None,
    zero_mode: ZeroModeParam = "entry_exit",
) -> BridgeResponse:
    """LMDI effects per month over `[period_from, period_to)` (whole months, at most 36): each
    month against the month before, or against the same month of the year before.

    Every step equals `/decomposition` of the same two months. Without dates the range is the last
    12 complete months.
    """
    req = BridgeRequest(
        metric=check_metric(ctx.catalog, metric_id),
        period=_bridge_period(ctx, period_from, period_to),
        step=step,
        filters=parse_filters(filters),
        zero_mode=zero_mode,
    )
    return build_bridge(ctx, bridge(ctx.con, ctx.catalog, req))


# ---- explain ---------------------------------------------------------------------------------


def _unit(ctx: Ctx, metric: str) -> str:
    return ctx.catalog.registry.metrics[metric].unit


def _node_unit(node: str, metric_unit: str) -> str | None:
    """Unit of a number of a decomposition or a method comparison."""
    parts = node.split(".")
    if parts[-1] in ("rel_residual", "spread"):
        return None  # relative to the scale of the data, read as a plain small number
    in_share = parts[0] in ("tree", "drv") and parts[-1] == "share"
    if node == "change_pct" or parts[0] == "share" or in_share:
        return "share"
    return metric_unit


def _bad_node() -> ApiError:
    return ApiError(404, "unknown_node", "The key does not point to a number of this response.")


def explain_decomposition(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/decomposition`` by recomputing it."""
    metric, periods, filters, zero_mode = parse_params(params)
    metric = check_metric(ctx.catalog, metric)
    res = run_decomposition(ctx, metric, periods, filters, zero_mode)
    keys = decomposition_maker(
        "decomp", ctx.catalog.profile.id, metric, periods, filters, zero_mode
    )
    body = build_decomposition(ctx, res, keys)
    lookup = collect_nums(body)
    if node not in lookup:
        raise _bad_node()
    cat = ctx.catalog
    r = res.result
    head: list[tuple[str, float | str | None]] = [
        ("Metric", cat.registry.metrics[metric].label),
        ("Base period P0", period_text(periods.base)),
        ("Comparison period P1", period_text(periods.comparison)),
        ("Base value", body.base_value.value),
        ("Comparison value", body.comparison_value.value),
        ("Change", body.change.value),
        ("Zero mode", zero_mode),
    ]
    value = lookup[node]
    title, formula, extra = _describe(res, cat, metric, node)
    notes = [n.message for n in res.notices]
    notes.append(
        f"Residual {r.residual:.2f}: the effects and the entry/exit term add up to the change."
    )
    return Explanation(
        title=title,
        value=value,
        unit=_node_unit(node, _unit(ctx, metric)),
        formula=formula,
        inputs=[*extra, *head],
        queries=[("coverage", res.queries[0]), ("segment_measures", res.queries[1])],
        tables=[res.table],
        notes=notes,
    )


def _describe(
    res: DecompositionResult, cat: Catalog, metric: str, node: str
) -> tuple[str, str, list[tuple[str, float | str | None]]]:
    """Title, formula and extra inputs of a node."""
    reg = cat.registry
    label = reg.metrics[metric].label
    parts = node.split(".")
    head = parts[0]
    if node in ("base", "comparison"):
        which = "P0" if node == "base" else "P1"
        return (
            f"{label} in {which}",
            f"{metric_formula(cat, metric)}; summed over the segments of {which}",
            [],
        )
    if node == "change":
        return (f"Change of {label}", "V(P1) - V(P0)", [])
    if node == "change_pct":
        return (f"Relative change of {label}", "(V(P1) - V(P0)) / |V(P0)|", [])
    if node in ("residual", "rel_residual"):
        return (
            "Residual of the decomposition",
            "change - Σ factor effects - Σ entry/exit; relative: |residual| / Σ(|V_i^0| + |V_i^1|)",
            [],
        )
    if head == "step" and len(parts) == 2:
        if parts[1] == "entry_exit":
            return (
                f"Entry/Exit effect on {label}",
                "V_i^1 - V_i^0 of segments that exist in one period only",
                [],
            )
        return (
            f"{reg.factors[parts[1]].label} effect on {label}",
            f"{LMDI_FORMULA}; factor: {factor_formula(cat, parts[1])}",
            [],
        )
    if head == "share":
        return (f"Share of the change of {label}", "effect / change", [])
    if head == "top":
        seg = res.segments  # index into the effects ordering
        eff = res.result.effects[:, res.result.factors.index(parts[1])]
        order = np.argsort(-np.abs(eff), kind="stable")[:TOP_SEGMENTS]
        i = int(order[int(parts[2])])
        key = dict(zip(res.dimensions, seg[i], strict=True))
        return (
            f"{reg.factors[parts[1]].label} effect of segment {_seg_text(cat, key)}",
            LMDI_FORMULA,
            [("Segment", _seg_text(cat, key))],
        )
    if head == "tree":
        field = parts[-1]
        nid = ".".join(parts[1:-1])
        name = {
            "base": "value in P0",
            "comparison": "value in P1",
            "change": "change",
            "contribution": f"contribution to the change of {label}",
            "share": "share of the parent's change",
        }[field]
        tree = {n.id: n for n in metric_tree(cat)}
        return (f"{tree[nid].label}: {name}", tree[nid].formula, [])
    if head == "seg":
        i = int(parts[1])
        key = dict(zip(res.dimensions, res.segments[i], strict=True))
        what = ".".join(parts[2:])
        if parts[2] == "fx":
            return (
                f"{reg.factors[parts[3]].label} effect of segment {_seg_text(cat, key)}",
                LMDI_FORMULA + _shared_note(cat, parts[3]),
                [("Segment", _seg_text(cat, key))],
            )
        return (
            f"Segment {_seg_text(cat, key)}: {what}",
            metric_formula(cat, metric),
            [("Segment", _seg_text(cat, key))],
        )
    if head == "dim":
        dim, j = parts[1], int(parts[2])
        value = cat.profile.dimensions[dim].value_text(list(res.by_dimension(dim))[j])
        what = ".".join(parts[3:])
        return (
            f"{cat.profile.dimensions[dim].label} {value}: {what}",
            "LMDI is additive over segments: the sum of the segment effects"
            + _shared_note(cat, parts[-1]),
            [(cat.profile.dimensions[dim].label, value)],
        )
    if head == "drv":
        return _describe_driver(res, cat, label, parts)
    raise _bad_node()


def _describe_driver(
    res: DecompositionResult, cat: Catalog, label: str, parts: list[str]
) -> tuple[str, str, list[tuple[str, float | str | None]]]:
    """Title, formula and inputs of a number of the change drivers."""
    fid, dim = parts[1], parts[2]
    factor = "Entry/Exit" if fid == ENTRY_EXIT else cat.registry.factors[fid].label
    where = cat.profile.dimensions[dim]
    group = next(
        g
        for d in rank_drivers(res, cat.shared_factors)
        if d.id == fid
        for g in d.groups
        if g.dimension == dim
    )
    additive = "E(v) = Σ of the segment effects with this value (LMDI is additive over segments)"
    reading = "Reading: an accounting split of the change, not evidence of a cause"
    gross: list[tuple[str, float | str | None]] = [
        ("Rises", group.rises),
        ("Falls", group.falls),
        ("Gross movement", group.rises - group.falls),
    ]
    if parts[3] in ("rises", "falls"):
        return (
            f"{factor} effect on {label}: {parts[3]} by {where.label}",
            f"Σ_v of the {'positive' if parts[3] == 'rises' else 'negative'} E(v); {additive}. "
            f"{reading}",
            gross,
        )
    if parts[3] == "other":
        return (
            f"{factor} effect on {label}: the values of {where.label} that are not listed",
            f"Σ of E(v) after the largest values; {additive}. {reading}",
            [("Values not listed", str(len(group.values) - len(group.top))), *gross],
        )
    item = group.top[int(parts[3])]
    text = where.value_text(item.value)
    inputs: list[tuple[str, float | str | None]] = [
        (where.label, text),
        ("Effect", item.effect),
        *gross,
    ]
    if parts[4] == "share":
        return (
            f"{factor} effect, {where.label} {text}: share of the gross movement",
            f"|E(v)| / Σ_v |E(v)|; {additive}. {reading}",
            inputs,
        )
    return (
        f"{factor} effect on {label}: {where.label} {text}",
        f"{additive}. {reading}",
        inputs,
    )


def _shared_note(cat: Catalog, factor: str) -> str:
    """What a segment's part of a factor with one value for the whole selection means (A-053)."""
    if factor not in cat.shared_factors:
        return ""
    return (
        ". This factor has one value for the whole selection: the part of a segment follows its "
        "size and does not show where the factor changed"
    )


def _seg_text(cat: Catalog, key: Mapping[str, str]) -> str:
    dims = cat.profile.dimensions
    return " · ".join(f"{dims[d].label} {dims[d].value_text(v)}" for d, v in key.items())


def explain_compare(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/decomposition/compare`` by recomputing it."""
    metric, periods, filters, _ = parse_params(params)
    metric = check_metric(ctx.catalog, metric)
    res = run_compare(ctx, metric, periods, filters)
    keys = decomposition_maker("compare", ctx.catalog.profile.id, metric, periods, filters, None)
    body = build_compare(ctx, res, keys)
    values = collect_nums(body)
    if node not in values:
        raise _bad_node()
    parts = node.split(".")
    label = ctx.catalog.registry.metrics[metric].label
    formula = f"{metric_formula(ctx.catalog, metric)}; V(P1) - V(P0)"
    title = f"{label}: {node}"
    if parts[0] == "m":
        method = parts[1]
        formula = METHOD_FORMULAS[method]  # type: ignore[index]
        title = f"{METHOD_LABELS[method]}: {'.'.join(parts[2:])}"  # type: ignore[index]
    return Explanation(
        title=title,
        value=values[node],
        unit=_node_unit(node, _unit(ctx, metric)),
        formula=formula,
        inputs=[
            ("Base period P0", period_text(periods.base)),
            ("Comparison period P1", period_text(periods.comparison)),
            ("Change", body.change.value),
        ],
        queries=[("coverage", res.queries[0]), ("segment_measures", res.queries[1])],
        tables=[res.table],
        notes=[
            "Every method gets the same factor matrices; the order spread is measured over all "
            "factor orders (24 for four factors) and relative to the scale Σ(|V_i^0| + |V_i^1|).",
            *(n.message for n in res.notices),
        ],
    )


def explain_bridge(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a total of ``/decomposition/bridge`` by computing the chain again."""
    step, zero_mode = params.get("s", ""), params.get("zm", "")
    if "m" not in params or "r" not in params or step != "mom":
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    if zero_mode not in ("entry_exit", "delta"):
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    req = BridgeRequest(
        metric=check_metric(ctx.catalog, params["m"]),
        period=parse_period(params["r"]),
        step="mom",
        filters=decode_filters(params.get("f", "")),
        zero_mode="delta" if zero_mode == "delta" else "entry_exit",
    )
    res = bridge(ctx.con, ctx.catalog, req)
    totals = build_bridge(ctx, res).totals
    lookup = collect_nums(totals) if totals else {}
    if node not in lookup or totals is None:
        raise _bad_node()
    reg = ctx.catalog.registry
    label = reg.metrics[req.metric].label
    first, last = res.steps[0].base, res.steps[-1].comparison
    name = node.removeprefix("total.")
    if name in ("base", "comparison"):
        which = first if name == "base" else last
        title = f"{label} in {period_text(which)}"
        formula = metric_formula(ctx.catalog, req.metric)
    elif name == "change":
        title, formula = f"Change of {label} over the chain", "V(last month) - V(first month)"
    elif name == "residual":
        title = "Residual of the chain"
        formula = "V(last) - V(first) - Σ_t Σ factor effects(t) - Σ_t entry/exit(t)"
    elif name == "entry_exit":
        title, formula = (
            f"Entry/Exit effect on {label}, summed over the months",
            "Σ_t entry/exit(t)",
        )
    else:
        fid = name.removeprefix("fx.")
        title = f"{reg.factors[fid].label} effect on {label}, summed over the months"
        formula = f"Σ_t effect(t), one decomposition per month t: {LMDI_FORMULA}"
    return Explanation(
        title=title,
        value=lookup[node],
        unit=_unit(ctx, req.metric),
        formula=formula,
        inputs=[
            ("Metric", label),
            ("First month", period_text(first)),
            ("Last month", period_text(last)),
            ("Months compared", float(len(res.steps))),
            ("First value", totals.base_value.value),
            ("Last value", totals.comparison_value.value),
            ("Zero mode", req.zero_mode),
        ],
        queries=[("coverage", res.queries[0]), ("monthly_segments", res.queries[1])],
        tables=[res.table],
        notes=[
            *(n.message for n in res.notices),
            "A chained effect follows the path through every month. A two-period decomposition of "
            "the first and the last month splits the same change differently.",
        ],
    )
