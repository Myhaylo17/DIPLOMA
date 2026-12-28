"""Scenario backtest service: would the What-If model have predicted a period we know (ADR-0022 F4).

The horizon is a run of whole months. The elasticity is fitted on the months before it
(``fit_model(until=horizon.start)``), so the horizon reaches the forecast only through the replayed
levers: the realised price change and capacity change of each lever key, measured between a base
(the same months a year earlier, else the months right before) and the horizon. A second fit that
includes the horizon (``until=horizon.end``) is used only to explain the error, as the hindsight
elasticity of the attribution. Both fits ignore the filters, like the simulator.

Replayed levers, per key of the lever's dimension (``"*"`` without one):

    p_k = sum P1 R0 / sum P0 R0 - 1     over the cells of k with rented days in both periods
    f_k = sum A1 / sum A0 - 1           over the cells of k

The forecast, the split of the error and the error measures are in :mod:`kpitree.engine.backtest`.
Units: money for revenue and profit, fractions for lever values, WAPE and bias, elasticity
(dimensionless) for the model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

import duckdb
import numpy as np

from kpitree.common.errors import EngineError, RequestError
from kpitree.engine.backtest import attribute, bias, predict, term_values, wape
from kpitree.engine.composite import CompositeDecomposition
from kpitree.engine.elasticity import TimeEffects
from kpitree.engine.lmdi import Array
from kpitree.engine.whatif import Baseline, Levers, scenario_seed, simulate
from kpitree.metrics.decomposition import Notice
from kpitree.metrics.models import Catalog, Lever, WhatIf
from kpitree.metrics.sql import Period, Query, check_coverage
from kpitree.metrics.whatif import (
    ALL,
    Z95,
    FittedModel,
    Segment,
    add_months,
    engine_model,
    fit_model,
    history_profit,
    months_available,
    months_of,
    profile_notices,
    read_baseline,
    whatif_def,
)

MIN_MONTHS = 4  # complete months of data the backtest needs
MIN_TRAINING = 3  # months before the horizon
MAX_HORIZON = 12  # the base must not overlap the horizon
_SLIDER_FLOOR = -1 + 1e-9  # Levers needs values above -1
_INTERVAL = (0.05, 0.95)
NOMINAL_COVERAGE = 0.9  # the distance between the two percentiles of the interval

TERM_LABELS = {
    "volume": "Volume and capacity",
    "price": "Price and reaction to price",
    "cost_drift": "Cost rates",
    "entry_exit": "Entry and exit",
}
Output = Literal["revenue", "profit"]
# The fit on the months before a day, or on every complete month for ``None``.
ModelSource = Callable[[date | None], FittedModel]


@dataclass(frozen=True)
class TermRow:
    """A component of actual minus forecast."""

    id: str
    label: str
    value: float


@dataclass(frozen=True)
class MonthRow:
    """One horizon month: forecast, actual and the 90 % interval of the forecast."""

    month: date
    base_month: date
    predicted: float
    actual: float
    low: float
    high: float

    @property
    def inside(self) -> bool:
        """The actual value lies in the interval."""
        return self.low <= self.actual <= self.high


@dataclass(frozen=True)
class OutcomeRow:
    """Forecast against actual of one output; ``predicted + terms + residual = actual``."""

    output: Output
    base: float
    predicted: float
    actual: float
    terms: tuple[TermRow, ...]
    wape: float | None
    wape_cells: float | None
    bias: float | None
    months: tuple[MonthRow, ...]

    @property
    def error(self) -> float:
        """Actual minus forecast."""
        return self.actual - self.predicted

    @property
    def residual(self) -> float:
        """Error minus the terms (rounding only)."""
        return self.error - sum(t.value for t in self.terms)

    @property
    def months_inside(self) -> int:
        """Months whose actual value lies inside the interval."""
        return sum(m.inside for m in self.months)

    @property
    def months_expected(self) -> float:
        """Months that would lie inside if the interval had its nominal coverage: ``0.9 n``."""
        return NOMINAL_COVERAGE * len(self.months)


@dataclass(frozen=True)
class LeverRow:
    """A realised change replayed as a lever (``value`` is ``None`` when it cannot be measured)."""

    lever: str
    label: str
    kind: Literal["price", "capacity"]
    key: str
    value: float | None
    outside_slider: bool
    extrapolated: bool | None


@dataclass(frozen=True)
class ElasticityRow:
    """Elasticity of a group known before the horizon and in hindsight, 95 % intervals."""

    group: str
    estimate: float
    low: float
    high: float
    hindsight: float
    hindsight_low: float
    hindsight_high: float

    @property
    def unmeasured(self) -> bool:
        """One of the intervals contains 0."""
        return self.low <= 0 <= self.high or self.hindsight_low <= 0 <= self.hindsight_high


@dataclass(frozen=True)
class GroupRow:
    """Revenue of one elasticity group over the horizon."""

    group: str
    predicted: float
    actual: float
    wape: float | None


@dataclass(frozen=True)
class BacktestDetail:
    """A replay that could be run."""

    base: Period
    training: Period
    season_matched: bool
    revenue: OutcomeRow
    profit: OutcomeRow | None
    levers: tuple[LeverRow, ...]
    elasticity: tuple[ElasticityRow, ...]
    groups: tuple[GroupRow, ...]
    segments: tuple[Segment, ...]
    seed: int
    n_draws: int
    u_cap: float | None
    queries: tuple[tuple[str, Query], ...]
    revenue_fit: CompositeDecomposition
    profit_fit: CompositeDecomposition | None

    @property
    def unmeasured(self) -> tuple[str, ...]:
        """Groups of the selection with an interval that contains 0."""
        return tuple(e.group for e in self.elasticity if e.unmeasured)


@dataclass(frozen=True)
class BacktestResult:
    """Outcome of a request: a replay, or the reason there is none."""

    horizon: Period | None
    message: str | None
    detail: BacktestDetail | None
    notices: tuple[Notice, ...]

    @property
    def status(self) -> Literal["ok", "insufficient_history"]:
        """``ok`` when there is a replay."""
        return "ok" if self.detail is not None else "insufficient_history"


def _months_between(first: date, end: date) -> int:
    return (end.year - first.year) * 12 + end.month - first.month


def resolve_horizon(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, requested: Period | None
) -> Period | None:
    """The requested horizon, or the last ``min(12, N // 3)`` of the ``N`` complete months.

    ``None`` when the horizon is not given and the data have fewer than 4 months.

    Raises:
        RequestError: if the requested horizon lies outside the data.
    """
    first, end = months_available(con, catalog)
    if requested is not None:
        check_coverage("monthly", first, add_months(end, -1), [requested])
        return requested
    n = _months_between(first, end)
    if n < MIN_MONTHS:
        return None
    return Period(add_months(end, -min(MAX_HORIZON, n // 3)), end)


def _insufficient(horizon: Period | None, message: str) -> BacktestResult:
    return BacktestResult(horizon, message, None, ())


def _align(
    b: Baseline, segs: Sequence[Segment], union: Sequence[Segment], group: np.ndarray
) -> Baseline:
    """The baseline on the union of segments, zeros where a segment has no rows."""
    pos = np.array([union.index(s) for s in segs], dtype=np.int64)
    shape = (len(union), b.available.shape[1])

    def put(a: Array | None) -> Array | None:
        if a is None:
            return None
        out = np.zeros(shape)
        out[pos] = a
        return out

    available, rented, revenue = put(b.available), put(b.rented), put(b.revenue)
    assert available is not None and rented is not None and revenue is not None
    return Baseline(
        group,
        available,
        rented,
        revenue,
        put(b.unit_cost),
        put(b.revenue_share),
        put(b.fixed_rate),
        put(b.other_cost),
    )


def _first_lever(w: WhatIf, kind: str) -> tuple[str, Lever] | None:
    return next(((i, lv) for i, lv in w.levers.items() if lv.kind == kind), None)


def _keys(lever: Lever, dims: Sequence[str], segments: Sequence[Segment]) -> list[str]:
    if lever.by is None:
        return [ALL]
    pos = dims.index(lever.by)
    return sorted({s[pos] for s in segments})


def _replay(
    catalog: Catalog,
    w: WhatIf,
    base: Baseline,
    actual: Baseline,
    segments: Sequence[Segment],
    fit: FittedModel,
) -> tuple[Levers, tuple[LeverRow, ...], list[str]]:
    """Realised price and capacity changes as levers, with the lever kinds the profile lacks."""
    dims = catalog.profile.segment_by
    n = len(segments)
    arrays = {"price": np.zeros(n), "capacity": np.zeros(n)}
    rows: list[LeverRow] = []
    missing: list[str] = []
    both = (base.rented > 0) & (actual.rented > 0)
    for kind in ("price", "capacity"):
        found = _first_lever(w, kind)
        if found is None:
            if kind == "price" or w.capacity is not None:  # what the data lack cannot change
                missing.append(kind)
            continue
        lid, lever = found
        for key in _keys(lever, dims, segments):
            if lever.by is None:
                mask = np.ones(n, dtype=bool)
            else:
                pos = dims.index(lever.by)
                mask = np.array([s[pos] == key for s in segments], dtype=bool)
            value: float | None
            if kind == "price":
                cells = both[mask]
                old = (base.price[mask] * base.rented[mask])[cells].sum()
                new = (actual.price[mask] * base.rented[mask])[cells].sum()
                value = float(new / old - 1) if old > 0 else None
            else:
                old = base.available[mask].sum()
                value = float(actual.available[mask].sum() / old - 1) if old > 0 else None
            if value is not None:
                arrays[kind][mask] = max(value, _SLIDER_FLOOR)
            extrapolated: bool | None = None
            if kind == "price":
                extrapolated = False
                if value is not None:
                    groups = np.unique(base.group[mask])
                    low = float(fit.fit.log_price_low[groups].max())
                    high = float(fit.fit.log_price_high[groups].min())
                    extrapolated = bool(not low <= np.log1p(max(value, _SLIDER_FLOOR)) <= high)
            rows.append(
                LeverRow(
                    lever=lid,
                    label=lever.label,
                    kind="price" if kind == "price" else "capacity",
                    key=key,
                    value=value,
                    outside_slider=value is not None and not lever.min <= value <= lever.max,
                    extrapolated=extrapolated,
                )
            )
    zeros = np.zeros(n)
    return Levers(arrays["price"], arrays["capacity"], zeros, zeros.copy()), tuple(rows), missing


def _baseline_period(first: date, horizon: Period) -> tuple[Period, bool] | None:
    """The same months a year earlier, else the months right before; ``None`` without data."""
    h = _months_between(horizon.start, horizon.end)
    year = add_months(horizon.start, -12)
    if year >= first:
        return Period(year, add_months(horizon.end, -12)), True
    before = add_months(horizon.start, -h)
    if before >= first:
        return Period(before, horizon.start), False
    return None


def _outcome(
    output: Output,
    base_total: float,
    predicted: Array,
    actual: Array,
    comp: CompositeDecomposition,
    months: Sequence[date],
    base_months: Sequence[date],
    band: tuple[Array, Array],
    *,
    has_capacity: bool,
) -> OutcomeRow:
    terms = term_values(comp)
    labels = TERM_LABELS if has_capacity else {**TERM_LABELS, "volume": "Volume"}
    ids = ["volume", "price", *(["cost_drift"] if output == "profit" else [])]
    if terms["entry_exit"] != 0:
        ids.append("entry_exit")
    p_month, a_month = predicted.sum(axis=0), actual.sum(axis=0)
    return OutcomeRow(
        output=output,
        base=base_total,
        predicted=float(predicted.sum()),
        actual=float(actual.sum()),
        terms=tuple(TermRow(t, labels[t], terms[t]) for t in ids),
        wape=wape(p_month, a_month),
        wape_cells=wape(predicted.ravel(), actual.ravel()),
        bias=bias(p_month, a_month),
        months=tuple(
            MonthRow(
                m, bm, float(p_month[t]), float(a_month[t]), float(band[0][t]), float(band[1][t])
            )
            for t, (m, bm) in enumerate(zip(months, base_months, strict=True))
        ),
    )


def run_backtest(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    horizon: Period | None,
    filters: Mapping[str, Sequence[str]],
    *,
    salt: str = "",
    time_effects: TimeEffects = "period",
    models: ModelSource | None = None,
) -> BacktestResult:
    """Forecast ``horizon`` from what was known before it and split the error (module doc).

    ``salt`` (e.g. the content hash) enters the seed of the interval. ``time_effects`` other than
    the KB's ``"period"`` is for experiment E4 only, which compares the two models (A-025).
    ``models`` supplies the two fits, e.g. from a cache; without it both are estimated here, with
    ``time_effects``.

    Raises:
        RequestError: for a profile without What-If, a horizon outside the data, or a bad filter
            or a selection without rows.
    """
    w = whatif_def(catalog)
    first, end = months_available(con, catalog)
    n = _months_between(first, end)
    if horizon is None:
        return _insufficient(None, f"Fewer than {MIN_MONTHS} complete months of data.")
    check_coverage("monthly", first, add_months(end, -1), [horizon])
    if n < MIN_MONTHS:
        return _insufficient(horizon, f"Fewer than {MIN_MONTHS} complete months of data.")
    if _months_between(first, horizon.start) < MIN_TRAINING:
        return _insufficient(horizon, f"Fewer than {MIN_TRAINING} months before the horizon.")
    placed = _baseline_period(first, horizon)
    if placed is None:
        return _insufficient(horizon, "No base period: the data do not reach back far enough.")
    base_period, matched = placed
    if models is None:

        def models(until: date | None) -> FittedModel:
            return fit_model(con, catalog, time_effects, until=until)

    try:
        fit = models(horizon.start)
        # up to the end of the data it is the model of the simulator, fitted once for both
        hind = models(None if horizon.end >= end else horizon.end)
    except EngineError:
        return _insufficient(horizon, "The elasticities are not identified on these months.")
    groups = fit.fit.groups
    if any(g not in hind.fit.groups for g in groups):
        return _insufficient(
            horizon, "A group of the model is missing from the fit with hindsight."
        )
    try:
        b0, segs0, q0, n0 = read_baseline(con, catalog, w, base_period, filters, groups)
        b1, segs1, q1, n1 = read_baseline(con, catalog, w, horizon, filters, groups)
    except RequestError as exc:
        if exc.message.startswith("segments without"):
            return _insufficient(horizon, "A segment belongs to a group the model has not seen.")
        raise
    union = tuple(sorted({*segs0, *segs1}))
    if not union:
        raise RequestError("no data for the filters", filters=dict(filters))
    dims = catalog.profile.segment_by
    g_pos = dims.index(w.elasticity.group_by)
    group = np.array([groups.index(s[g_pos]) for s in union], dtype=np.int64)
    base, actual = _align(b0, segs0, union, group), _align(b1, segs1, union, group)
    model = engine_model(catalog, fit.fit)
    levers, lever_rows, missing = _replay(catalog, w, base, actual, union, fit)
    hindsight = np.array([hind.fit.estimate[hind.fit.groups.index(g)] for g in groups])

    revenue_c, profit_c = attribute(base, actual, levers, model, hindsight)
    pred = predict(base, levers, model)
    months, base_months = months_of(horizon), months_of(base_period)
    horizon_key = f"{horizon.start.isoformat()}..{horizon.end.isoformat()}"
    seed = scenario_seed(
        levers,
        n_draws=w.n_draws,
        use_elasticity=True,
        salt="|".join(
            [catalog.profile.id, salt, "backtest", horizon_key, *("/".join(s) for s in union)]
        ),
    )
    sim = simulate(base, levers, model, n_draws=w.n_draws, seed=seed)

    def band(scenario: Array) -> tuple[Array, Array]:
        low, high = np.quantile(scenario, _INTERVAL, axis=0)
        return low, high

    revenue = _outcome(
        "revenue",
        float(base.revenue.sum()),
        pred.revenue,
        actual.revenue,
        revenue_c,
        months,
        base_months,
        band(sim.revenue.scenario),
        has_capacity=w.capacity is not None,
    )
    profit = None
    if profit_c is not None and pred.profit is not None and sim.profit is not None:
        profit = _outcome(
            "profit",
            float(history_profit(base).sum()),
            pred.profit,
            history_profit(actual),
            profit_c,
            months,
            base_months,
            band(sim.profit.scenario),
            has_capacity=w.capacity is not None,
        )
    present = sorted({int(g) for g in group})
    se_f, se_h = np.sqrt(np.diag(fit.fit.cov)), np.sqrt(np.diag(hind.fit.cov))
    elasticity, group_rows = [], []
    for g in present:
        label = groups[g]
        j = hind.fit.groups.index(label)
        est, est_h = float(fit.fit.estimate[g]), float(hind.fit.estimate[j])
        elasticity.append(
            ElasticityRow(
                group=label,
                estimate=est,
                low=est - Z95 * float(se_f[g]),
                high=est + Z95 * float(se_f[g]),
                hindsight=est_h,
                hindsight_low=est_h - Z95 * float(se_h[j]),
                hindsight_high=est_h + Z95 * float(se_h[j]),
            )
        )
        rows = group == g
        p_g, a_g = pred.revenue[rows], actual.revenue[rows]
        group_rows.append(
            GroupRow(
                label, float(p_g.sum()), float(a_g.sum()), wape(p_g.sum(axis=0), a_g.sum(axis=0))
            )
        )
    detail = BacktestDetail(
        base=base_period,
        training=fit.window,
        season_matched=matched,
        revenue=revenue,
        profit=profit,
        levers=lever_rows,
        elasticity=tuple(elasticity),
        groups=tuple(group_rows),
        segments=union,
        seed=seed,
        n_draws=w.n_draws,
        u_cap=model.u_cap,
        queries=(
            ("elasticity_before", fit.query),
            ("elasticity_hindsight", hind.query),
            *((f"base_{i}", q) for i, q in enumerate(q0)),
            *((f"horizon_{i}", q) for i, q in enumerate(q1)),
        ),
        revenue_fit=revenue_c,
        profit_fit=profit_c,
    )
    notices = _notices(
        detail, missing, [*n0, *n1, *profile_notices(w)], has_capacity=w.capacity is not None
    )
    return BacktestResult(horizon, None, detail, notices)


def _notices(
    detail: BacktestDetail, missing: Sequence[str], read: Sequence[Notice], *, has_capacity: bool
) -> tuple[Notice, ...]:
    out = [
        Notice(
            "known_decisions",
            f"Prices{' and capacity' if has_capacity else ''} of the horizon are taken as known. "
            "The average price also reflects discounts and mix, not only decisions.",
        ),
        Notice(
            "no_trend",
            "The model has no trend: growth, inflation and events shared by all segments appear "
            "as volume.",
        ),
        Notice(
            "hindsight_estimate",
            "The split between volume and price uses an elasticity estimated with the horizon "
            "included. It is an estimate too.",
        ),
        Notice(
            "interval_scope",
            "The 90 % interval covers the elasticity and monthly noise, not a change of the "
            "market.",
        ),
    ]
    if detail.profit is not None:
        out.append(
            Notice(
                "frozen_cost_rates",
                "The forecast keeps the cost rates of the base: only prices and capacity are "
                "replayed. What the rates did since then is the term "
                f"'{TERM_LABELS['cost_drift']}' of the error.",
            )
        )
    if not detail.season_matched:
        out.append(
            Notice(
                "season_not_matched",
                "The base is the months right before the horizon, so the season is part of volume.",
            )
        )
    if detail.unmeasured:
        out.append(
            Notice(
                "unmeasured_groups",
                "For these groups an interval contains 0, so their split between volume and "
                "price is not reliable.",
                {"groups": list(detail.unmeasured)},
            )
        )
    unmeasurable = [f"{r.lever}:{r.key}" for r in detail.levers if r.value is None]
    if missing or unmeasurable:
        out.append(
            Notice(
                "levers_not_replayed",
                "Some realised changes could not be replayed: the profile has no lever of that "
                "kind, or the key has no cells to measure it from. They stay at 0.",
                {"kinds": list(missing), "levers": unmeasurable},
            )
        )
    outside = [f"{r.lever}:{r.key}" for r in detail.levers if r.extrapolated]
    if outside:
        out.append(
            Notice(
                "extrapolated_prices",
                "A realised price change is outside the range the model was estimated on.",
                {"levers": outside},
            )
        )
    merged: dict[str, Notice] = {}
    for n in read:  # base and horizon raise the same notices: one per code, cells added up
        known = merged.get(n.code)
        if known is None:
            merged[n.code] = n
        elif "cells" in n.context and "cells" in known.context:
            cells = int(str(known.context["cells"])) + int(str(n.context["cells"]))
            merged[n.code] = Notice(n.code, n.message, {**known.context, "cells": cells})
    return (*out, *merged.values())
