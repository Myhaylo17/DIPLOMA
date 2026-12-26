"""``GET /decomposition/concentration``: where a change sits (ADR-0022 F3)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal, TypedDict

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
from kpitree.api.keys import KeyMaker, Num, collect_nums, period_text
from kpitree.api.routes.decomposition import (
    LMDI_FORMULA,
    ZeroModeParam,
    decomposition_maker,
    parse_params,
)
from kpitree.api.schemas import NoticeOut, PeriodOut, notices_out, period_out
from kpitree.common.errors import RequestError
from kpitree.metrics.concentration import ConcentrationResult, Scope, analyse, resolve_dims
from kpitree.metrics.decomposition import DecompositionRequest
from kpitree.metrics.meta import factor_formula, metric_formula
from kpitree.metrics.models import Catalog
from kpitree.metrics.shared_breakdown import Change, SharedBreakdown

router = APIRouter(tags=["decomposition"], responses=ERROR_RESPONSES)


class ConcentrationNodeOut(BaseModel):
    """A node of the hierarchy. `base` and `comparison` are those of the segments under it, so
    every factor repeats the totals; `effect` and `share` add up to the parent's. A factor with one
    value for the whole selection (`FactorOut.shared`) has no nodes below it."""

    id: str
    parent: str | None
    level: Literal["total", "factor", "entry_exit", "dimension"]
    factor: str | None
    dimension: str | None
    label: str
    path: dict[str, str]  # dimension id -> value, for the page's filters
    base: Num
    comparison: Num
    effect: Num
    share: Num | None  # of the gross movement; None when nothing moved
    size: Num


class ConcentratedSegmentOut(BaseModel):
    """One of the K segments with the largest absolute effect."""

    key: dict[str, str]
    effect: Num
    share: Num
    size_share: Num


class ConcentrationScopeOut(BaseModel):
    """Concentration of the total change or of one factor over the segments."""

    id: str  # "total" or a factor id
    label: str
    # shared_factor: one value for the whole selection, so it has no place (no indices, no top)
    verdict: Literal["localized", "systemic", "no_change", "too_few_segments", "shared_factor"]
    effect: Num
    gross: Num
    hhi: Num | None
    hhi_floor: Num | None
    effective: Num | None
    top_count: Num
    top_share: Num | None
    top_size_share: Num | None
    excess: Num | None
    top: list[ConcentratedSegmentOut]


class SharedBreakdownRowOut(BaseModel):
    """The measure of one value of the dimension; a value missing in a period counts as 0."""

    value: str
    label: str
    p0: Num
    p1: Num
    delta: Num
    delta_pct: Num | None  # fraction of p0; None when p0 is 0


class SharedBreakdownTotalOut(BaseModel):
    """The measure of the whole selection: the sum of the rows."""

    p0: Num
    p1: Num
    delta: Num
    delta_pct: Num | None


class SharedBreakdownOut(BaseModel):
    """A measure that shared factors use, per value of one dimension (A-053). It shows where the
    measure changed; it does not split the effect of the factor."""

    measure: str
    measure_label: str
    unit: str
    factors: list[str]  # ids of the shared factors that use the measure
    dimension: str
    dimension_label: str
    rows: list[SharedBreakdownRowOut]  # largest absolute change first
    total: SharedBreakdownTotalOut


class ConcentrationResponse(BaseModel):
    """Where the change of a metric sits."""

    profile: str
    data_version: str
    metric_id: str
    metric_label: str
    unit: str
    zero_mode: str
    table: str
    base: PeriodOut
    comparison: PeriodOut
    dims: list[str]
    change: Num
    residual: Num
    segments: Num
    not_drawn: Num
    scopes: list[ConcentrationScopeOut]  # total first, then factors in metric order
    nodes: list[ConcentrationNodeOut]  # parents before children
    shared_factor_breakdown: list[SharedBreakdownOut]  # empty when no factor is shared
    notices: list[NoticeOut]


SHARES = frozenset({"share", "top_share", "top_size_share", "size_share", "delta_pct"})
COUNTS = frozenset({"segments", "not_drawn", "top_count"})
PLAIN = frozenset({"hhi", "hhi_floor", "effective"})
SHARED_NOTE = (
    "The measure per value, next to the effect of a factor that has one value for the whole "
    "selection. It is not a split of that effect."
)
SCOPE_FORMULAS = {
    "effect": "Σ E_i over the segments of the selection",
    "gross": "Σ |E_i|; effects within the rounding of stored money (1e-7 of the scale) are 0",
    "hhi": "HHI = Σ s_i², s_i = |E_i| / Σ |E_i|; between 1/n (even) and 1 (one segment)",
    "hhi_floor": "1 / n: the index of a perfectly even change",
    "effective": "1 / HHI: the number of equally large segments that would give the same index",
    "top_count": "K = min(ceil(n / 5), segments that moved): the top fifth of the segments",
    "top_share": "Σ |E_i| of the K largest segments / Σ |E_i|",
    "top_size_share": "Σ w_i of the same K segments / Σ w_i, w_i = Σ_c (|V0_c,i| + |V1_c,i|)",
    "excess": "top share - size share of the top: how much more than its size the top carries",
}


def concentration_maker(
    profile: str,
    metric: str,
    periods: PeriodPair,
    filters: Mapping[str, list[str]],
    zero_mode: str,
    dims: tuple[str, ...],
) -> KeyMaker:
    """Key maker of a concentration: the keys of a decomposition plus the order of the levels."""
    base = decomposition_maker("conc", profile, metric, periods, filters, zero_mode)
    return KeyMaker("conc", **base.params, d=",".join(dims))


def _dims(ctx: Ctx, dims: list[str] | None, code: str) -> tuple[str, ...]:
    """The order of the levels; a bad one is ``invalid_dims`` in a request, a bad key in Explain."""
    try:
        return resolve_dims(ctx.catalog, dims)
    except RequestError as exc:
        if code == "invalid_explain_key":
            raise ApiError(422, code, "The explain key is not valid.") from exc
        raise ApiError(
            422,
            code,
            "dims must name every segment dimension of the profile once.",
            details={"expected": exc.context["expected"]},
        ) from exc


def _scope_out(scope: Scope, keys: KeyMaker) -> ConcentrationScopeOut:
    c = scope.concentration
    node = f"scope.{scope.id}"
    return ConcentrationScopeOut(
        id=scope.id,
        label=scope.label,
        verdict=c.verdict,
        effect=keys.num(scope.effect, f"{node}.effect"),
        gross=keys.num(c.gross, f"{node}.gross"),
        hhi=keys.opt(c.hhi, f"{node}.hhi"),
        hhi_floor=keys.opt(c.hhi_floor, f"{node}.hhi_floor"),
        effective=keys.opt(c.effective, f"{node}.effective"),
        top_count=keys.num(scope.top_count, f"{node}.top_count"),
        top_share=keys.opt(c.top_share, f"{node}.top_share"),
        top_size_share=keys.opt(c.top_size_share, f"{node}.top_size_share"),
        excess=keys.opt(c.excess, f"{node}.excess"),
        top=[
            ConcentratedSegmentOut(
                key=t.key,
                effect=keys.num(t.effect, f"{node}.top.{j}.effect"),
                share=keys.num(t.share, f"{node}.top.{j}.share"),
                size_share=keys.num(t.size_share, f"{node}.top.{j}.size_share"),
            )
            for j, t in enumerate(scope.top)
        ],
    )


class _ChangeNums(TypedDict):
    p0: Num
    p1: Num
    delta: Num
    delta_pct: Num | None


def _changes(change: Change, keys: KeyMaker, node: str) -> _ChangeNums:
    """The four numbers of a row or of the total."""
    return {
        "p0": keys.num(float(change.p0), f"{node}.p0"),
        "p1": keys.num(float(change.p1), f"{node}.p1"),
        "delta": keys.num(float(change.delta), f"{node}.delta"),
        "delta_pct": None
        if change.delta_pct is None
        else keys.num(float(change.delta_pct), f"{node}.delta_pct"),
    }


def _shared_out(catalog: Catalog, b: SharedBreakdown, keys: KeyMaker) -> SharedBreakdownOut:
    measure = catalog.registry.measures[b.measure]
    node = f"shared.{b.measure}"
    return SharedBreakdownOut(
        measure=b.measure,
        measure_label=measure.label,
        unit=measure.unit,
        factors=list(b.factors),
        dimension=b.dimension,
        dimension_label=catalog.profile.dimensions[b.dimension].label,
        rows=[
            SharedBreakdownRowOut(
                value=r.value, label=r.label, **_changes(r.change, keys, f"{node}.{i}")
            )
            for i, r in enumerate(b.rows)
        ],
        total=SharedBreakdownTotalOut(**_changes(b.total, keys, f"{node}.total")),
    )


def build_concentration(
    ctx: Ctx, res: ConcentrationResult, keys: KeyMaker
) -> ConcentrationResponse:
    """API form of a concentration; every number carries its key."""
    d = res.decomposition
    metric = d.request.metric
    meta = ctx.catalog.registry.metrics[metric]
    nodes = [
        ConcentrationNodeOut(
            id=n.id,
            parent=n.parent,
            level=n.level,
            factor=n.factor,
            dimension=n.dimension,
            label=n.label,
            path=n.path,
            base=keys.num(n.base, f"node.{n.id}.base"),
            comparison=keys.num(n.comparison, f"node.{n.id}.comparison"),
            effect=keys.num(n.effect, f"node.{n.id}.effect"),
            share=keys.opt(n.share, f"node.{n.id}.share"),
            size=keys.num(n.size, f"node.{n.id}.size"),
        )
        for n in res.nodes
    ]
    return ConcentrationResponse(
        profile=d.profile,
        data_version=ctx.data_version,
        metric_id=metric,
        metric_label=meta.label,
        unit=meta.unit,
        zero_mode=d.request.zero_mode,
        table=d.table,
        base=period_out(d.request.base),
        comparison=period_out(d.request.comparison),
        dims=list(res.dims),
        change=keys.num(res.change, "change"),
        residual=keys.num(res.residual, "residual"),
        segments=keys.num(res.segments, "segments"),
        not_drawn=keys.num(res.not_drawn, "not_drawn"),
        scopes=[_scope_out(s, keys) for s in res.scopes],
        nodes=nodes,
        shared_factor_breakdown=[_shared_out(ctx.catalog, b, keys) for b in res.shared],
        notices=notices_out(list(res.notices)),
    )


def run_concentration(
    ctx: Ctx,
    metric: str,
    periods: PeriodPair,
    filters: Mapping[str, list[str]],
    zero_mode: str,
    dims: tuple[str, ...],
) -> ConcentrationResult:
    """The concentration service on this request's connection."""
    request = DecompositionRequest(
        metric=metric,
        base=periods.base,
        comparison=periods.comparison,
        filters=filters,
        zero_mode=zero_mode,  # type: ignore[arg-type]
    )
    return analyse(ctx.con, ctx.catalog, request, dims)


