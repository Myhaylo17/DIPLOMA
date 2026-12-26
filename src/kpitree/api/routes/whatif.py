"""What-If: ``POST /whatif/simulate`` and ``GET|POST /whatif/scenarios`` (KB §4.3, §5)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num, collect_nums, decode_json, encode_json, finite
from kpitree.api.scenarios import DuplicateScenarioError, StoredScenario
from kpitree.api.schemas import NoticeOut, notices_out
from kpitree.metrics.models import WhatIf
from kpitree.metrics.sql import Query
from kpitree.metrics.whatif import (
    Z95,
    OutcomeSummary,
    Verdict,
    WhatIfRequest,
    WhatIfResult,
    simulate_scenario,
)

router = APIRouter(tags=["whatif"], responses=ERROR_RESPONSES)

MAX_REQUEST_JSON = 1200  # keeps the explain key within its size limit


def point_formula(*, capped: bool) -> str:
    """The point estimate of ``engine.whatif`` in words; index 0 marks the baseline month."""
    rented = "min(demand, max(u_cap, rented0 / A0) · A)" if capped else "demand"
    return (
        "Per segment and month: demand = rented0 · (1 + demand lever) · (1 + price lever)^ε; "
        f"A = A0 · (1 + capacity lever); rented = {rented}; "
        "revenue = rented · price0 · (1 + price lever); "
        "costs = (c · rented + m · revenue + o + r · A) · (1 + cost lever)."
    )


def whatif_formula(w: WhatIf, *, capped: bool) -> str:
    """The Monte Carlo of ``engine.whatif`` in words."""
    return (
        f"{point_formula(capped=capped)} "
        f"{w.n_draws:,} draws: ε ~ N(ε̂, Σ), mean-one log-normal noise on rented, common random "
        "numbers; the seed is a SHA-256 of the lever values (ADR-0016)."
    )


ROBUSTNESS_FORMULA = (
    "Effect of the price change p of one group, the other levers in force: "
    "f(x) = Σ min(d · x, cap) · m1 - Σ min(d, cap) · m0 with x = (1 + p)^ε; d = rented0 · "
    "(1 + demand lever), cap = max(u_cap, rented0 / A0) · A, m0 and m1 = margin of a rented day at "
    "the old and the new price. f is linear between the points where a cell reaches its cap, so "
    "every break-even f(x) = 0 is solved exactly: ε = ln x / ln(1 + p)."
)
ROBUSTNESS_NOTES = (
    "The break-even does not use the estimated elasticity: it follows from prices, costs and "
    "the capacity cap.",
    "The 95 % interval covers sampling error, not bias. If prices were raised when demand was "
    "strong, the estimate is pulled towards 0 and the interval does not show it.",
)


# ---- models ----------------------------------------------------------------------------------


class SimulateRequest(BaseModel):
    """Scenario: lever values as fractions (0.10 = +10 %) per value of the lever's dimension.

    ``levers`` is ``{lever id: {dimension value or "*": fraction}}``; ``"*"`` sets every value
    and an explicit value wins; a lever without a dimension takes only ``"*"``.
    """

    levers: dict[str, dict[str, float]] = Field(default_factory=dict)
    use_elasticity: bool = True
    filters: dict[str, list[str]] = Field(default_factory=dict)


class IntervalOut(BaseModel):
    """Central interval of the change; ``coverage`` is 0.50 (P25-P75), 0.90 or 0.95."""

    coverage: float
    low: Num
    high: Num


class OutcomeOut(BaseModel):
    """Distribution of the change of one output over the horizon (UAH)."""

    baseline: Num
    point: Num
    mean: Num
    median: Num
    probability_positive: Num
    quantiles: dict[str, Num]
    intervals: list[IntervalOut]


class FanOut(BaseModel):
    """One horizon month of the fan chart."""

    month: str
    baseline_month: str
    baseline: Num
    level: dict[str, Num]
    change: dict[str, Num]
    probability_positive: Num


class TornadoOut(BaseModel):
    """Effect of one lever value at -step and +step, others at baseline (A-024).

    ``unmeasured`` marks a price bar whose size rests on a reaction the data do not show;
    ``notice`` then says so and names the groups. A result saved before these fields has the
    defaults, which do not mean "measured".
    """

    rank: int
    lever: str
    lever_label: str
    key: str
    revenue_low: Num
    revenue_high: Num
    profit_low: Num | None
    profit_high: Num | None
    unmeasured: bool = False
    notice: str | None = None


class ExtrapolationOut(BaseModel):
    """A price lever against the range the elasticity was estimated on."""

    lever: str
    key: str
    value: Num
    range_low: Num
    range_high: Num
    extrapolation: bool


class ElasticityOut(BaseModel):
    """Estimated elasticity of one group with its 95 % interval."""

    group: str
    estimate: Num
    std_error: Num
    ci95_low: Num
    ci95_high: Num


class RobustnessOut(BaseModel):
    """How wrong the elasticity of one group may be before its price change stops paying off.

    ``break_even`` lists every elasticity where the effect changes its sign, ascending;
    ``gains_below`` tells the sign below the first one, and it alternates from there. ``verdict``
    compares them with the 95 % interval: ``holds`` or ``fails`` on the whole interval,
    ``undecided`` with a break-even inside it, ``unmeasured`` when the interval contains 0. An
    unmeasured group has no ``effect`` and no ``margin_se``: both would rest on a reaction the
    data do not show. ``margin_se`` is the distance from the estimate to the nearest break-even
    in standard errors.
    """

    group: str
    output: Literal["profit", "revenue"]
    price_change: Num
    verdict: Verdict
    effect: Num | None
    break_even: list[Num]
    gains_below: bool
    margin_se: Num | None


class UnmeasuredOut(BaseModel):
    """Groups with a changed price whose reaction to price the data do not show (ADR-0021).

    ``leading`` is true when they carry at least half of the sum of absolute price effects. It
    covers only the price part of a scenario, not demand, capacity or cost levers.
    """

    groups: list[str]
    leading: bool


class ModelInfo(BaseModel):
    """Size of the elasticity fit (counts, not indicators)."""

    window_start: str
    window_end: str
    n_cells: int
    n_dropped: int
    n_clusters: int
    n_periods: int


class WhatIfResponse(BaseModel):
    """Result of a simulation."""

    profile: str
    data_version: str
    seed: str
    n_draws: int
    u_cap: Num | None
    use_elasticity: bool
    baseline_months: list[str]
    horizon: list[str]
    revenue: OutcomeOut
    profit: OutcomeOut | None
    fan_revenue: list[FanOut]
    fan_profit: list[FanOut] | None
    tornado: list[TornadoOut]
    extrapolation_risk: bool
    extrapolation: list[ExtrapolationOut]
    elasticity: list[ElasticityOut]
    robustness: list[RobustnessOut]
    unmeasured: UnmeasuredOut | None = None
    model: ModelInfo
    notices: list[NoticeOut]


class ScenarioIn(SimulateRequest):
    """A scenario to save: the request plus a name (unique within the profile)."""

    name: str = Field(min_length=1, max_length=80)


class ScenarioOut(BaseModel):
    """A saved scenario with the result stored at the time of saving.

    ``stale`` is true when other data were published since; the stored result is then the old one.
    """

    id: str
    name: str
    profile: str
    created_at: datetime
    data_version: str
    stale: bool
    levers: dict[str, dict[str, float]]
    use_elasticity: bool
    filters: dict[str, list[str]]
    result: WhatIfResponse | None


class ScenarioList(BaseModel):
    """Saved scenarios of a profile, oldest first."""

    scenarios: list[ScenarioOut]


# ---- keys and the service --------------------------------------------------------------------


def request_json(req: SimulateRequest) -> dict[str, Any]:
    """Canonical form of a request (also what goes into the explain key)."""
    return {
        "f": {k: sorted(set(v)) for k, v in sorted(req.filters.items())},
        "l": {k: dict(sorted(v.items())) for k, v in sorted(req.levers.items())},
        "e": req.use_elasticity,
    }


def whatif_maker(profile: str, req: SimulateRequest) -> KeyMaker:
    """Key maker of a simulation response."""
    body = request_json(req)
    if len(json.dumps(body)) > MAX_REQUEST_JSON:
        raise ApiError(422, "request_too_large", "The scenario has too many lever values.")
    return KeyMaker("whatif", p=profile, q=encode_json(body))


def request_from_params(params: Mapping[str, str]) -> SimulateRequest:
    """Inverse of :func:`whatif_maker`'s parameters."""
    bad = ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    if "q" not in params:
        raise bad
    body = decode_json(params["q"])
    try:
        return SimulateRequest(levers=body["l"], use_elasticity=body["e"], filters=body["f"])
    except (KeyError, TypeError, ValidationError) as exc:
        raise bad from exc


