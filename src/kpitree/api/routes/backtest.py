"""``GET /whatif/backtest``: would the simulator have predicted a known period (ADR-0022 F4)."""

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
from kpitree.api.schemas import NoticeOut, PeriodOut

router = APIRouter(tags=["whatif"], responses=ERROR_RESPONSES)


class BacktestTermOut(BaseModel):
    """A component of actual minus forecast."""

    id: Literal["volume", "price", "cost_drift", "entry_exit"]
    label: str
    value: Num


class BacktestMonthOut(BaseModel):
    """One month of the horizon."""

    month: date
    base_month: date
    predicted: Num
    actual: Num
    low: Num
    high: Num
    inside: bool


class BacktestOutcomeOut(BaseModel):
    """Forecast against actual for one output; predicted + terms = actual."""

    output: Literal["revenue", "profit"]
    base: Num
    predicted: Num
    actual: Num
    error: Num  # actual - predicted
    terms: list[BacktestTermOut]
    residual: Num
    wape: Num | None
    wape_cells: Num | None
    bias: Num | None
    months_inside: Num
    months: list[BacktestMonthOut]


class BacktestLeverOut(BaseModel):
    """A realised change replayed as a lever."""

    lever: str
    lever_label: str
    kind: Literal["price", "capacity"]
    key: str
    value: Num | None
    outside_slider: bool
    extrapolated: bool | None  # None for capacity


class BacktestElasticityOut(BaseModel):
    """Elasticity known before the horizon, and in hindsight, with 95 % intervals."""

    group: str
    estimate: Num
    ci95_low: Num
    ci95_high: Num
    hindsight: Num
    hindsight_low: Num
    hindsight_high: Num
    unmeasured: bool  # one of the intervals contains 0


class BacktestGroupOut(BaseModel):
    """Revenue of one elasticity group over the horizon."""

    group: str
    predicted: Num
    actual: Num
    wape: Num | None


class BacktestOut(BaseModel):
    """The replay."""

    base: PeriodOut
    training: PeriodOut
    season_matched: bool
    revenue: BacktestOutcomeOut
    profit: BacktestOutcomeOut | None
    levers: list[BacktestLeverOut]
    elasticity: list[BacktestElasticityOut]  # groups of the selection
    unmeasured: list[str]
    groups: list[BacktestGroupOut]


class BacktestResponse(BaseModel):
    """Would the model have predicted a period we already know?"""

    profile: str
    data_version: str
    status: Literal["ok", "insufficient_history"]
    message: str | None  # set unless ok
    horizon: PeriodOut | None
    result: BacktestOut | None  # set only when ok
    notices: list[NoticeOut]


@router.get("/whatif/backtest", operation_id="whatif_backtest", response_model=BacktestResponse)
def get_backtest(
    ctx: CtxDep,
    horizon_from: Annotated[
        date | None, Query(description="First month of the horizon; the default when omitted.")
    ] = None,
    horizon_to: Annotated[date | None, Query(description="First day after the horizon.")] = None,
    filters: FiltersParam = None,
) -> BacktestResponse:
    """A past period predicted from what was known before it, against what happened, and the error
    split into volume, price and cost rates (LMDI, zero residual).
    """
    raise NotImplementedError


def explain_backtest(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/backtest`` by recomputing it."""
    raise NotImplementedError
