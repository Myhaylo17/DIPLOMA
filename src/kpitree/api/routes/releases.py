"""``GET /audit/release-diff``: the live release against an older one (ADR-0021)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import CtxDep, FiltersParam
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.keys import Num
from kpitree.api.schemas import NoticeOut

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
    raise ApiError(501, "not_implemented", "Contract only.")
