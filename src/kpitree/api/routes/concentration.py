"""``GET /decomposition/concentration``: where a change sits (ADR-0022 F3)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep, FiltersParam
from kpitree.api.errors import ERROR_RESPONSES
from kpitree.api.explain import Explanation
from kpitree.api.keys import Num
from kpitree.api.routes.decomposition import ZeroModeParam
from kpitree.api.schemas import NoticeOut, PeriodOut

router = APIRouter(tags=["decomposition"], responses=ERROR_RESPONSES)


class ConcentrationNodeOut(BaseModel):
    """A node of the hierarchy. `base` and `comparison` are those of the segments under it, so
    every factor repeats the totals; `effect` and `share` add up to the parent's."""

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
    verdict: Literal["localized", "systemic", "no_change", "too_few_segments"]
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
    notices: list[NoticeOut]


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
    raise NotImplementedError


def explain_concentration(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/decomposition/concentration`` by recomputing it."""
    raise NotImplementedError