@router.get(
    "/decomposition/concentration",
    operation_id="decomposition_concentration",
    response_model=ConcentrationResponse,
)
def get_concentration(
    ctx: CtxDep,
    metric_id: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
    zero_mode: ZeroModeParam = "entry_exit",
    dims: Annotated[
        list[str] | None,
        Query(description="Order of the segment dimensions in the hierarchy; repeat per level."),
    ] = None,
) -> ConcentrationResponse:
    """Total → factor → dimensions of a decomposition, and whether the change is localized in a few
    segments or systemic (Herfindahl index and share of the top fifth against their size).
    """
    metric = check_metric(ctx.catalog, metric_id)
    order = _dims(ctx, dims, "invalid_dims")
    periods = resolve_periods(ctx, base_from, base_to, period_from, period_to)
    flt = parse_filters(filters)
    res = run_concentration(ctx, metric, periods, flt, zero_mode, order)
    keys = concentration_maker(ctx.catalog.profile.id, metric, periods, flt, zero_mode, order)
    return build_concentration(ctx, res, keys)


# ---- explain ---------------------------------------------------------------------------------


def _unit(node: str, catalog: Catalog, metric: str) -> str | None:
    """Unit of a number of a concentration."""
    parts = node.split(".")
    field = parts[-1]
    if field in SHARES:
        return "share"
    if field in COUNTS:
        return "count"
    if field in PLAIN:
        return None
    if parts[0] == "shared":
        return catalog.registry.measures[parts[1]].unit
    return "points" if field == "excess" else catalog.registry.metrics[metric].unit


