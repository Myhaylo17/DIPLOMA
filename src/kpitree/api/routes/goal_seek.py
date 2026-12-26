"""``POST /whatif/goal-seek``: the lever value that gives a wanted change of revenue (ADR-0024)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from kpitree.api.context import Ctx, CtxDep, check_metric, fitted_model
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
from kpitree.metrics.goal_seek import GoalRequest, GoalResult, Reason, Setting, Status, seek
from kpitree.metrics.whatif import WhatIfRequest

router = APIRouter(tags=["whatif"], responses=ERROR_RESPONSES)


class GoalSeekRequest(SimulateRequest):
    """A scenario, the lever value to search and exactly one target.

    `key` is a value of the lever's dimension or "*". A value of the same lever and key in `levers`
    is replaced by the search; "*" moves only the values without a key of their own in `levers`.
    `target_delta` is money; `target_delta_pct` is a fraction of the baseline revenue (0.05 = +5 %).
    """

    metric: str = "revenue"
    lever: str
    key: str
    target_delta: float | None = Field(default=None, allow_inf_nan=False)
    target_delta_pct: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def _one_target(self) -> GoalSeekRequest:
        if (self.target_delta is None) == (self.target_delta_pct is None):
            raise ValueError("give exactly one of target_delta and target_delta_pct")
        return self


class GoalSeekResponse(BaseModel):
    """The lever value nearest to 0 that gives the wanted change of revenue, or why there is none.

    Lever values are fractions; `target`, `baseline`, `achieved` and `reachable_*` are money. Every
    change is the `revenue.point` that `/whatif/simulate` gives for the same levers.

    * `solved`: `value`, `achieved` and `levers` are exact; `value_on_step`, `achieved_on_step` and
      `levers_on_step` are the same for the nearest position of the slider.
    * `unreachable`: `reachable_low` and `reachable_high` are the smallest and the largest change
      inside the slider limits, `reachable_low_at` and `reachable_high_at` the values giving them.
    * `refused`: see `reason`. For a metric other than revenue `target` and `baseline` are null.

    `capped` tells that the utilization cap cuts demand in `cells_capped` of the `cells`
    segment-months the lever applies to. `observed_low` and `observed_high` are the price changes
    the model was estimated on; `extrapolation` tells that `value` lies outside them. Neither is
    checked with the elasticity off.
    """

    status: Status
    reason: Reason | None
    message: str
    profile: str
    data_version: str
    metric: str
    lever: str
    lever_label: str
    kind: Literal["price", "capacity", "demand", "cost"]
    key: str
    use_elasticity: bool
    target: Num | None
    baseline: Num | None
    value: Num | None
    achieved: Num | None
    levers: dict[str, dict[str, float]] | None
    value_on_step: Num | None
    achieved_on_step: Num | None
    levers_on_step: dict[str, dict[str, float]] | None
    range_low: Num
    range_high: Num
    observed_low: Num | None
    observed_high: Num | None
    extrapolation: bool
    capped: bool
    cells_capped: Num | None
    cells: Num | None
    u_cap: Num | None
    reachable_low: Num | None
    reachable_low_at: Num | None
    reachable_high: Num | None
    reachable_high_at: Num | None
    notices: list[NoticeOut]


SEARCH_FORMULA = (
    "The value v nearest to 0 inside the slider limits with revenue change(v) = target; the other "
    "levers stay in force. Between the points where a segment-month reaches its cap the revenue is "
    "a sum of exponentials of ln(1 + v) with weights that are not negative, so it turns at most "
    "once there; every monotone piece is bisected (ADR-0024)."
)
_CHANGE = "revenue change = scenario - baseline at the point estimate, no noise."
_OBSERVED = (
    "Smallest and largest ln(price) net of segment and month effects, as fractions; the "
    "intersection over the groups of the lever."
)
_REACHED_AT = (
    "The lever value nearest to 0 that gives the smallest or the largest revenue change: a "
    "slider limit, a point where a segment-month reaches its cap, or a turning point."
)
_FORMULAS = {
    "target": "The wanted change; a share is multiplied by the baseline revenue.",
    "baseline": "Sum of revenue over the segment-months of the baseline.",
    "value": SEARCH_FORMULA,
    "value_on_step": "The slider position (min + k · step) nearest to the solution.",
    "range_low": "Lower limit of the slider (profile).",
    "range_high": "Upper limit of the slider (profile).",
    "u_cap": "Practical utilization cap (profile).",
    "cells": "Segment-months of the lever with a quantity in the baseline.",
    "cells_capped": "Segment-months whose demand is above max(u_cap, rented0 / A0) · A.",
    "observed_low": _OBSERVED,
    "observed_high": _OBSERVED,
    "reachable_low_at": _REACHED_AT,
    "reachable_high_at": _REACHED_AT,
}
_UNITS = {
    **dict.fromkeys(("cells", "cells_capped"), "count"),
    **dict.fromkeys(("target", "baseline", "achieved", "achieved_on_step"), "money"),
    **dict.fromkeys(("reachable_low", "reachable_high"), "money"),
}


def run_goal_seek(ctx: Ctx, req: GoalSeekRequest) -> GoalResult:
    """Search the lever value of a request."""
    model = fitted_model(ctx)
    request = GoalRequest(
        metric=check_metric(ctx.catalog, req.metric),
        lever=req.lever,
        key=req.key,
        scenario=WhatIfRequest(req.levers, req.use_elasticity, req.filters),
        delta=req.target_delta,
        share=req.target_delta_pct,
    )
    return seek(ctx.con, ctx.catalog, request, model)


def goal_maker(profile: str, res: GoalResult) -> KeyMaker:
    """Key maker of a search: the scenario without the searched value, the lever and the target."""
    r = res.request
    body = request_json(
        SimulateRequest(
            levers={k: dict(v) for k, v in r.scenario.levers.items()},
            use_elasticity=r.scenario.use_elasticity,
            filters={k: list(v) for k, v in r.scenario.filters.items()},
        )
    )
    if len(json.dumps(body)) > MAX_REQUEST_JSON:
        raise ApiError(422, "request_too_large", "The scenario has too many lever values.")
    return KeyMaker(
        "goal",
        m=r.metric,
        p=profile,
        q=encode_json(body),
        t=f"delta@{r.delta!r}" if r.delta is not None else f"pct@{r.share!r}",
        x=f"{r.lever}@{quote_value(r.key)}",
    )


def _setting(s: Setting | None, keys: KeyMaker, suffix: str) -> tuple[Num | None, Num | None]:
    if s is None:
        return None, None
    return keys.num(s.value, f"value{suffix}"), keys.num(s.achieved, f"achieved{suffix}")


def build_goal_seek(ctx: Ctx, res: GoalResult, keys: KeyMaker) -> GoalSeekResponse:
    """API form of a search; every number carries its key."""
    solved = res.solution is not None
    value, achieved = _setting(res.solution, keys, "")
    value_on_step, achieved_on_step = _setting(res.on_step, keys, "_on_step")
    low, high, seen = res.lowest, res.highest, res.observed
    return GoalSeekResponse(
        status=res.status,
        reason=res.reason,
        message=res.message,
        profile=ctx.catalog.profile.id,
        data_version=ctx.data_version,
        metric=res.request.metric,
        lever=res.request.lever,
        lever_label=res.lever.label,
        kind=res.lever.kind,
        key=res.request.key,
        use_elasticity=res.request.scenario.use_elasticity,
        target=keys.opt(res.target, "target"),
        baseline=keys.opt(res.baseline, "baseline"),
        value=value,
        achieved=achieved,
        levers=None if res.solution is None else res.solution.levers,
        value_on_step=value_on_step,
        achieved_on_step=achieved_on_step,
        levers_on_step=None if res.on_step is None else res.on_step.levers,
        range_low=keys.num(res.lever.min, "range_low"),
        range_high=keys.num(res.lever.max, "range_high"),
        observed_low=None if seen is None else keys.num(seen.range_low, "observed_low"),
        observed_high=None if seen is None else keys.num(seen.range_high, "observed_high"),
        extrapolation=res.extrapolation,
        capped=res.cells_capped > 0,
        cells_capped=keys.num(res.cells_capped, "cells_capped") if solved else None,
        cells=keys.num(res.cells, "cells") if solved else None,
        u_cap=keys.opt(res.u_cap, "u_cap"),
        reachable_low=None if low is None else keys.num(low.change, "reachable_low"),
        reachable_low_at=None if low is None else keys.num(low.value, "reachable_low_at"),
        reachable_high=None if high is None else keys.num(high.change, "reachable_high"),
        reachable_high_at=None if high is None else keys.num(high.value, "reachable_high_at"),
        notices=notices_out(res.notices),
    )


@router.post("/whatif/goal-seek", operation_id="whatif_goal_seek", response_model=GoalSeekResponse)
def post_goal_seek(ctx: CtxDep, body: GoalSeekRequest) -> GoalSeekResponse:
    """The value of one lever that gives a wanted change of revenue, the other levers in force.

    The same request always gives the same answer; nothing is random. A target for another metric
    than revenue, a price lever whose effect the data do not show and a lever that cannot move
    revenue are refused with a reason, not with an error.
    """
    res = run_goal_seek(ctx, body)
    return build_goal_seek(ctx, res, goal_maker(ctx.catalog.profile.id, res))


def _request_from_params(params: Mapping[str, str]) -> GoalSeekRequest:
    """Inverse of :func:`goal_maker`'s parameters."""
    bad = ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    try:
        body = decode_json(params["q"])
        lever, _, key = params["x"].partition("@")
        name, _, amount = params["t"].partition("@")
        if name not in ("delta", "pct"):
            raise bad
        return GoalSeekRequest(
            metric=params["m"],
            lever=lever,
            key=unquote(key),
            target_delta=float(amount) if name == "delta" else None,
            target_delta_pct=float(amount) if name == "pct" else None,
            levers=body["l"],
            use_elasticity=body["e"],
            filters=body["f"],
        )
    except (KeyError, TypeError, ValueError) as exc:  # a ValidationError is a ValueError
        raise bad from exc


