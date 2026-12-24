"""``POST /whatif/surface``: point estimates over two levers (ADR-0022 F2)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError, field_validator

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums, decode_json, encode_json, quote_value
from kpitree.api.routes.whatif import (
    MAX_REQUEST_JSON,
    SimulateRequest,
    point_formula,
    request_json,
)
from kpitree.api.schemas import NoticeOut, notices_out
from kpitree.metrics.surface import AxisResult, AxisSpec, Surface, compute_surface
from kpitree.metrics.whatif import FittedModel, WhatIfRequest

router = APIRouter(tags=["whatif"], responses=ERROR_RESPONSES)


class SurfaceAxisIn(BaseModel):
    """The lever value that an axis varies; `key` is a dimension value or "*"."""

    lever: str
    key: str


class SurfaceRequest(SimulateRequest):
    """A scenario and two axes. An axis overrides the same (lever, key) in `levers`."""

    x: SurfaceAxisIn
    y: SurfaceAxisIn
    size: int = Field(default=15, ge=5, le=21)

    @field_validator("size")
    @classmethod
    def _odd(cls, size: int) -> int:
        if size % 2 == 0:
            raise ValueError("size must be odd")
        return size


class SurfaceAxisOut(BaseModel):
    """Values of one axis, ascending, 0 included."""

    lever: str
    lever_label: str
    kind: Literal["price", "capacity", "demand", "cost"]
    dimension: str | None
    key: str
    values: list[Num]


Reliability = Literal[
    "unidentified_elasticity", "extrapolated", "reaction_ignored", "in_observed_range"
]


class SurfaceCellOut(BaseModel):
    """Change against the baseline at `(x.values[ix], y.values[iy])`, point estimate."""

    ix: int
    iy: int
    revenue: Num
    profit: Num | None
    reliability: Reliability
    borders: bool
    safe: bool


class SurfaceLineOut(BaseModel):
    """A piece of the break-even line in lever units."""

    x0: Num
    y0: Num
    x1: Num
    y1: Num


class SurfaceContourOut(BaseModel):
    """Break-even line of one output; empty when the sign does not change on the grid."""

    output: Literal["revenue", "profit"]
    lines: list[SurfaceLineOut]


class SurfaceResponse(BaseModel):
    """Grid of point estimates over two levers; the cells go by rows of ``y``, then ``x``.

    ``output`` is profit when the profile has costs; ``safe`` and ``borders`` refer to it.
    """

    profile: str
    data_version: str
    output: Literal["revenue", "profit"]
    use_elasticity: bool
    baseline_months: list[str]
    x: SurfaceAxisOut
    y: SurfaceAxisOut
    cells: list[SurfaceCellOut]
    contours: list[SurfaceContourOut]
    unidentified_groups: list[str]
    notices: list[NoticeOut]


LINE_FORMULA = "z = 0 between neighbouring grid points: t = a / (a - b)"
CELL_NOTE = "change = scenario - baseline at the point estimate, no noise"


def _fitted(ctx: Ctx) -> FittedModel:
    """The elasticity fit of this data version (estimated on first use)."""
    if not ctx.catalog.profile.capabilities.whatif:
        raise ApiError(422, "capability_disabled", "This profile has no What-If.")
    with ctx.state.fit_lock:
        return ctx.state.cache.get(ctx.con, ctx.catalog, ctx.data_version)


def run_surface(ctx: Ctx, req: SurfaceRequest) -> Surface:
    """Evaluate the grid of a request."""
    x, y = AxisSpec(req.x.lever, req.x.key), AxisSpec(req.y.lever, req.y.key)
    if x == y:
        raise ApiError(422, "same_axis", "The two axes must be different lever values.")
    request = WhatIfRequest(
        levers=req.levers, use_elasticity=req.use_elasticity, filters=req.filters
    )
    return compute_surface(ctx.con, ctx.catalog, request, x, y, req.size, _fitted(ctx))


def _axis_param(spec: SurfaceAxisIn) -> str:
    return f"{spec.lever}@{quote_value(spec.key)}"


def surface_maker(profile: str, res: Surface, req: SurfaceRequest) -> KeyMaker:
    """Key maker of a surface: the scenario without the axis values, the axes and the size."""
    body = request_json(
        SimulateRequest(
            levers={k: dict(v) for k, v in res.request.levers.items()},
            use_elasticity=res.request.use_elasticity,
            filters={k: list(v) for k, v in res.request.filters.items()},
        )
    )
    if len(json.dumps(body)) > MAX_REQUEST_JSON:
        raise ApiError(422, "request_too_large", "The scenario has too many lever values.")
    return KeyMaker(
        "surface",
        p=profile,
        q=encode_json(body),
        s=str(req.size),
        x=_axis_param(req.x),
        y=_axis_param(req.y),
    )


def _axis_out(axis: AxisResult, keys: KeyMaker, name: str) -> SurfaceAxisOut:
    return SurfaceAxisOut(
        lever=axis.lever,
        lever_label=axis.label,
        kind=axis.kind,
        dimension=axis.dimension,
        key=axis.key,
        values=[keys.num(v, f"{name}.{i}") for i, v in enumerate(axis.values)],
    )


def build_surface(ctx: Ctx, res: Surface, keys: KeyMaker) -> SurfaceResponse:
    """API form of a surface; every number carries its key."""
    ny, nx = res.d_revenue.shape
    cells = [
        SurfaceCellOut(
            ix=ix,
            iy=iy,
            revenue=keys.num(res.d_revenue[iy, ix], f"cell.{iy}.{ix}.revenue"),
            profit=None
            if res.d_profit is None
            else keys.num(res.d_profit[iy, ix], f"cell.{iy}.{ix}.profit"),
            reliability=res.reliability[iy, ix],
            borders=bool(res.borders[iy, ix]),
            safe=bool(res.safe[iy, ix]),
        )
        for iy in range(ny)
        for ix in range(nx)
    ]
    contours = [
        SurfaceContourOut(
            output=output,
            lines=[
                SurfaceLineOut(
                    **{
                        end: keys.num(v, f"line.{output}.{j}.{end}")
                        for end, v in zip(("x0", "y0", "x1", "y1"), line, strict=True)
                    }
                )
                for j, line in enumerate(lines)
            ],
        )
        for output, lines in res.contours.items()
    ]
    return SurfaceResponse(
        profile=ctx.catalog.profile.id,
        data_version=ctx.data_version,
        output=res.output,
        use_elasticity=res.use_elasticity,
        baseline_months=[m.isoformat() for m in res.baseline_months],
        x=_axis_out(res.x, keys, "x"),
        y=_axis_out(res.y, keys, "y"),
        cells=cells,
        contours=contours,
        unidentified_groups=list(res.unidentified_groups),
        notices=notices_out(res.notices),
    )


@router.post("/whatif/surface", operation_id="whatif_surface", response_model=SurfaceResponse)
def post_surface(ctx: CtxDep, body: SurfaceRequest) -> SurfaceResponse:
    """Change of revenue and profit over a grid of two levers, with the break-even line and how far
    each cell can be relied on.

    Every cell is the point estimate of `/whatif/simulate` for the same levers, without noise.
    """
    res = run_surface(ctx, body)
    return build_surface(ctx, res, surface_maker(ctx.catalog.profile.id, res, body))


def _request_from_params(params: Mapping[str, str]) -> SurfaceRequest:
    """Inverse of :func:`surface_maker`'s parameters."""
    bad = ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    try:
        body = decode_json(params["q"])
        axes = {}
        for name in ("x", "y"):
            lever, sep, key = params[name].partition("@")
            if not sep:
                raise bad
            axes[name] = SurfaceAxisIn(lever=lever, key=unquote(key))
        return SurfaceRequest(
            levers=body["l"],
            use_elasticity=body["e"],
            filters=body["f"],
            x=axes["x"],
            y=axes["y"],
            size=int(params["s"]),
        )
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise bad from exc