def run_whatif(ctx: Ctx, req: SimulateRequest) -> WhatIfResult:
    """Fit (cached per data version) and simulate on this request's connection."""
    if not ctx.catalog.profile.capabilities.whatif:
        raise ApiError(422, "capability_disabled", "This profile has no What-If.")
    with ctx.state.fit_lock:
        model = ctx.state.cache.get(ctx.con, ctx.catalog, ctx.data_version)
    request = WhatIfRequest(
        levers=req.levers, use_elasticity=req.use_elasticity, filters=req.filters
    )
    return simulate_scenario(ctx.con, ctx.catalog, request, model, salt=ctx.seed_salt)


def _outcome(o: OutcomeSummary, keys: KeyMaker, name: str) -> OutcomeOut:
    s = o.change
    quantiles = {f"{p:g}": keys.num(v, f"{name}.q.{p:g}") for p, v in s.quantiles.items()}
    intervals = []
    for level in (0.5, 0.9, 0.95):
        lo, hi = s.interval(level)
        tail = (1 - level) / 2
        intervals.append(
            IntervalOut(
                coverage=level,
                low=quantiles[f"{tail:g}"]
                if f"{tail:g}" in quantiles
                else keys.num(lo, f"{name}.ci{level:g}.low"),
                high=quantiles[f"{1 - tail:g}"]
                if f"{1 - tail:g}" in quantiles
                else keys.num(hi, f"{name}.ci{level:g}.high"),
            )
        )
    return OutcomeOut(
        baseline=keys.num(o.baseline, f"{name}.baseline"),
        point=keys.num(o.point, f"{name}.point"),
        mean=keys.num(s.mean, f"{name}.mean"),
        median=keys.num(s.median, f"{name}.median"),
        probability_positive=keys.num(s.probability_positive, f"{name}.prob"),
        quantiles=quantiles,
        intervals=intervals,
    )


