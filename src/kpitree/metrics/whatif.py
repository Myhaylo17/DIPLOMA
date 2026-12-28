"""What-If service: elasticity fit and scenario simulation over gold (KB §4.3).

``fit_model(con, catalog)`` estimates the elasticities on every complete month of the monthly
table (or the profile's ``window_months``) and is meant to be cached per data version
(:class:`ModelCache`). ``simulate_scenario(con, catalog, request, model)`` reads the baseline,
turns the request's levers into per-segment values and runs the engine.

Baseline and horizon: the last ``baseline_months`` complete months are the baseline; the
horizon is the same calendar months one year later (seasonal naive, no trend). Each horizon
month is the baseline month with the levers applied from the first horizon month.

Costs (all optional, profile ``whatif.costs``): variable costs are split per cell into
``revenue_share x revenue`` (maintenance, the rate of the version valid on each day, averaged
over the month) and the rest, which is charged per rented day; fixed costs are charged per
available day. With zero levers the split reproduces the history exactly.

Levers in a request are ``{lever_id: {value_of_by: fraction}}``; the key ``"*"`` sets every
value (an explicit key wins). A global lever (no ``by``) takes only ``"*"``. Two levers of the
same kind on one segment combine multiplicatively.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import duckdb
import numpy as np

from kpitree.common.errors import EngineError, RequestError
from kpitree.engine.elasticity import (
    ElasticityFit,
    Panel,
    TimeEffects,
    estimate_elasticity,
    group_index,
)
from kpitree.engine.whatif import (
    QUANTILES,
    Baseline,
    BreakEven,
    Levers,
    Model,
    Summary,
    point_delta,
    price_break_even,
    price_effect,
    scenario_seed,
    simulate,
    summarize,
)
from kpitree.metrics.cache import VersionedCache
from kpitree.metrics.decomposition import Notice
from kpitree.metrics.models import Catalog, Lever, LeverKind, WhatIf
from kpitree.metrics.sql import (
    Period,
    Query,
    check_coverage,
    coverage_query,
    monthly_rate_query,
    segment_series_query,
)

Segment = tuple[str, ...]
# (lever, key, value, segment mask) of one value of a request
LeverItem = tuple[str, str, float, np.ndarray]
ALL = "*"
Z95 = 1.96  # half-width of a 95 % interval in standard errors

Verdict = Literal["holds", "fails", "undecided", "unmeasured"]
_KINDS: tuple[LeverKind, ...] = ("price", "capacity", "demand", "cost")


def add_months(first: date, n: int) -> date:
    """The first day of the month ``n`` months after ``first`` (a first day itself)."""
    k = first.year * 12 + first.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def months_of(period: Period) -> list[date]:
    """First days of the whole months of a period."""
    n = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month
    return [add_months(period.start, i) for i in range(n)]


def whatif_def(catalog: Catalog) -> WhatIf:
    """The What-If section of the profile.

    Raises:
        RequestError: if the profile has no What-If.
    """
    w = catalog.profile.whatif
    if w is None or not catalog.profile.capabilities.whatif:
        raise RequestError("what-if is disabled for this profile", profile=catalog.profile.id)
    return w


def _fetch(con: duckdb.DuckDBPyConnection, query: Query) -> list[tuple[Any, ...]]:
    return con.execute(query.sql, dict(query.params)).fetchall()


def months_available(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> tuple[date, date]:
    """First month and the first day after the last complete month of the monthly table."""
    first, last = _fetch(con, coverage_query(catalog.profile.source.monthly))[0]
    check_coverage("monthly", first, last, [])
    return first, add_months(last, 1)


@dataclass(frozen=True)
class FittedModel:
    """Elasticity fit with its window, segments and query (for the Explain drawer)."""

    fit: ElasticityFit
    window: Period
    segments: tuple[Segment, ...]
    query: Query


def fit_model(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    time_effects: TimeEffects = "period",
    *,
    until: date | None = None,
) -> FittedModel:
    """Estimate the elasticity model of the profile (KB §4.3) on the monthly gold table.

    ``time_effects`` other than the KB's ``"period"`` is for the sensitivity check only
    (ADR-0016). ``until`` (first day of a month, exclusive) hides every later month from the fit,
    so that a backtest cannot learn from the months it predicts (ADR-0022).

    Raises:
        RequestError: if the profile has no What-If or no month lies before ``until``.
        EngineError: if the elasticities are not identified.
    """
    w = whatif_def(catalog)
    e = w.elasticity
    first, end = months_available(con, catalog)
    if until is not None:
        end = min(end, until)
        if end <= first:
            raise RequestError("no complete month before the cut", until=until.isoformat())
    start = first if e.window_months is None else max(first, add_months(end, -e.window_months))
    window = Period(start, end)
    query = segment_series_query(catalog, [e.quantity, e.revenue], window, {})
    rows = _fetch(con, query)
    n_dims = len(catalog.profile.segment_by)
    seg_keys = [tuple(str(v) for v in r[1 : 1 + n_dims]) for r in rows]
    segments = tuple(sorted(set(seg_keys)))
    seg_pos = {s: i for i, s in enumerate(segments)}
    months = sorted({r[0] for r in rows})
    month_pos = {m: i for i, m in enumerate(months)}
    g = catalog.profile.segment_by.index(e.group_by)
    groups = tuple(sorted({s[g] for s in segments}))
    quantity = np.array([float(r[1 + n_dims]) for r in rows])
    revenue = np.array([float(r[2 + n_dims]) for r in rows])
    price = np.divide(revenue, quantity, out=np.zeros_like(revenue), where=quantity > 0)
    panel = Panel(
        segment=np.array([seg_pos[s] for s in seg_keys], dtype=np.int64),
        period=np.array([month_pos[r[0]] for r in rows], dtype=np.int64),
        group=group_index([s[g] for s in seg_keys], groups),
        quantity=quantity,
        price=price,
        groups=groups,
    )
    fit = estimate_elasticity(panel, time_effects, e.standard_errors)
    return FittedModel(fit, window, segments, query)


MODEL_CAPACITY = 32  # fits kept: one for the simulator, up to two per backtest horizon


class ModelCache:
    """Fitted models of the published data: every fit runs once per data version (ADR-0024).

    A fit is identified by the data version, the profile, the elasticity section of the profile,
    the time effects and the cut ``until``. Bounds, locking and failures are those of
    :class:`kpitree.metrics.cache.VersionedCache`. The arrays of a stored fit are read-only,
    because every caller gets the same object.
    """

    def __init__(self, capacity: int = MODEL_CAPACITY) -> None:
        self._models: VersionedCache[FittedModel] = VersionedCache(capacity)

    def __len__(self) -> int:
        return len(self._models)

    def drop(self, profile: str) -> None:
        """Remove the models of a profile (its data are deleted)."""
        self._models.drop(profile)

    def get(
        self,
        con: duckdb.DuckDBPyConnection,
        catalog: Catalog,
        data_version: str,
        time_effects: TimeEffects = "period",
        *,
        until: date | None = None,
    ) -> FittedModel:
        """:func:`fit_model` with these arguments, estimated on first use for this data version."""
        return self._models.get(
            catalog.profile.id,
            data_version,
            (whatif_def(catalog).elasticity, time_effects, until),
            lambda: _read_only(fit_model(con, catalog, time_effects, until=until)),
        )


def _read_only(model: FittedModel) -> FittedModel:
    fit = model.fit
    for array in (fit.estimate, fit.cov, fit.log_price_low, fit.log_price_high):
        array.flags.writeable = False
    return model


@dataclass(frozen=True)
class WhatIfRequest:
    """Scenario (abstract keys only, KB §5): lever values as fractions."""

    levers: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    use_elasticity: bool = True
    filters: Mapping[str, Sequence[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class OutcomeSummary:
    """One output metric over the horizon.

    Attributes:
        baseline: Baseline total (history of the baseline months).
        point: Change at the point estimate, without noise.
        change: Distribution of the change over the Monte Carlo draws.
    """

    baseline: float
    point: float
    change: Summary


@dataclass(frozen=True)
class FanMonth:
    """Fan chart point: one horizon month (KB §6.2).

    ``baseline`` is the history of ``baseline_month``; ``level`` and ``change`` are quantiles over
    the Monte Carlo draws.
    """

    month: date
    baseline_month: date
    baseline: float
    level: Mapping[float, float]
    change: Mapping[float, float]
    probability_positive: float


@dataclass(frozen=True)
class TornadoBar:
    """Effect of one lever value at -step and +step, others at baseline (point estimate).

    ``notice`` names the groups whose reaction to the price the data do not show, if the bar rests
    on any of them.
    """

    lever: str
    key: str
    low: float
    high: float
    revenue_low: float
    revenue_high: float
    profit_low: float | None
    profit_high: float | None
    rank: int
    notice: str | None = None

    @property
    def unmeasured(self) -> bool:
        """Whether the size of the bar rests on a reaction to the price that is not measured."""
        return self.notice is not None


@dataclass(frozen=True)
class ExtrapolationCheck:
    """A price lever value against the price variation the model was estimated on.

    ``[range_low, range_high]`` is the historical range of price deviations from the segment
    and month effects (as fractions), the intersection over the groups the value applies to;
    the lever extrapolates when ``value`` lies outside it (KB §4.3).
    """

    lever: str
    key: str
    value: float
    range_low: float
    range_high: float
    extrapolation: bool


@dataclass(frozen=True)
class Robustness:
    """How wrong the elasticity of one group may be before its price change stops paying off.

    Attributes:
        group: Elasticity group whose price is changed.
        price_change: The change ``p`` as a fraction, all price levers combined.
        effect: What the change adds at the estimate, the other levers in force (UAH of profit,
            of revenue without costs).
        break_even: Sign changes of the effect (``engine.whatif.price_break_even``).
        verdict: See :func:`verdict_of`.
        margin_se: Distance from the estimate to the nearest break-even in standard errors;
            ``None`` where the estimate itself is not usable (``unmeasured``).
    """

    group: str
    price_change: float
    effect: float
    break_even: BreakEven
    verdict: Verdict
    margin_se: float | None


@dataclass(frozen=True)
class Unmeasured:
    """Groups with a changed price whose reaction to price the data do not show (ADR-0021).

    Attributes:
        groups: Groups with verdict ``unmeasured``, in the order of the robustness entries.
        leading: These groups carry at least half of the sum of absolute price effects. It
            covers the price part only, not demand, capacity or cost levers.
    """

    groups: tuple[str, ...]
    leading: bool


@dataclass(frozen=True)
class WhatIfResult:
    """Scenario result (KB §4.3, §5 ``POST /whatif/simulate``)."""

    profile: str
    request: WhatIfRequest
    seed: int
    n_draws: int
    u_cap: float | None
    baseline_months: tuple[date, ...]
    horizon: tuple[date, ...]
    dimensions: tuple[str, ...]
    segments: tuple[Segment, ...]
    revenue: OutcomeSummary
    profit: OutcomeSummary | None
    fan_revenue: tuple[FanMonth, ...]
    fan_profit: tuple[FanMonth, ...] | None
    tornado: tuple[TornadoBar, ...]
    extrapolation: tuple[ExtrapolationCheck, ...]
    robustness: tuple[Robustness, ...]
    unmeasured: Unmeasured | None
    elasticity: ElasticityFit
    model_window: Period
    notices: tuple[Notice, ...]
    queries: tuple[Query, ...]

    @property
    def extrapolation_risk(self) -> bool:
        """Any price lever outside the estimated range."""
        return any(c.extrapolation for c in self.extrapolation)


def read_baseline(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    w: WhatIf,
    period: Period,
    filters: Mapping[str, Sequence[str]],
    groups: Sequence[str],
) -> tuple[Baseline, tuple[Segment, ...], list[Query], list[Notice]]:
    """History of whole months ``period`` as engine arrays, one column per month.

    Segments are those with rows in the period, sorted; ``groups`` are the elasticity groups of
    the model. Returns the arrays, the segments, the executed queries and the notices.

    Raises:
        RequestError: for a bad filter or a segment whose group has no elasticity.
    """
    c = w.costs
    names = {
        "rented": w.elasticity.quantity,
        "revenue": w.elasticity.revenue,
        "available": w.capacity,
        "variable": c.variable,
        "fixed": c.fixed,
    }
    used = {k: v for k, v in names.items() if v is not None}
    measures = list(dict.fromkeys(used.values()))
    query = segment_series_query(catalog, measures, period, filters)
    rows = _fetch(con, query)
    n_dims = len(catalog.profile.segment_by)
    months = months_of(period)
    month_pos = {m: i for i, m in enumerate(months)}
    segments = tuple(sorted({tuple(str(v) for v in r[1 : 1 + n_dims]) for r in rows}))
    seg_pos = {s: i for i, s in enumerate(segments)}
    shape = (len(segments), len(months))
    data = {m: np.zeros(shape) for m in measures}
    for r in rows:
        i, t = seg_pos[tuple(str(v) for v in r[1 : 1 + n_dims])], month_pos[r[0]]
        for j, m in enumerate(measures):
            data[m][i, t] = float(r[1 + n_dims + j])
    rented, revenue = data[used["rented"]], data[used["revenue"]]
    available = data[used["available"]] if "available" in used else rented.copy()
    g = catalog.profile.segment_by.index(w.elasticity.group_by)
    try:
        group = group_index([s[g] for s in segments], groups)
    except EngineError as exc:
        raise RequestError("segments without an estimated elasticity", **exc.context) from exc
    queries: list[Query] = [query]
    notices: list[Notice] = []
    if not c.any:
        return Baseline(group, available, rented, revenue), segments, queries, notices
    share = np.zeros(shape)
    if c.revenue_share is not None:
        rq = monthly_rate_query(catalog, c.revenue_share, period)
        queries.append(rq)
        pos = [catalog.profile.segment_by.index(k) for k in c.revenue_share.keys]
        rates = {(r[0], tuple(str(v) for v in r[1:-1])): float(r[-1]) for r in _fetch(con, rq)}
        missing = 0
        for i, s in enumerate(segments):
            key = tuple(s[p] for p in pos)
            for t, month in enumerate(months):
                if (month, key) in rates:
                    share[i, t] = rates[(month, key)]
                elif revenue[i, t] != 0:
                    missing += 1
        if missing:
            notices.append(
                Notice(
                    "missing_rate",
                    "Cells with revenue but no revenue-share rate; their variable costs are "
                    "charged per rented day.",
                    {"cells": missing},
                )
            )
    variable = data[used["variable"]] if "variable" in used else np.zeros(shape)
    fixed = data[used["fixed"]] if "fixed" in used else np.zeros(shape)
    per_day = variable - share * revenue
    has_r, has_a = rented > 0, available > 0
    unit = np.divide(per_day, rented, out=np.zeros(shape), where=has_r)
    fixed_rate = np.divide(fixed, available, out=np.zeros(shape), where=has_a)
    other = np.where(has_r, 0.0, per_day) + np.where(has_a, 0.0, fixed)
    base = Baseline(group, available, rented, revenue, unit, share, fixed_rate, other)
    return base, segments, queries, notices


def lever_values(
    catalog: Catalog,
    w: WhatIf,
    request: WhatIfRequest,
    segments: Sequence[Segment],
    known: Sequence[Segment],
) -> tuple[Levers, list[LeverItem]]:
    """Per-segment lever arrays, and ``(lever, key, value, segment mask)`` per request value."""
    dims = catalog.profile.segment_by
    arrays = {k: np.ones(len(segments)) for k in _KINDS}
    items: list[LeverItem] = []
    for lid in sorted(request.levers):
        if lid not in w.levers:
            raise RequestError("unknown lever", lever=lid)
        lever = w.levers[lid]
        values = request.levers[lid]
        allowed = {ALL} if lever.by is None else {ALL, *(s[dims.index(lever.by)] for s in known)}
        by = dims.index(lever.by) if lever.by is not None else -1
        explicit = np.zeros(len(segments), dtype=bool)
        for key in values:
            if key not in allowed:
                raise RequestError("unknown lever key", lever=lid, key=key)
            if key != ALL:
                explicit |= np.array([s[by] == key for s in segments], dtype=bool)
        per_seg = np.zeros(len(segments))
        for key in sorted(values):
            v = float(values[key])
            if not np.isfinite(v) or not lever.min <= v <= lever.max:
                raise RequestError(
                    "lever value out of range",
                    lever=lid,
                    key=key,
                    value=v,
                    min=lever.min,
                    max=lever.max,
                )
            if key == ALL:
                mask = ~explicit
            else:
                mask = np.array([s[by] == key for s in segments], dtype=bool)
            per_seg[mask] = v
            items.append((lid, key, v, mask))
        arrays[lever.kind] *= 1 + per_seg
    lev = Levers(*(arrays[k] - 1 for k in _KINDS))
    return lev, items


def _fan(
    months: Sequence[date], horizon: Sequence[date], outcome: Any, history: np.ndarray
) -> tuple[FanMonth, ...]:
    """Monthly fan; ``history`` is the metric per baseline month, summed over the segments.

    The baseline shown is the history itself: the simulated baseline carries the noise of the
    draws, so its mean would differ from gold and move with every lever.
    """
    out = []
    for t, (m, h) in enumerate(zip(months, horizon, strict=True)):
        level = np.quantile(outcome.scenario[:, t], QUANTILES)
        change = np.quantile(outcome.delta[:, t], QUANTILES)
        out.append(
            FanMonth(
                month=h,
                baseline_month=m,
                baseline=float(history[t]),
                level={q: float(v) for q, v in zip(QUANTILES, level, strict=True)},
                change={q: float(v) for q, v in zip(QUANTILES, change, strict=True)},
                probability_positive=float((outcome.delta[:, t] > 0).mean()),
            )
        )
    return tuple(out)


def _price_bar_notice(
    catalog: Catalog, w: WhatIf, base: Baseline, fit: ElasticityFit, mask: np.ndarray
) -> str | None:
    """What to say about a price bar that moves the segments of ``mask``, if anything.

    Groups without rentals in the baseline do not count: the bar has no effect there.
    """
    rented = base.rented.sum(axis=1) > 0
    moved = {fit.groups[g] for g in np.unique(base.group[mask & rented])}
    unknown = sorted(moved & unmeasured_groups(fit))
    if not unknown:
        return None
    dimension = catalog.profile.dimensions[w.elasticity.group_by]
    names = ", ".join(dimension.value_text(g) for g in unknown)
    return (
        f"{dimension.label} {names}: the bar is a point estimate, because the data do not show how "
        "demand reacts to the price."
    )


def _tornado(
    catalog: Catalog,
    w: WhatIf,
    base: Baseline,
    model: Model,
    fit: ElasticityFit,
    segments: Sequence[Segment],
    use_elasticity: bool,
) -> tuple[TornadoBar, ...]:
    dims = catalog.profile.segment_by
    step = w.tornado_step
    raw = []
    for lid in sorted(w.levers):
        lever: Lever = w.levers[lid]
        keys = [ALL] if lever.by is None else sorted({s[dims.index(lever.by)] for s in segments})
        for key in keys:
            mask = (
                np.ones(len(segments), dtype=bool)
                if key == ALL
                else np.array([s[dims.index(lever.by or "")] == key for s in segments])
            )
            effects = []
            for sign in (-1, 1):
                arrays = {k: np.zeros(len(segments)) for k in _KINDS}
                arrays[lever.kind][mask] = sign * step
                lev = Levers(*(arrays[k] for k in _KINDS))
                effects.append(point_delta(base, lev, model, use_elasticity=use_elasticity))
            notice = (
                _price_bar_notice(catalog, w, base, fit, mask)
                if lever.kind == "price" and use_elasticity
                else None
            )
            raw.append((lid, key, effects[0], effects[1], notice))

    def spread(
        item: tuple[str, str, tuple[float, float | None], tuple[float, float | None], str | None],
    ) -> float:
        _, _, lo, hi, _ = item
        if lo[1] is not None and hi[1] is not None:
            return abs(hi[1] - lo[1])
        return abs(hi[0] - lo[0])

    ranked = sorted(raw, key=lambda it: (-spread(it), it[0], it[1]))
    return tuple(
        TornadoBar(
            lever=lid,
            key=key,
            low=-step,
            high=step,
            revenue_low=lo[0],
            revenue_high=hi[0],
            profit_low=lo[1],
            profit_high=hi[1],
            rank=r + 1,
            notice=notice,
        )
        for r, (lid, key, lo, hi, notice) in enumerate(ranked)
    )


def extrapolation_checks(
    w: WhatIf,
    base: Baseline,
    fit: ElasticityFit,
    items: Sequence[LeverItem],
) -> tuple[ExtrapolationCheck, ...]:
    """The price lever values of ``items`` against the price changes the model knows."""
    out = []
    for lid, key, value, mask in items:
        if w.levers[lid].kind != "price" or not mask.any():
            continue
        groups = np.unique(base.group[mask])
        low = float(fit.log_price_low[groups].max())
        high = float(fit.log_price_high[groups].min())
        out.append(
            ExtrapolationCheck(
                lever=lid,
                key=key,
                value=value,
                range_low=float(np.expm1(low)),
                range_high=float(np.expm1(high)),
                extrapolation=bool(not low <= np.log1p(value) <= high),
            )
        )
    return tuple(out)


def reaction_unmeasured(estimate: float, se: float) -> bool:
    """Whether the 95 % interval ``estimate -/+ 1.96 se`` contains 0 (bounds included).

    The data then do not show how demand reacts to the price.
    """
    return estimate - Z95 * se <= 0 <= estimate + Z95 * se


def unmeasured_groups(fit: ElasticityFit) -> frozenset[str]:
    """Elasticity groups whose reaction to the price the data do not show."""
    return frozenset(
        g
        for g, est, se in zip(fit.groups, fit.estimate, fit.se, strict=True)
        if reaction_unmeasured(float(est), float(se))
    )


def verdict_of(estimate: float, se: float, be: BreakEven) -> Verdict:
    """What the 95 % interval of an elasticity says about a price change.

    ``unmeasured``: the interval contains 0, so the data do not show how demand reacts, wherever
    the break-even is. ``undecided``: a break-even lies inside the interval. ``holds`` and
    ``fails``: the change gains, or loses, at every elasticity of the interval.
    """
    if reaction_unmeasured(estimate, se):
        return "unmeasured"
    low, high = estimate - Z95 * se, estimate + Z95 * se
    if any(low <= c <= high for c in be.crossings):
        return "undecided"
    flipped = sum(c < estimate for c in be.crossings) % 2 == 1
    return "holds" if bool(be.gains_below) != flipped else "fails"


def _robustness(
    base: Baseline, levers: Levers, model: Model, fit: ElasticityFit
) -> tuple[tuple[Robustness, ...], list[str]]:
    """One entry per group with a price change, and the groups with several different ones."""
    out, mixed = [], []
    for j in np.unique(base.group[levers.price != 0]):
        prices = np.unique(levers.price[base.group == j])
        if prices.size != 1:
            mixed.append(fit.groups[j])
            continue
        be = price_break_even(base, levers, model, int(j))
        if be.gains_below is None:
            continue  # nothing was rented: the change has no effect
        est, se = float(fit.estimate[j]), float(fit.se[j])
        verdict = verdict_of(est, se, be)
        nearest = min((abs(c - est) for c in be.crossings), default=None)
        out.append(
            Robustness(
                group=fit.groups[j],
                price_change=float(prices[0]),
                effect=price_effect(base, levers, model, int(j), est),
                break_even=be,
                verdict=verdict,
                margin_se=None
                if nearest is None or se == 0 or verdict == "unmeasured"
                else nearest / se,
            )
        )
    return tuple(out), mixed


def unmeasured_of(entries: Sequence[Robustness]) -> Unmeasured | None:
    """The unmeasured groups of the robustness entries, and whether they lead the price effect.

    ``None`` without entries (no price lever, or elasticity off) and without an unmeasured
    group: the absence of a verdict must not read as "measured". ``leading`` needs a nonzero sum
    of absolute effects. Groups with mixed prices have no entry and are not in the sum.
    """
    groups = tuple(e.group for e in entries if e.verdict == "unmeasured")
    if not groups:
        return None
    total = sum(abs(e.effect) for e in entries)
    share = sum(abs(e.effect) for e in entries if e.verdict == "unmeasured")
    return Unmeasured(groups, total > 0 and 2 * share >= total)


def reach_notices(kinds: Collection[str], *, capped: bool) -> tuple[Notice, ...]:
    """What the model does not check, for the kinds of lever that a request moves.

    Only price levers are compared with history. Capacity has a second limit: demand does not
    react to it, so below the cap a smaller capacity only saves its cost (ADR-0016).
    """
    out = []
    if set(kinds) & {"demand", "capacity", "cost"}:
        out.append(
            Notice(
                "no_observed_range",
                "Demand, capacity and cost levers have no observed range: nothing checks how "
                "far they can go.",
            )
        )
    if "capacity" in kinds and capped:
        out.append(
            Notice(
                "capacity_keeps_demand",
                "Demand does not react to capacity here: no demand is lost until utilization "
                "reaches its cap, so the saving of a smaller capacity is an upper limit.",
            )
        )
    return tuple(out)


def profile_notices(w: WhatIf) -> tuple[Notice, ...]:
    """The profile's own caveat on the estimated reaction to the price, if it has one."""
    return () if w.notice is None else (Notice("observed_prices", w.notice),)