def explain_goal_seek(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/goal-seek`` by searching again."""
    res = run_goal_seek(ctx, _request_from_params(params))
    values = collect_nums(build_goal_seek(ctx, res, goal_maker(ctx.catalog.profile.id, res)))
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    scenario = res.request.scenario
    w = ctx.catalog.profile.whatif
    assert w is not None
    inputs: list[tuple[str, float | str | None]] = [
        ("Lever", f"{res.lever.label}: {res.request.key}"),
        ("Target", res.target),
        ("Baseline", res.baseline),
        ("Other levers", json.dumps(scenario.levers, sort_keys=True)),
        ("Elasticity on", "yes" if scenario.use_elasticity else "no"),
        ("u_cap", res.u_cap),
        ("Tolerance", res.tolerance),
    ]
    if res.solution is not None:
        inputs.append(("Solution", res.solution.value))
    tables = [ctx.catalog.profile.source.monthly.table]
    if w.costs.revenue_share is not None:
        tables.append(w.costs.revenue_share.table)
    names = ["elasticity_panel", *(f"baseline_{i}" for i in range(1, len(res.queries)))]
    return Explanation(
        title=f"Goal seek: {node}",
        value=values[node],
        unit=_UNITS.get(node, "share"),
        formula=_FORMULAS.get(node, f"{_CHANGE} {point_formula(capped=res.u_cap is not None)}"),
        inputs=inputs,
        queries=list(zip(names, res.queries, strict=False)),
        tables=tables,
        notes=[res.message, *(n.message for n in res.notices)],
    )