def _fan(months: Any, keys: KeyMaker, name: str) -> list[FanOut]:
    return [
        FanOut(
            month=m.month.isoformat(),
            baseline_month=m.baseline_month.isoformat(),
            baseline=keys.num(m.baseline, f"fan.{name}.{i}.baseline"),
            level={
                f"{p:g}": keys.num(v, f"fan.{name}.{i}.level.{p:g}") for p, v in m.level.items()
            },
            change={
                f"{p:g}": keys.num(v, f"fan.{name}.{i}.change.{p:g}") for p, v in m.change.items()
            },
            probability_positive=keys.num(m.probability_positive, f"fan.{name}.{i}.prob"),
        )
        for i, m in enumerate(months)
    ]


def build_whatif(ctx: Ctx, res: WhatIfResult, keys: KeyMaker) -> WhatIfResponse:
    """API form of a simulation; every number carries its key."""
    levers = ctx.catalog.profile.whatif.levers if ctx.catalog.profile.whatif else {}
    fit = res.elasticity
    se = np.sqrt(np.clip(np.diag(fit.cov), 0.0, None))
    elasticity = []
    for j, group in enumerate(fit.groups):
        est, err = float(fit.estimate[j]), float(se[j])
        elasticity.append(
            ElasticityOut(
                group=group,
                estimate=keys.num(est, f"elasticity.{j}.estimate"),
                std_error=keys.num(err, f"elasticity.{j}.se"),
                ci95_low=keys.num(est - Z95 * err, f"elasticity.{j}.ci_low"),
                ci95_high=keys.num(est + Z95 * err, f"elasticity.{j}.ci_high"),
            )
        )
    return WhatIfResponse(
        profile=res.profile,
        data_version=ctx.data_version,
        seed=str(res.seed),
        n_draws=res.n_draws,
        u_cap=None if res.u_cap is None else keys.num(res.u_cap, "u_cap"),
        use_elasticity=res.request.use_elasticity,
        baseline_months=[m.isoformat() for m in res.baseline_months],
        horizon=[m.isoformat() for m in res.horizon],
        revenue=_outcome(res.revenue, keys, "revenue"),
        profit=None if res.profit is None else _outcome(res.profit, keys, "profit"),
        fan_revenue=_fan(res.fan_revenue, keys, "revenue"),
        fan_profit=None if res.fan_profit is None else _fan(res.fan_profit, keys, "profit"),
        tornado=[
            TornadoOut(
                rank=t.rank,
                lever=t.lever,
                lever_label=levers[t.lever].label,
                key=t.key,
                revenue_low=keys.num(t.revenue_low, f"tornado.{i}.revenue_low"),
                revenue_high=keys.num(t.revenue_high, f"tornado.{i}.revenue_high"),
                profit_low=keys.opt(t.profit_low, f"tornado.{i}.profit_low"),
                profit_high=keys.opt(t.profit_high, f"tornado.{i}.profit_high"),
                unmeasured=t.unmeasured,
                notice=t.notice,
            )
            for i, t in enumerate(res.tornado)
        ],
        extrapolation_risk=res.extrapolation_risk,
        extrapolation=[
            ExtrapolationOut(
                lever=c.lever,
                key=c.key,
                value=keys.num(c.value, f"extrap.{i}.value"),
                range_low=keys.num(c.range_low, f"extrap.{i}.low"),
                range_high=keys.num(c.range_high, f"extrap.{i}.high"),
                extrapolation=c.extrapolation,
            )
            for i, c in enumerate(res.extrapolation)
        ],
        elasticity=elasticity,
        robustness=[
            RobustnessOut(
                group=r.group,
                output="revenue" if res.profit is None else "profit",
                price_change=keys.num(r.price_change, f"robust.{i}.price"),
                verdict=r.verdict,
                effect=None
                if r.verdict == "unmeasured"
                else keys.num(r.effect, f"robust.{i}.effect"),
                break_even=[
                    keys.num(c, f"robust.{i}.break_even.{k}")
                    for k, c in enumerate(r.break_even.crossings)
                ],
                gains_below=bool(r.break_even.gains_below),
                margin_se=keys.opt(r.margin_se, f"robust.{i}.margin_se"),
            )
            for i, r in enumerate(res.robustness)
        ],
        unmeasured=None
        if res.unmeasured is None
        else UnmeasuredOut(groups=list(res.unmeasured.groups), leading=res.unmeasured.leading),
        model=ModelInfo(
            window_start=res.model_window.start.isoformat(),
            window_end=res.model_window.end.isoformat(),
            n_cells=fit.n_cells,
            n_dropped=fit.n_dropped,
            n_clusters=fit.n_clusters,
            n_periods=fit.n_periods,
        ),
        notices=notices_out(list(res.notices)),
    )