@dataclass(frozen=True)
class Prepared:
    """A request turned into engine inputs, before anything is simulated.

    Attributes:
        period: The baseline months.
        base: Baseline arrays, one row per segment of ``segments``.
        levers: Lever values per segment, all levers of the request combined.
        items: ``(lever, key, value, segment mask)`` per value of the request.
        model: Elasticities with the capacity cap of the profile.
        queries: Queries of the baseline (the fit has its own).
    """

    period: Period
    base: Baseline
    segments: tuple[Segment, ...]
    levers: Levers
    items: tuple[LeverItem, ...]
    model: Model
    queries: tuple[Query, ...]
    notices: tuple[Notice, ...]


def engine_model(catalog: Catalog, fit: ElasticityFit) -> Model:
    """The fit as an engine model, with the utilisation cap when the profile has one."""
    w = whatif_def(catalog)
    cap_on = catalog.profile.capabilities.capacity_cap and w.capacity is not None
    return Model(fit.estimate, fit.cov, fit.sigma, w.u_cap if cap_on else None)


def prepare_scenario(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: WhatIfRequest, model: FittedModel
) -> Prepared:
    """Read the baseline and resolve the levers of a request (used by every What-If view).

    Raises:
        RequestError: for a profile without What-If, an unknown lever or key, a value out of
            range, or a bad filter.
    """
    w = whatif_def(catalog)
    _, end = months_available(con, catalog)
    period = Period(add_months(end, -w.baseline_months), end)
    base, segments, queries, notices = read_baseline(
        con, catalog, w, period, request.filters, model.fit.groups
    )
    if not segments:
        raise RequestError("no data for the filters", filters=dict(request.filters))
    levers, items = lever_values(catalog, w, request, segments, model.segments)
    return Prepared(
        period=period,
        base=base,
        segments=segments,
        levers=levers,
        items=tuple(items),
        model=engine_model(catalog, model.fit),
        queries=tuple(queries),
        notices=tuple(notices),
    )