Description = tuple[str, str, list[tuple[str, float | str | None]]]


def _describe_shared(res: ConcentrationResult, catalog: Catalog, node: str) -> Description:
    """Title, formula and inputs of ``shared.<measure>.<row or total>.<number>``."""
    _, measure, position, field = node.split(".")
    b = next(x for x in res.shared if x.measure == measure)
    dimension = catalog.profile.dimensions[b.dimension]
    if position == "total":
        change, where, scope = b.total, "whole selection", "of the selection"
    else:
        row = b.rows[int(position)]
        change, where = row.change, f"{dimension.label} {dimension.value_text(row.value)}"
        scope = f"of {where}"
    what, formula = {
        "p0": ("value in P0", "{m}(P0)"),
        "p1": ("value in P1", "{m}(P1)"),
        "delta": ("change", "{m}(P1) - {m}(P0)"),
        "delta_pct": ("relative change", "({m}(P1) - {m}(P0)) / {m}(P0)"),
    }[field]
    total = f"Σ {catalog.registry.measure_name(measure)}"
    label = catalog.registry.measures[measure].label
    return (
        f"{label}, {where}: {what}",
        f"{formula.format(m=total)}, summed over the segments {scope}",
        [
            ("Measure", label),
            ("Value in P0", float(change.p0)),
            ("Value in P1", float(change.p1)),
            *(("Used by", factor_formula(catalog, f)) for f in b.factors),
        ],
    )


