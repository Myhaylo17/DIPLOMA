"""``POST /whatif/surface``: point estimates over two levers (ADR-0022 F2)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES
from kpitree.api.explain import Explanation
from kpitree.api.keys import Num
from kpitree.api.routes.whatif import SimulateRequest
from kpitree.api.schemas import NoticeOut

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


@router.post("/whatif/surface", operation_id="whatif_surface", response_model=SurfaceResponse)
def post_surface(ctx: CtxDep, body: SurfaceRequest) -> SurfaceResponse:
    """Change of revenue and profit over a grid of two levers, with the break-even line and how far
    each cell can be relied on.

    Every cell is the point estimate of `/whatif/simulate` for the same levers, without noise.
    """
    raise NotImplementedError


def explain_surface(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/surface`` by recomputing it."""
    raise NotImplementedError