def simulate_scenario(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    request: WhatIfRequest,
    model: FittedModel,
    *,
    salt: str = "",
) -> WhatIfResult:
    """Monte Carlo of a scenario against the baseline (KB §4.3).

    ``salt`` (e.g. the data version) enters the seed together with the profile id, the
    selected segments and the lever values, so the same scenario on the same data always gives
    the same result and two selections never share draws.

    Raises:
        RequestError: for a profile without What-If, an unknown lever or key, a value out of
            range, or a bad filter.
    """
    w = whatif_def(catalog)
    p = prepare_scenario(con, catalog, request, model)
    base, segments, levers, items = p.base, p.segments, p.levers, p.items
    notices = list(p.notices)
    seed = scenario_seed(
        levers,
        n_draws=w.n_draws,
        use_elasticity=request.use_elasticity,
        salt="|".join([catalog.profile.id, salt, *("/".join(seg) for seg in segments)]),
    )
    sim = simulate(
        base,
        levers,
        p.model,
        n_draws=w.n_draws,
        seed=seed,
        use_elasticity=request.use_elasticity,
    )
    d_rev, d_profit = point_delta(base, levers, p.model, use_elasticity=request.use_elasticity)
    months = months_of(p.period)
    horizon = [add_months(m, 12) for m in months]
    revenue = OutcomeSummary(float(base.revenue.sum()), d_rev, summarize(sim.revenue.total_delta))
    profit = None
    fan_profit = None
    if sim.profit is not None and d_profit is not None:
        history = history_profit(base)
        profit = OutcomeSummary(float(history.sum()), d_profit, summarize(sim.profit.total_delta))
        fan_profit = _fan(months, horizon, sim.profit, history.sum(axis=0))
    checks = extrapolation_checks(w, base, model.fit, items) if request.use_elasticity else ()
    idle = [f"{lid}:{key}" for lid, key, _, mask in items if not mask.any()]
    if idle:
        notices.append(
            Notice(
                "lever_outside_filter",
                "Lever values that apply to no segment of the selection have no effect.",
                {"levers": idle},
            )
        )
    robust, mixed = (
        _robustness(base, levers, p.model, model.fit) if request.use_elasticity else ((), [])
    )
    if mixed:
        notices.append(
            Notice(
                "robustness_mixed_prices",
                "Groups whose segments get different price changes have no single break-even.",
                {"groups": mixed},
            )
        )
    if not request.use_elasticity:
        notices.append(Notice("elasticity_off", "Demand does not respond to price."))
    if any(c.extrapolation for c in checks):
        notices.append(
            Notice(
                "extrapolation_risk",
                "A price lever is outside the price changes the model was estimated on.",
                {"levers": [f"{c.lever}:{c.key}" for c in checks if c.extrapolation]},
            )
        )
    moved = {w.levers[lid].kind for lid, _, v, mask in items if v != 0 and mask.any()}
    notices.extend(reach_notices(moved, capped=p.model.u_cap is not None))
    if request.use_elasticity:
        notices.extend(profile_notices(w))
    return WhatIfResult(
        profile=catalog.profile.id,
        request=request,
        seed=seed,
        n_draws=w.n_draws,
        u_cap=p.model.u_cap,
        baseline_months=tuple(months),
        horizon=tuple(horizon),
        dimensions=tuple(catalog.profile.segment_by),
        segments=segments,
        revenue=revenue,
        profit=profit,
        fan_revenue=_fan(months, horizon, sim.revenue, base.revenue.sum(axis=0)),
        fan_profit=fan_profit,
        tornado=_tornado(catalog, w, base, p.model, model.fit, segments, request.use_elasticity),
        extrapolation=checks,
        robustness=robust,
        unmeasured=unmeasured_of(robust),
        elasticity=model.fit,
        model_window=model.window,
        notices=tuple(notices),
        queries=(model.query, *p.queries),
    )


def history_profit(base: Baseline) -> np.ndarray:
    """Profit per segment and baseline month: revenue minus the costs the split reproduces."""
    assert base.unit_cost is not None and base.revenue_share is not None
    assert base.fixed_rate is not None and base.other_cost is not None
    costs = (
        base.unit_cost * base.rented
        + base.revenue_share * base.revenue
        + base.other_cost
        + base.fixed_rate * base.available
    )
    profit: np.ndarray = base.revenue - costs
    return profit