@router.post("/whatif/simulate", operation_id="whatif_simulate", response_model=WhatIfResponse)
def simulate(ctx: CtxDep, body: SimulateRequest) -> WhatIfResponse:
    """1,000 Monte Carlo draws: change of revenue and profit with 50/90/95 % intervals,
    `P(Δ > 0)`, the monthly fan, the ±10 % tornado and the extrapolation flag.

    The same levers on the same data always give the same numbers (seed from the lever hash).
    """
    res = run_whatif(ctx, body)
    return build_whatif(ctx, res, whatif_maker(ctx.catalog.profile.id, body))


# ---- scenarios -------------------------------------------------------------------------------


def _scenario_out(ctx: Ctx, s: StoredScenario) -> ScenarioOut:
    try:
        # Results saved before robustness existed stay readable; nothing is computed for them.
        stored = {"robustness": [], **json.loads(s.results_json)}
        result: WhatIfResponse | None = WhatIfResponse.model_validate(stored)
    except ValidationError:
        result = None  # written by an older version of the API
    return ScenarioOut(
        id=s.scenario_id,
        name=s.name,
        profile=s.profile,
        created_at=s.created_at,
        data_version=s.data_version,
        stale=not ctx.is_current(s.data_version),
        levers=json.loads(s.levers_json),
        use_elasticity=s.use_elasticity,
        filters=json.loads(s.filters_json),
        result=result,
    )


@router.get("/whatif/scenarios", operation_id="scenarios_list", response_model=ScenarioList)
def list_scenarios(ctx: CtxDep) -> ScenarioList:
    """Saved scenarios of the profile with their stored results."""
    rows = ctx.state.scenarios.list(ctx.catalog.profile.id)
    return ScenarioList(scenarios=[_scenario_out(ctx, s) for s in rows])


