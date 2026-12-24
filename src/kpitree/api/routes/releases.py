"""``GET /audit/release-diff``: the live release against an older one (ADR-0021)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep, FiltersParam, check_metric, parse_filters
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums, decode_filters, encode_filters
from kpitree.api.routes.decomposition import LMDI_FORMULA, _bad_node, _seg_text
from kpitree.api.schemas import NoticeOut, notices_out
from kpitree.metrics.meta import metric_formula
from kpitree.metrics.releases import (
    Release,
    ReleaseRequest,
    ReleaseResult,
    UnknownReleaseError,
    compare_releases,
)

router = APIRouter(tags=["audit"], responses=ERROR_RESPONSES)


class ReleaseOut(BaseModel):
    """A published version of the data."""

    version: str
    run_id: str | None
    as_of: date | None
    published_at: datetime | None
    live: bool


class ReleaseMetricOut(BaseModel):
    """One metric over all shared months (independent of ``month``)."""

    id: str
    label: str
    unit: str
    revised_months: Num
    change: Num


class ReleaseMonthOut(BaseModel):
    """One shared month of the requested metric."""

    month: date
    base: Num
    comparison: Num
    change: Num
    revised: bool


class ReleaseEffectOut(BaseModel):
    """Effect of a factor (or entry/exit) on the revision."""

    id: str
    label: str
    kind: Literal["factor", "entry_exit"]
    value: Num


class ReleaseValueOut(BaseModel):
    """One value of a dimension."""

    value: str
    base: Num
    comparison: Num
    change: Num


class ReleaseBreakdownOut(BaseModel):
    """The revision by one dimension."""

    dimension: str
    label: str
    rows: list[ReleaseValueOut]


class ReleaseSegmentOut(BaseModel):
    """A revised (month, segment) cell."""

    month: date
    key: dict[str, str]
    base: Num
    comparison: Num
    change: Num


class ReleaseDiffOut(BaseModel):
    """``months`` and ``metrics`` cover every shared month; the rest covers ``month``, or all
    shared months when it is null. ``segments`` holds the ten largest changes."""

    shared_months: Num
    revised_months: Num
    new_months: list[date]
    dropped_months: list[date]
    metrics: list[ReleaseMetricOut]
    months: list[ReleaseMonthOut]
    base_value: Num
    comparison_value: Num
    change: Num
    residual: Num
    effects: list[ReleaseEffectOut]
    by_dimension: list[ReleaseBreakdownOut]
    segments: list[ReleaseSegmentOut]


class ReleaseDiffResponse(BaseModel):
    """The live release against an older one; ``diff`` is set only when ``status`` is
    ``compared``, ``message`` only when it is not."""

    profile: str
    data_version: str
    status: Literal["single_release", "incompatible", "compared"]
    message: str | None
    releases: list[ReleaseOut]
    base_version: str | None
    metric_id: str
    metric_label: str
    unit: str
    month: date | None
    diff: ReleaseDiffOut | None
    notices: list[NoticeOut]


ARCHIVE_NOTE = (
    "The base side is read from the archived copy of release {version}: its monthly table "
    "and its etl_meta, kept when it was replaced. It is not recomputed from raw data."
)


def _maker(ctx: Ctx, res: ReleaseResult, base_version: str) -> KeyMaker:
    params = {"p": ctx.catalog.profile.id, "m": res.request.metric, "v": base_version}
    if res.request.month is not None:
        params["mo"] = res.request.month.isoformat()
    if res.request.filters:
        params["f"] = encode_filters(res.request.filters)
    return KeyMaker("release", **params)


def _release_out(r: Release) -> ReleaseOut:
    return ReleaseOut(
        version=r.version, run_id=r.run_id, as_of=r.as_of, published_at=r.published_at, live=r.live
    )


def _num(keys: KeyMaker, value: Decimal | float, node: str) -> Num:
    return keys.num(float(value), node)


def build_release(ctx: Ctx, res: ReleaseResult) -> ReleaseDiffResponse:
    """API form of a comparison; every number carries its key."""
    cat = ctx.catalog
    reg = cat.registry
    metric = res.request.metric
    diff, base = res.diff, res.base_version
    out = None
    if diff is not None and base is not None:
        keys = _maker(ctx, res, base)
        n = _num
        out = ReleaseDiffOut(
            shared_months=n(keys, len(diff.months), "shared_months"),
            revised_months=n(keys, diff.revised_months, "revised_months"),
            new_months=list(diff.new_months),
            dropped_months=list(diff.dropped_months),
            metrics=[
                ReleaseMetricOut(
                    id=m.metric,
                    label=reg.metrics[m.metric].label,
                    unit=reg.metrics[m.metric].unit,
                    revised_months=n(keys, m.revised_months, f"metric.{m.metric}.revised_months"),
                    change=n(keys, m.change, f"metric.{m.metric}.change"),
                )
                for m in diff.metrics
            ],
            months=[
                ReleaseMonthOut(
                    month=m.month,
                    base=n(keys, m.base, f"month.{m.month:%Y-%m}.base"),
                    comparison=n(keys, m.comparison, f"month.{m.month:%Y-%m}.comparison"),
                    change=n(keys, m.change, f"month.{m.month:%Y-%m}.change"),
                    revised=m.revised,
                )
                for m in diff.months
            ],
            base_value=n(keys, diff.base_value, "total.base"),
            comparison_value=n(keys, diff.comparison_value, "total.comparison"),
            change=n(keys, diff.change, "total.change"),
            residual=keys.num(diff.residual, "total.residual"),
            effects=[
                ReleaseEffectOut(
                    id=f,
                    label=reg.factors[f].label,
                    kind="factor",
                    value=keys.num(diff.effects[f], f"fx.{f}"),
                )
                for f in diff.factors
            ]
            + [
                ReleaseEffectOut(
                    id="entry_exit",
                    label="Entry/Exit",
                    kind="entry_exit",
                    value=keys.num(diff.entry_exit, "fx.entry_exit"),
                )
            ],
            by_dimension=[
                ReleaseBreakdownOut(
                    dimension=dim,
                    label=cat.profile.dimensions[dim].label,
                    rows=[
                        ReleaseValueOut(
                            value=value,
                            base=n(keys, b, f"dim.{dim}.{j}.base"),
                            comparison=n(keys, c, f"dim.{dim}.{j}.comparison"),
                            change=n(keys, c - b, f"dim.{dim}.{j}.change"),
                        )
                        for j, (value, (b, c)) in enumerate(diff.by_dimension(dim).items())
                    ],
                )
                for dim in diff.dimensions
            ],
            segments=[
                ReleaseSegmentOut(
                    month=c.month,
                    key=dict(zip(diff.dimensions, c.segment, strict=True)),
                    base=n(keys, c.base, f"seg.{j}.base"),
                    comparison=n(keys, c.comparison, f"seg.{j}.comparison"),
                    change=n(keys, c.change, f"seg.{j}.change"),
                )
                for j, c in enumerate(diff.top_cells())
            ],
        )
    return ReleaseDiffResponse(
        profile=cat.profile.id,
        data_version=ctx.data_version,
        status=res.status,
        message=res.message,
        releases=[_release_out(r) for r in res.releases],
        base_version=base,
        metric_id=metric,
        metric_label=reg.metrics[metric].label,
        unit=reg.metrics[metric].unit,
        month=res.request.month,
        diff=out,
        notices=notices_out(list(res.notices)),
    )


def run_release_diff(ctx: Ctx, request: ReleaseRequest) -> ReleaseResult:
    """The comparison service on this request's connection.

    Raises:
        ApiError: 422 ``unknown_release``.
    """
    try:
        return compare_releases(
            ctx.con,
            ctx.catalog,
            request,
            live_db=ctx.settings.analytic_path(ctx.catalog.profile.id),
            live_version=ctx.data_version,
            settings=ctx.settings,
        )
    except UnknownReleaseError as exc:
        raise ApiError(
            422,
            "unknown_release",
            "No archived release has this version.",
            details={"version": str(exc.context.get("version"))[:64]},
        ) from exc


@router.get("/audit/release-diff", operation_id="release_diff", response_model=ReleaseDiffResponse)
def get_release_diff(
    ctx: CtxDep,
    metric_id: Annotated[
        str | None, Query(description="Metric id; the profile default when omitted.")
    ] = None,
    base_version: Annotated[
        str | None,
        Query(description="Version of an older release; the newest archived one when omitted."),
    ] = None,
    month: Annotated[
        date | None, Query(description="Explain one month (its first day); all when omitted.")
    ] = None,
    filters: FiltersParam = None,
) -> ReleaseDiffResponse:
    """What the last publications changed in months that both releases hold, split into factors
    and segments by the same LMDI decomposition as between two periods."""
    request = ReleaseRequest(
        metric=check_metric(ctx.catalog, metric_id),
        base_version=base_version,
        month=month,
        filters=parse_filters(filters),
    )
    return build_release(ctx, run_release_diff(ctx, request))


# ---- explain ---------------------------------------------------------------------------------


def _bad_key() -> ApiError:
    return ApiError(422, "invalid_explain_key", "The explain key is not valid.")


def _describe(
    ctx: Ctx, res: ReleaseResult, body: ReleaseDiffResponse, node: str
) -> tuple[str, str, str, list[tuple[str, float | str | None]]]:
    """Title, formula, unit and extra inputs of a node."""
    cat = ctx.catalog
    reg = cat.registry
    metric = res.request.metric
    label, unit = reg.metrics[metric].label, reg.metrics[metric].unit
    diff = body.diff
    assert diff is not None
    parts = node.split(".")
    formula = f"{metric_formula(cat, metric)}; live release minus archived release"
    if node == "shared_months":
        return "Months in both releases", "months present in both monthly tables", "count", []
    if node == "revised_months":
        return (
            f"Shared months revised for {label}",
            "months with a segment where a measure of the metric differs; exact decimals, "
            "no tolerance",
            "count",
            [],
        )
    if parts[0] == "metric":
        other = reg.metrics[parts[1]]
        if parts[2] == "revised_months":
            return (
                f"Shared months revised for {other.label}",
                "months with a segment where a measure of the metric differs; exact decimals",
                "count",
                [],
            )
        return (
            f"Change of {other.label} over the shared months",
            "Σ over shared months of the live value minus the archived value",
            other.unit,
            [],
        )
    if parts[0] == "month":
        what = {"base": "archived release", "comparison": "live release", "change": "change"}
        return f"{label} in {parts[1]}: {what[parts[2]]}", formula, unit, [("Month", parts[1])]
    if parts[0] == "total":
        what = {
            "base": "archived release",
            "comparison": "live release",
            "change": "change",
            "residual": "residual",
        }
        if parts[1] == "residual":
            formula = "change - Σ factor effects - Σ entry/exit"
        return f"{label}: {what[parts[1]]}, over the compared months", formula, unit, []
    if parts[0] == "fx":
        if parts[1] == "entry_exit":
            return (
                f"Entry/Exit effect on the revision of {label}",
                "change of segments that exist in one release only, summed over revised months",
                unit,
                [],
            )
        return (
            f"{reg.factors[parts[1]].label} effect on the revision of {label}",
            f"Σ over revised months of the LMDI effect, P0 = archived, P1 = live: {LMDI_FORMULA}",
            unit,
            [],
        )
    if parts[0] == "dim":
        dim, j = parts[1], int(parts[2])
        dimension = cat.profile.dimensions[dim]
        rows = next(b.rows for b in diff.by_dimension if b.dimension == dim)
        value = dimension.value_text(rows[j].value)
        return (
            f"{dimension.label} {value}: {parts[3]} of {label}",
            "sum over the compared months and segments with this value; only values with a "
            "revised segment are listed",
            unit,
            [(dimension.label, value)],
        )
    if parts[0] == "seg":
        seg = diff.segments[int(parts[1])]
        text = _seg_text(cat, seg.key)
        return (
            f"Segment {text} in {seg.month:%Y-%m}: {parts[2]} of {label}",
            f"{formula}; one of the {len(diff.segments)} largest changes by absolute value",
            unit,
            [("Segment", text), ("Month", seg.month.isoformat())],
        )
    raise _bad_node()


def explain_release(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/audit/release-diff`` by comparing the releases again."""
    if "m" not in params or "v" not in params:
        raise _bad_key()
    try:
        month = date.fromisoformat(params["mo"]) if "mo" in params else None
    except ValueError as exc:
        raise _bad_key() from exc
    request = ReleaseRequest(
        metric=check_metric(ctx.catalog, params["m"]),
        base_version=params["v"],
        month=month,
        filters=decode_filters(params.get("f", "")),
    )
    res = run_release_diff(ctx, request)
    body = build_release(ctx, res)
    lookup = collect_nums(body)
    if node not in lookup or res.diff is None or res.base_version is None:
        raise _bad_node()
    title, formula, unit, extra = _describe(ctx, res, body, node)
    base, live = res.release(res.base_version), res.live
    label = ctx.catalog.registry.metrics[request.metric].label
    return Explanation(
        title=title,
        value=lookup[node],
        unit=unit,
        formula=formula,
        inputs=[
            *extra,
            ("Metric", label),
            ("Archived release", base.version),
            ("Archived run", base.run_id),
            ("Archived as of", None if base.as_of is None else base.as_of.isoformat()),
            ("Live release", live.version),
            ("Live run", live.run_id),
            ("Live as of", None if live.as_of is None else live.as_of.isoformat()),
            ("Month", "all shared months" if month is None else month.isoformat()),
            ("Change", float(res.diff.change)),
        ],
        queries=list(res.queries),
        tables=[res.table],
        notes=[
            ARCHIVE_NOTE.format(version=base.version),
            *(n.message for n in res.notices),
            f"Residual {res.diff.residual:.2f}: the effects and the entry/exit term add up to "
            "the change.",
        ],
    )
