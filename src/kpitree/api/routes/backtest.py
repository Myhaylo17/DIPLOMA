"""``GET /whatif/backtest``: would the simulator have predicted a known period (ADR-0022 F4)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep, FiltersParam, fitted_model, parse_filters
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import (
    KeyMaker,
    Num,
    collect_nums,
    decode_filters,
    encode_filters,
    parse_period,
    period_text,
)
from kpitree.api.schemas import NoticeOut, PeriodOut, notices_out, period_out
from kpitree.common.errors import RequestError
from kpitree.engine.backtest import TERMS
from kpitree.metrics.backtest import (
    MAX_HORIZON,
    BacktestResult,
    OutcomeRow,
    resolve_horizon,
    run_backtest,
)
from kpitree.metrics.sql import Period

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
    months_expected: Num  # with the nominal coverage of the interval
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


# ---- keys and the service --------------------------------------------------------------------


def backtest_maker(profile: str, horizon: Period, filters: Mapping[str, list[str]]) -> KeyMaker:
    """Key maker of a replay: profile, resolved horizon (also when it was the default), filters."""
    params = {"p": profile, "h": period_text(horizon)}
    if filters:
        params["f"] = encode_filters(filters)
    return KeyMaker("backtest", **params)


def _requested(horizon_from: date | None, horizon_to: date | None) -> Period | None:
    """The horizon of the request, checked for its shape.

    Raises:
        ApiError: 422 ``invalid_period`` for one end only, ``invalid_horizon`` for a range that is
            not whole months, ends before it starts, or is longer than 12 months.
    """
    if (horizon_from is None) != (horizon_to is None):
        raise ApiError(422, "invalid_period", "Give both ends of the horizon, or neither.")
    if horizon_from is None or horizon_to is None:
        return None
    bad = ApiError(
        422,
        "invalid_horizon",
        f"The horizon must be 1 to {MAX_HORIZON} whole months: it starts and ends on the 1st.",
    )
    try:
        horizon = Period(horizon_from, horizon_to)
    except RequestError as exc:
        raise bad from exc
    if not horizon.whole_months or _months(horizon) > MAX_HORIZON:
        raise bad
    return horizon


def _months(p: Period) -> int:
    return (p.end.year - p.start.year) * 12 + p.end.month - p.start.month


def run(ctx: Ctx, requested: Period | None, filters: Mapping[str, list[str]]) -> BacktestResult:
    """The replay of a horizon (the default one when ``requested`` is ``None``)."""
    if not ctx.catalog.profile.capabilities.whatif:
        raise ApiError(422, "capability_disabled", "This profile has no What-If.")
    horizon = resolve_horizon(ctx.con, ctx.catalog, requested)
    return run_backtest(
        ctx.con,
        ctx.catalog,
        horizon,
        filters,
        salt=ctx.seed_salt,
        models=lambda until: fitted_model(ctx, until),
    )


def _outcome_out(o: OutcomeRow, keys: KeyMaker) -> BacktestOutcomeOut:
    name = o.output
    return BacktestOutcomeOut(
        output=o.output,
        base=keys.num(o.base, f"{name}.base"),
        predicted=keys.num(o.predicted, f"{name}.predicted"),
        actual=keys.num(o.actual, f"{name}.actual"),
        error=keys.num(o.error, f"{name}.error"),
        terms=[
            BacktestTermOut(
                id=t.id,
                label=t.label,
                value=keys.num(t.value, f"{name}.fx.{t.id}"),
            )
            for t in o.terms
        ],
        residual=keys.num(o.residual, f"{name}.residual"),
        wape=keys.opt(o.wape, f"{name}.wape"),
        wape_cells=keys.opt(o.wape_cells, f"{name}.wape_cells"),
        bias=keys.opt(o.bias, f"{name}.bias"),
        months_inside=keys.num(o.months_inside, f"{name}.months_inside"),
        months_expected=keys.num(o.months_expected, f"{name}.months_expected"),
        months=[
            BacktestMonthOut(
                month=m.month,
                base_month=m.base_month,
                predicted=keys.num(m.predicted, f"{name}.month.{m.month:%Y-%m}.predicted"),
                actual=keys.num(m.actual, f"{name}.month.{m.month:%Y-%m}.actual"),
                low=keys.num(m.low, f"{name}.month.{m.month:%Y-%m}.low"),
                high=keys.num(m.high, f"{name}.month.{m.month:%Y-%m}.high"),
                inside=m.inside,
            )
            for m in o.months
        ],
    )


def build_backtest(ctx: Ctx, res: BacktestResult, keys: KeyMaker | None) -> BacktestResponse:
    """API form of a replay; every number carries its key (``keys`` is needed when it ran)."""
    d = res.detail
    horizon = None if res.horizon is None else period_out(res.horizon)
    if d is None:
        return BacktestResponse(
            profile=ctx.catalog.profile.id,
            data_version=ctx.data_version,
            status="insufficient_history",
            message=res.message,
            horizon=horizon,
            result=None,
            notices=notices_out(res.notices),
        )
    assert keys is not None
    out = BacktestOut(
        base=period_out(d.base),
        training=period_out(d.training),
        season_matched=d.season_matched,
        revenue=_outcome_out(d.revenue, keys),
        profit=None if d.profit is None else _outcome_out(d.profit, keys),
        levers=[
            BacktestLeverOut(
                lever=r.lever,
                lever_label=r.label,
                kind=r.kind,
                key=r.key,
                value=keys.opt(r.value, f"lever.{j}.value"),
                outside_slider=r.outside_slider,
                extrapolated=r.extrapolated,
            )
            for j, r in enumerate(d.levers)
        ],
        elasticity=[
            BacktestElasticityOut(
                group=e.group,
                estimate=keys.num(e.estimate, f"elasticity.{j}.estimate"),
                ci95_low=keys.num(e.low, f"elasticity.{j}.ci95_low"),
                ci95_high=keys.num(e.high, f"elasticity.{j}.ci95_high"),
                hindsight=keys.num(e.hindsight, f"elasticity.{j}.hindsight"),
                hindsight_low=keys.num(e.hindsight_low, f"elasticity.{j}.hindsight_low"),
                hindsight_high=keys.num(e.hindsight_high, f"elasticity.{j}.hindsight_high"),
                unmeasured=e.unmeasured,
            )
            for j, e in enumerate(d.elasticity)
        ],
        unmeasured=list(d.unmeasured),
        groups=[
            BacktestGroupOut(
                group=g.group,
                predicted=keys.num(g.predicted, f"group.{j}.predicted"),
                actual=keys.num(g.actual, f"group.{j}.actual"),
                wape=keys.opt(g.wape, f"group.{j}.wape"),
            )
            for j, g in enumerate(d.groups)
        ],
    )
    return BacktestResponse(
        profile=ctx.catalog.profile.id,
        data_version=ctx.data_version,
        status="ok",
        message=None,
        horizon=horizon,
        result=out,
        notices=notices_out(res.notices),
    )


def _response(
    ctx: Ctx, requested: Period | None, filters: Mapping[str, list[str]]
) -> BacktestResponse:
    res = run(ctx, requested, filters)
    keys = (
        None
        if res.horizon is None or res.detail is None
        else backtest_maker(ctx.catalog.profile.id, res.horizon, filters)
    )
    return build_backtest(ctx, res, keys)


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
    return _response(ctx, _requested(horizon_from, horizon_to), parse_filters(filters))


# ---- explain ---------------------------------------------------------------------------------

FORECAST = (
    "Per segment and month: X = (1 + p)^ε; rented = min(rented0 · X, max(u_cap, rented0 / A0) · "
    "A); A = A0 · (1 + f); price = price0 · (1 + p); revenue = rented · price; profit = revenue - "
    "c · rented - m · revenue - o - r · A, with c, m, o, r the rates of the base month. p and f "
    "are the realised changes of the horizon, ε the estimate from the months before it."
)
SPLIT = (
    "LMDI-I of actual - forecast over the segment-months (zero residual). Revenue = demand · "
    "reaction · price; each cost is a product of its rate and the same factors; demand = rented "
    "/ reaction, reaction = (price ratio)^ε, with ε estimated in hindsight for the actual period."
)
_ERRORS = {
    "wape": "WAPE = Σ |actual - forecast| / Σ |actual| over the monthly totals (a fraction).",
    "wape_cells": "WAPE over segment-months, where errors cannot offset each other (a fraction).",
    "bias": "(Σ forecast - Σ actual) / |Σ actual|; positive means the forecast was too high.",
    "months_inside": "Months whose actual value lies in the 90 % interval [P5, P95] of the "
    "forecast.",
    "months_expected": "0.9 · number of months: how many a 90 % interval should hold on average.",
}
INTERVAL = (
    "percentile of the monthly total over the Monte Carlo draws. A draw takes ε from a normal "
    "distribution around the estimate, with the covariance of the fit, and multiplies the "
    "quantity of every segment-month by log-normal noise with mean 1; the rest is the forecast. "
)
_SHARE_TAILS = ("wape", "wape_cells", "bias")


def _unit(node: str) -> str:
    parts = node.split(".")
    if parts[0] == "elasticity":
        return "elasticity"
    if parts[0] == "lever" or parts[-1] in _SHARE_TAILS:
        return "share"
    return "count" if parts[-1] in ("months_inside", "months_expected") else "money"


def _formula(node: str) -> str:
    parts = node.split(".")
    if parts[0] == "elasticity":
        return "ε of the log-log fit with segment and month effects; 95 % interval ε ± 1.96 · se."
    if parts[0] == "lever":
        return (
            "Price: Σ price1 · rented0 / Σ price0 · rented0 - 1 over cells with a quantity in both "
            "periods. Capacity: Σ A1 / Σ A0 - 1. Both for the key of the lever."
        )
    if "fx" in parts:
        term = parts[-1]
        factors = ", ".join(TERMS[term]) if term in TERMS else "cells LMDI cannot split"
        return f"{SPLIT} This term sums the factors: {factors}."
    tail = parts[-1]
    if tail in _ERRORS:
        return _ERRORS[tail]
    if tail == "error":
        return "actual - forecast."
    if tail == "residual":
        return "error - Σ terms; rounding only."
    if tail in ("low", "high"):
        return f"{'5th' if tail == 'low' else '95th'} {INTERVAL}{FORECAST}"
    if tail in ("actual", "base"):
        return "Sum over the segment-months of the period, from the monthly table."
    return FORECAST


def explain_backtest(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/backtest`` by recomputing it."""
    try:
        asked = parse_period(params["h"])
        horizon = _requested(asked.start, asked.end)
    except (KeyError, ApiError, RequestError) as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc
    filters = decode_filters(params.get("f", ""))
    res = run(ctx, horizon, filters)
    if res.detail is None or res.horizon is None:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    body = build_backtest(ctx, res, backtest_maker(ctx.catalog.profile.id, res.horizon, filters))
    values = collect_nums(body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    d = res.detail
    inputs: list[tuple[str, float | str | None]] = [
        ("Horizon", period_text(res.horizon)),
        ("Base period", period_text(d.base)),
        ("Training", period_text(d.training)),
        ("Season matched", "yes" if d.season_matched else "no"),
        ("Draws", float(d.n_draws)),
        ("Seed", str(d.seed)),
        ("u_cap", d.u_cap),
        *((f"Replayed {r.lever}:{r.key}", r.value) for r in d.levers),
        *((f"Elasticity {e.group}", e.estimate) for e in d.elasticity),
        *((f"Hindsight elasticity {e.group}", e.hindsight) for e in d.elasticity),
    ]
    w = ctx.catalog.profile.whatif
    assert w is not None
    tables = [ctx.catalog.profile.source.monthly.table]
    if w.costs.revenue_share is not None:
        tables.append(w.costs.revenue_share.table)
    return Explanation(
        title=f"Backtest: {node}",
        value=values[node],
        unit=_unit(node),
        formula=_formula(node),
        inputs=inputs,
        queries=list(d.queries),
        tables=tables,
        notes=[n.message for n in res.notices],
    )