def _describe(res: ConcentrationResult, ctx: Ctx, node: str) -> Description:
    """Title, formula and extra inputs of a node of the response."""
    cat = ctx.catalog
    metric = res.decomposition.request.metric
    label = cat.registry.metrics[metric].label
    if node == "change":
        return f"Change of {label}", "V(P1) - V(P0)", []
    if node == "residual":
        return (
            "Residual of the decomposition",
            "change - Σ factor effects - Σ entry/exit",
            [],
        )
    if node == "segments":
        return (
            "Segments of the selection",
            "segments with a value in at least one of the two periods",
            [],
        )
    if node == "not_drawn":
        return (
            "Segments not drawn",
            "segments of the selection with size 0 (no value in the base period): no area to draw",
            [],
        )
    parts = node.split(".")
    if parts[0] == "shared":
        return _describe_shared(res, cat, node)
    if parts[0] == "scope":
        scope = next(s for s in res.scopes if s.id == parts[1])
        scope_name = "the total change" if scope.id == "total" else f"the {scope.label} effect"
        if parts[2] == "top":
            top = scope.top[int(parts[3])]
            seg = " · ".join(
                f"{cat.profile.dimensions[k].label} {cat.profile.dimensions[k].value_text(v)}"
                for k, v in top.key.items()
            )
            what = {
                "effect": "effect E_i",
                "share": "share of the gross movement |E_i| / Σ |E_i|",
                "size_share": "share of the size w_i / Σ w_i",
            }[parts[4]]
            return (
                f"Concentration of {scope_name}, segment {seg}: {what}",
                f"{LMDI_FORMULA if scope.id != 'total' else 'V_i(P1) - V_i(P0)'}; "
                "an accounting split of the change, not evidence of a cause",
                [("Segment", seg)],
            )
        formula = SCOPE_FORMULAS[parts[2]]
        c = scope.concentration
        return (
            f"Concentration of {scope_name}: {parts[2].replace('_', ' ')}",
            f"{formula}. Verdict: {c.verdict}",
            [("Verdict", c.verdict), ("Segments", float(res.segments))],
        )
    view = next(n for n in res.nodes if n.id == ".".join(parts[1:-1]))
    what = {
        "base": "value in P0 of the segments under it",
        "comparison": "value in P1 of the segments under it",
        "effect": "effect",
        "share": "share of the gross movement",
        "size": "size",
    }[parts[-1]]
    formula = {
        "base": "Σ V_i(P0) over the segments under the node",
        "comparison": "Σ V_i(P1) over the segments under the node",
        "effect": "Σ of the leaf effects; a leaf is the effect of one factor in one segment "
        f"({LMDI_FORMULA})",
        "share": "Σ |E| of the leaves under the node / Σ |E| of all leaves",
        "size": "Σ_c |V0_c| over the components of the metric and the segments under the node",
    }[parts[-1]]
    where = ", ".join(
        f"{cat.profile.dimensions[k].label} {cat.profile.dimensions[k].value_text(v)}"
        for k, v in view.path.items()
    )
    inputs: list[tuple[str, float | str | None]] = [("Node", view.label)]
    if where:
        inputs.append(("Segments", where))
    if view.factor and view.factor != "entry_exit":
        inputs.append(("Factor", factor_formula(cat, view.factor)))
    if view.level == "total":
        inputs.append(("Metric", metric_formula(cat, metric)))
    return f"{view.label}: {what}", formula, inputs


def explain_concentration(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/decomposition/concentration`` by recomputing it."""
    metric, periods, filters, zero_mode = parse_params(params)
    if "d" not in params:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    metric = check_metric(ctx.catalog, metric)
    order = _dims(ctx, params["d"].split(","), "invalid_explain_key")
    res = run_concentration(ctx, metric, periods, filters, zero_mode, order)
    keys = concentration_maker(ctx.catalog.profile.id, metric, periods, filters, zero_mode, order)
    body = build_concentration(ctx, res, keys)
    lookup = collect_nums(body)
    if node not in lookup:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    d = res.decomposition
    title, formula, extra = _describe(res, ctx, node)
    notes = [n.message for n in res.notices]
    split: list[tuple[str, float | str | None]] = [
        ("Order of the levels", ", ".join(res.dims)),
        ("Zero mode", zero_mode),
        ("Change", body.change.value),
    ]
    if node.startswith("shared."):  # a measure as it is, no part of the split
        notes.append(SHARED_NOTE)
        split = []
    else:
        notes.append(
            f"Residual {res.residual:.2f}: the effects and entry/exit add up to the change."
        )
    return Explanation(
        title=title,
        value=lookup[node],
        unit=_unit(node, ctx.catalog, metric),
        formula=formula,
        inputs=[
            *extra,
            ("Metric", ctx.catalog.registry.metrics[metric].label),
            ("Base period P0", period_text(periods.base)),
            ("Comparison period P1", period_text(periods.comparison)),
            *split,
        ],
        queries=[("coverage", d.queries[0]), ("segment_measures", d.queries[1])],
        tables=[d.table],
        notes=notes,
    )