@router.post(
    "/whatif/scenarios", operation_id="scenarios_save", response_model=ScenarioOut, status_code=201
)
def save_scenario(ctx: CtxDep, body: ScenarioIn) -> ScenarioOut:
    """Simulate the levers and save the scenario under a name (409 if the name is taken)."""
    name = body.name.strip()
    if not name:
        raise ApiError(422, "invalid_request", "A scenario needs a name.")
    taken = ApiError(
        409,
        "scenario_name_exists",
        "A scenario with this name already exists.",
        details={"name": name},
    )
    # Asked before the simulation, which is slow; the unique key decides between two at once.
    if ctx.state.scenarios.exists(ctx.catalog.profile.id, name):
        raise taken
    req = SimulateRequest(
        levers=body.levers, use_elasticity=body.use_elasticity, filters=body.filters
    )
    res = run_whatif(ctx, req)
    out = build_whatif(ctx, res, whatif_maker(ctx.catalog.profile.id, req))
    try:
        stored = ctx.state.scenarios.add(
            name=name,
            profile=ctx.catalog.profile.id,
            data_version=ctx.data_version,
            levers_json=json.dumps(req.levers, sort_keys=True),
            use_elasticity=req.use_elasticity,
            filters_json=json.dumps(req.filters, sort_keys=True),
            results_json=out.model_dump_json(),
        )
    except DuplicateScenarioError as exc:
        raise taken from exc
    return _scenario_out(ctx, stored)


# ---- explain ---------------------------------------------------------------------------------

_GROUP = {"revenue": "revenue", "profit": "profit"}


def explain_whatif(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/whatif/simulate`` by simulating again (same seed, same numbers)."""
    req = request_from_params(params)
    res = run_whatif(ctx, req)
    keys = whatif_maker(ctx.catalog.profile.id, req)
    body = build_whatif(ctx, res, keys)
    values = collect_nums(body)
    if node not in values:
        raise ApiError(404, "unknown_node", "The key does not point to a number of this response.")
    w = ctx.catalog.profile.whatif
    assert w is not None
    head = node.split(".")[0]
    unit: str | None = "money"
    if node.endswith(".prob") or head in ("extrap", "u_cap"):
        unit = "share"
    elif head == "elasticity":
        unit = "elasticity"
    elif head == "robust":
        unit = {"price": "share", "break_even": "elasticity", "margin_se": None}.get(
            node.split(".")[2], "money"
        )
    lever_text = json.dumps(req.levers, sort_keys=True) or "{}"
    inputs: list[tuple[str, float | str | None]] = [
        ("Levers", lever_text),
        ("Elasticity on", "yes" if req.use_elasticity else "no"),
        ("Baseline months", f"{res.baseline_months[0]}..{res.baseline_months[-1]}"),
        ("Horizon", f"{res.horizon[0]}..{res.horizon[-1]}"),
        ("Draws", float(res.n_draws)),
        ("Seed", str(res.seed)),
        ("u_cap", finite(res.u_cap)),
    ]
    if head == "robust":
        r = res.robustness[int(node.split(".")[1])]
        j = res.elasticity.groups.index(r.group)
        inputs += [
            ("Group", r.group),
            ("Price change p", r.price_change),
            ("Estimated elasticity", float(res.elasticity.estimate[j])),
            ("Standard error", float(res.elasticity.se[j])),
        ]
    tables = [ctx.catalog.profile.source.monthly.table]
    if w.costs.revenue_share is not None:
        tables.append(w.costs.revenue_share.table)
    names = ["elasticity_panel", *(f"baseline_{i}" for i in range(1, len(res.queries)))]
    queries: list[tuple[str, Query]] = list(zip(names, res.queries, strict=False))
    return Explanation(
        title=f"What-If: {node}",
        value=values[node],
        unit=unit,
        formula=ROBUSTNESS_FORMULA
        if head == "robust"
        else whatif_formula(w, capped=res.u_cap is not None),
        inputs=inputs,
        queries=queries,
        tables=tables,
        notes=[*(ROBUSTNESS_NOTES if head == "robust" else ())]
        + [n.message for n in res.notices]
        + ["Elasticities are estimated once per data version (KB §4.3, ADR-0016)."],
    )