def explain_surface(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/surface`` by recomputing it."""
    req = _request_from_params(params)
    res = run_surface(ctx, req)
    keys = surface_maker(ctx.catalog.profile.id, res, req)
    values = collect_nums(build_surface(ctx, res, keys))
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    w = ctx.catalog.profile.whatif
    assert w is not None
    head = node.split(".")[0]
    inputs: list[tuple[str, float | str | None]] = [
        ("Levers", json.dumps(res.request.levers, sort_keys=True) or "{}"),
        ("Elasticity on", "yes" if res.use_elasticity else "no"),
        ("x axis", f"{res.x.label}: {res.x.key}"),
        ("y axis", f"{res.y.label}: {res.y.key}"),
        ("Baseline months", f"{res.baseline_months[0]}..{res.baseline_months[-1]}"),
        ("u_cap", res.u_cap),
    ]
    if head == "cell":
        iy, ix = (int(i) for i in node.split(".")[1:3])
        inputs += [
            (f"x = {res.x.label}", res.x.values[ix]),
            (f"y = {res.y.label}", res.y.values[iy]),
        ]
    tables = [ctx.catalog.profile.source.monthly.table]
    if w.costs.revenue_share is not None:
        tables.append(w.costs.revenue_share.table)
    names = ["elasticity_panel", *(f"baseline_{i}" for i in range(1, len(res.queries)))]
    formula = {
        "cell": f"{point_formula(capped=res.u_cap is not None)} {CELL_NOTE}",
        "line": LINE_FORMULA,
    }.get(head, "Value of the lever on the axis, as a fraction of its baseline value.")
    return Explanation(
        title=f"Operating zone: {node}",
        value=values[node],
        unit="money" if head == "cell" else "share",
        formula=formula,
        inputs=inputs,
        queries=list(zip(names, res.queries, strict=False)),
        tables=tables,
        notes=[n.message for n in res.notices],
    )
