"""Fluid mode: noise-free expectation of the model, demand-scale solver, ``expected_gold``.

The stochastic simulation replaces every random draw of this model by a sample; here each draw
is replaced by its expectation and capacity is applied as ``starts = min(demand, U_cap *
available / E[days])``. The solver bisects the global demand scale until mean utilisation hits
the tier target; it never draws random numbers. Everything is computed in floats (UAH) because
these are expectations, and only the final monthly sums are rounded to integer cents.

Occupancy: a booking starting on day ``d`` occupies ``w[j]`` vehicle-days on day ``d + j``,
with ``w[0]`` the share of the pickup day after the pickup hour and ``w[D]`` the share of the
return day before the return hour, so ``sum(w) = E[D]``. Revenue is prorated by the same weights
(KB 3.10 proration); the per-rental cost is recognised on the pickup day (assumption A-003).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

import numpy as np
import pyarrow as pa
from numpy.typing import NDArray
from scipy import stats
from scipy.special import gammaincc, gammaln

from kpitree.common.errors import ConfigError
from kpitree.contracts.schemas import EXPECTED_GOLD, MONEY
from kpitree.generator.arrow_utils import date32, decimal_from_int
from kpitree.generator.config import GeneratorConfig
from kpitree.generator.costs import CostSeries, build_costs
from kpitree.generator.world import BP, World, build_tariffs, build_world, event_branches

# Decimals kept of a stored expectation. The last bits of a float depend on the CPU (BLAS kernel,
# SIMD) and on the math library of the operating system; storing them would give the same run
# another content hash on another machine (ADR-0006).
EXPECTATION_DECIMALS = 6

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


def portable(values: FloatArray) -> FloatArray:
    """Round expectations to ``EXPECTATION_DECIMALS``, dropping machine-dependent noise."""
    # Adding 0.0 turns -0.0 into 0.0, which has other bytes.
    return np.asarray(np.round(values, EXPECTATION_DECIMALS) + 0.0, dtype=np.float64)


@dataclass(frozen=True)
class Distributions:
    """Discrete distributions shared by the fluid model and the simulation."""

    lead_hour_pmf: FloatArray  # P(lead = h hours), h = 0..H (H = max_lead_days * 24)
    lead_day_pmf: FloatArray  # P(floor(lead / 24h) = k), k = 0..max_lead_days
    cancel_by_lead_hour: FloatArray  # P(cancel | lead = h hours)
    p_cancel: float  # E[P(cancel | lead)]
    p_active: float  # share of requests that become completed rentals
    duration_days: IntArray  # 1..max
    duration_pmf: FloatArray
    mean_days: float  # E[D]
    mean_rented_days: float  # E[D] + E[return delta] / 24
    occupancy_weights: FloatArray  # w[j], j = 0..max
    promo_mean: float  # expected price reduction from promotions


def lead_clip_bounds(cfg: GeneratorConfig) -> tuple[int, int]:
    """Lead time bounds in hours: ``(minimum, maximum)``."""
    return 2, cfg.model.max_lead_days * 24


def cancel_probability(cfg: GeneratorConfig, lead_hours: FloatArray) -> FloatArray:
    """Logistic cancellation probability as a function of the lead time in hours."""
    cal = cfg.calibration.cancellation
    z = cal.intercept + cal.slope * np.log1p(lead_hours / 24.0)
    return np.asarray(1.0 / (1.0 + np.exp(-z)), dtype=np.float64)


def build_distributions(cfg: GeneratorConfig) -> Distributions:
    """Derive pmfs from the configuration (exactly the laws the simulation samples from)."""
    lo, hi = lead_clip_bounds(cfg)
    lt = cfg.calibration.lead_time
    mu, sigma = np.log(lt.median_days * 24.0), lt.sigma
    hours = np.arange(hi + 1)
    edges = stats.norm.cdf((np.log(np.maximum(hours + 1, 1)) - mu) / sigma)
    pmf = np.zeros(hi + 1)
    pmf[lo] = edges[lo]  # everything below lo+1 hours is clipped up to lo
    pmf[lo + 1 : hi] = edges[lo + 1 : hi] - edges[lo:-1][: hi - lo - 1]
    pmf[hi] = 1.0 - stats.norm.cdf((np.log(hi) - mu) / sigma)
    pmf /= pmf.sum()
    day_pmf = np.add.reduceat(pmf, np.arange(0, hi + 1, 24))
    cancel_h = cancel_probability(cfg, hours.astype(np.float64))
    p_cancel = float(pmf @ cancel_h)

    dcfg = cfg.model.duration
    p = dcfg.extra_size / (dcfg.extra_size + dcfg.extra_mean)
    days = np.arange(dcfg.min_days, dcfg.max_days + 1)
    dpmf = stats.nbinom.pmf(days - 1, dcfg.extra_size, p)
    dpmf[-1] += 1.0 - dpmf.sum()  # clip the tail onto max_days
    mean_days = float(days @ dpmf)

    rd = cfg.model.return_delta_hours
    delta = float(np.dot(rd.values, rd.weights))
    hp = cfg.calibration.hourly_probs()
    pickup_frac = float(hp @ (np.arange(24) + 29.5 / 60.0)) / 24.0  # mean share of day elapsed
    q0 = 1.0 - pickup_frac
    weights = np.zeros(dcfg.max_days + 1)
    weights[0] = q0
    survival = 1.0 - np.cumsum(dpmf)  # P(D > d) for d = min_days..max_days
    for j in range(1, dcfg.max_days + 1):
        p_gt = survival[j - dcfg.min_days] if j >= dcfg.min_days else 1.0
        p_eq = dpmf[j - dcfg.min_days] if j >= dcfg.min_days else 0.0
        weights[j] = p_gt + (1.0 - q0) * p_eq

    promo = cfg.model.promo
    promo_mean = (1.0 - promo.share_without) * (promo.min_pct + promo.max_pct) / 200.0
    return Distributions(
        lead_hour_pmf=pmf,
        lead_day_pmf=day_pmf,
        cancel_by_lead_hour=cancel_h,
        p_cancel=p_cancel,
        p_active=(1.0 - p_cancel) * (1.0 - cfg.model.no_show_rate),
        duration_days=days,
        duration_pmf=dpmf,
        mean_days=mean_days,
        mean_rented_days=mean_days + delta / 24.0,
        occupancy_weights=weights,
        promo_mean=promo_mean,
    )


@dataclass(frozen=True)
class Volumes:
    """Expected physical flows per segment and day (shape ``(S, n_days)``)."""

    requests: FloatArray
    starts: FloatArray  # completed rentals starting that day
    available: FloatArray  # in-service vehicle-days
    rented: FloatArray  # rented vehicle-days that day (prorated)
    lost: FloatArray


@dataclass(frozen=True)
class Money:
    """Expected money per segment and day in UAH (shape ``(S, n_days)``)."""

    revenue: FloatArray
    variable: FloatArray
    fixed: FloatArray


def base_demand(world: World) -> FloatArray:
    """Demand per unit of scale: ``veh0 * demand_factor^(1-e) * drivers * events * price``."""
    cfg = world.cfg
    exponent = cfg.model.fleet_branch_weight_exponent
    dfac = np.array([b.demand_factor ** (1.0 - exponent) for b in world.branches])[world.seg_branch]
    price = world.price_cents[:, world.pad :].astype(np.float64)
    price_term = (price / world.price_initial_cents[:, None]) ** world.elasticity[:, None]
    unit = (world.veh0 * dfac)[:, None] * world.demand_base[None, :] * world.event_mult
    return np.asarray(unit * price_term, dtype=np.float64)


def erlang_b(servers: FloatArray, offered: FloatArray) -> FloatArray:
    """Erlang-B blocking probability, continuous in the number of servers.

    Uses ``B(n, a) = a^n e^-a / n! / Q(n + 1, a)`` with the regularised upper incomplete gamma
    function ``Q``. The loss system is insensitive to the shape of the holding-time distribution,
    which is why it matches the simulation (a request is lost when no vehicle of its segment is
    free) without any hand-tuned correction. Where the closed form underflows the fluid limit
    ``max(0, 1 - n / a)`` is used.
    """
    n, a = np.broadcast_arrays(np.asarray(servers, dtype=float), np.asarray(offered, dtype=float))
    out = np.zeros(n.shape)
    live = (a > 0) & (n > 0)
    nn, aa = n[live], a[live]
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        tail = gammaincc(nn + 1.0, aa)
        value = np.exp(nn * np.log(aa) - aa - gammaln(nn + 1.0)) / tail
    bad = ~np.isfinite(value) | (tail <= 0.0)
    value = np.where(bad, np.maximum(0.0, 1.0 - nn / aa), value)
    out[live] = np.clip(value, 0.0, 1.0)
    out[(a > 0) & (n <= 0)] = 1.0
    return out


def volumes(world: World, dist: Distributions, scale: float, unit: FloatArray) -> Volumes:
    """Expected flows for a given global demand ``scale``."""
    cfg = world.cfg
    requests = scale * unit
    available = world.fleet_plan * (1.0 - cfg.model.maintenance.assumed_share)
    demand_active = requests * dist.p_active
    blocking = erlang_b(available, demand_active * dist.mean_days)
    starts = demand_active * (1.0 - blocking)
    rented = np.zeros_like(starts)
    w = dist.occupancy_weights
    for j in range(len(w)):
        if j >= starts.shape[1]:
            break
        rented[:, j:] += starts[:, : starts.shape[1] - j] * w[j]
    return Volumes(requests, starts, available, rented, demand_active - starts)


def utilisation(vol: Volumes) -> float:
    """Mean utilisation: rented vehicle-days over available vehicle-days."""
    return float(vol.rented.sum() / vol.available.sum())


def solve_scale(world: World, dist: Distributions, unit: FloatArray) -> float:
    """Bisect (in log space) the demand scale so that mean utilisation equals the tier target.

    Raises:
        ConfigError: the target is unreachable under the capacity cap.
    """
    cfg = world.cfg
    target = cfg.target_utilization
    lo, hi = 1e-5, 1e2
    if utilisation(volumes(world, dist, hi, unit)) < target:
        raise ConfigError(
            "target utilisation is unreachable with the planned fleet",
            target=target,
        )
    for _ in range(cfg.model.solver.max_iter):
        mid = float(np.sqrt(lo * hi))
        u = utilisation(volumes(world, dist, mid, unit))
        if abs(u - target) < cfg.model.solver.tolerance * 0.1:
            return mid
        if u < target:
            lo = mid
        else:
            hi = mid
    return float(np.sqrt(lo * hi))


def lead_averaged_price(world: World, dist: Distributions) -> FloatArray:
    """Expected tariff (UAH/day) on the booking date, averaged over the lead-time pmf."""
    pad, n = world.pad, world.n_days
    out = np.zeros((world.n_segments, n))
    for k, pk in enumerate(dist.lead_day_pmf):
        if pk == 0.0:
            continue
        out += pk * world.price_cents[:, pad - k : pad - k + n]
    return out / 100.0


def money(world: World, dist: Distributions, vol: Volumes, costs: CostSeries) -> Money:
    """Expected revenue and costs in UAH, prorated by day with the occupancy weights."""
    pad, n = world.pad, world.n_days
    avg_price = lead_averaged_price(world, dist)
    start_value = vol.starts * avg_price * (1.0 - dist.promo_mean)
    revenue = np.zeros_like(start_value)
    w = dist.occupancy_weights
    for j in range(min(len(w), n)):
        revenue[:, j:] += start_value[:, : n - j] * w[j]
    var_cost = vol.starts * costs.variable_cents[:, pad:] / 100.0
    var_cost = var_cost + revenue * costs.maintenance_bp[:, pad:] / BP
    fixed = vol.available * (costs.dpu_cents[:, pad:] + costs.overhead_cents[:, pad:]) / 100.0
    return Money(revenue, var_cost, fixed)


def solve_overhead(
    world: World, dist: Distributions, vol: Volumes, zero_overhead_costs: CostSeries
) -> IntArray:
    """Year-0 overhead per available vehicle-day (cents) per segment, hitting each class's margin.

    For class ``c`` the budget over the baseline window is ``revenue * (1 - margin) -
    variable - depreciation``; it is spread over available vehicle-days weighted by the branch
    price factor.

    Raises:
        ConfigError: the depreciation alone exceeds the budget of a class.
    """
    cfg = world.cfg
    base_days = int(world.month_start[cfg.baseline_months])
    m = money(world, dist, vol, zero_overhead_costs)
    sl = slice(0, base_days)
    # Overhead per available day follows revenue per available day: price factor x demand per
    # vehicle, so branch types keep similar margins and G6 stands out as the anomaly.
    exponent = cfg.model.fleet_branch_weight_exponent
    pf = np.array([b.price_factor * b.demand_factor ** (1.0 - exponent) for b in world.branches])[
        world.seg_branch
    ]
    overhead = np.zeros(world.n_segments, dtype=np.int64)
    for c, spec in enumerate(cfg.domain.classes):
        sel = world.seg_class == c
        revenue = m.revenue[sel, sl].sum()
        spent = m.variable[sel, sl].sum() + m.fixed[sel, sl].sum()  # fixed = dpu only here
        budget = revenue * (1.0 - spec.target_margin) - spent
        weight = float((vol.available[sel, sl].sum(axis=1) * pf[sel]).sum())
        per_day = budget / weight if weight > 0 else -1.0
        if per_day <= 0:
            raise ConfigError(
                "cannot reach the target margin: depreciation and variable costs exceed budget",
                class_id=spec.class_id,
                target_margin=spec.target_margin,
            )
        overhead[sel] = np.round(per_day * pf[sel] * 100).astype(np.int64)
    return overhead


def monthly(world: World, arr: FloatArray) -> FloatArray:
    """Sum a ``(S, n_days)`` array over calendar months, shape ``(S, months)``."""
    return np.asarray(np.add.reduceat(arr, world.month_start[:-1], axis=1), dtype=np.float64)


@dataclass(frozen=True)
class Model:
    """A fully solved model: world, distributions, scale, costs and expected flows."""

    world: World
    dist: Distributions
    scale: float
    unit: FloatArray
    costs: CostSeries
    vol: Volumes
    cash: Money
    notes: tuple[str, ...]

    @property
    def utilisation(self) -> float:
        return utilisation(self.vol)

    @property
    def completed_bookings(self) -> float:
        return float(self.vol.starts.sum())

    def profit_cents(self) -> IntArray:
        """Monthly profit per segment in cents, ``(S, months)``."""
        return self._cents("revenue") - self._cents("variable") - self._cents("fixed")

    def _cents(self, which: str) -> IntArray:
        return np.round(monthly(self.world, getattr(self.cash, which)) * 100).astype(np.int64)


def _solve(
    world: World, dist: Distributions
) -> tuple[float, FloatArray, CostSeries, Volumes, Money]:
    unit = base_demand(world)
    scale = solve_scale(world, dist, unit)
    vol = volumes(world, dist, scale, unit)
    zero = build_costs(world, np.zeros(world.n_segments, dtype=np.int64))
    overhead = solve_overhead(world, dist, vol, zero)
    costs = build_costs(world, overhead)
    return scale, unit, costs, vol, money(world, dist, vol, costs)


def _negative_margin_in_campaign(model_cash: Money, world: World, vol: Volumes) -> bool:
    cfg = world.cfg
    g6 = cfg.events.G6
    c = [spec.class_id for spec in cfg.domain.classes].index(g6.class_id)
    segs = [b * world.n_classes + c for b in event_branches(world.branches, cfg)["G6"]]
    months = slice(g6.month_from - 1, g6.month_to)
    profit = (
        monthly(world, model_cash.revenue)
        - monthly(world, model_cash.variable)
        - monthly(world, model_cash.fixed)
    )
    revenue = monthly(world, model_cash.revenue)
    return bool(((profit[segs][:, months] < 0) & (revenue[segs][:, months] > 0)).any()) and bool(
        vol.starts.sum() > 0
    )


def solve_model(cfg: GeneratorConfig, seed: int) -> Model:
    """Build the world and solve scale, overheads and the G6 campaign depth.

    G6 must produce a Volume Trap (negative margin in a campaign segment-month). Starting from
    the configured depth the discount is deepened in steps of 0.05 down to
    ``min_price_factor``; the chosen depth is recorded in ``notes`` and ground truth.
    """
    dist = build_distributions(cfg)
    world = build_world(cfg, seed)
    notes: list[str] = []
    ev = cfg.events.G6
    factor = ev.price_factor
    tried: list[float] = []
    while True:
        tried.append(round(factor, 4))
        scale, unit, costs, vol, cash = _solve(world, dist)
        if _negative_margin_in_campaign(cash, world, vol):
            break
        nxt = round(factor - 0.05, 4)
        if nxt < ev.min_price_factor - 1e-9:
            notes.append(
                f"G6: no negative margin reached down to factor {tried[-1]} "
                f"(tried {tried}); kept the deepest discount"
            )
            break
        factor = nxt
        price, initial, _ = build_tariffs(
            cfg, world.branches, world.month_of_day, world.n_days, seed, factor
        )
        world = replace(world, price_cents=price, price_initial_cents=initial, g6_factor=factor)
    if tried[-1] != ev.price_factor:
        notes.append(
            f"G6 discount deepened from factor {ev.price_factor} to {tried[-1]} (tried {tried})"
        )
    return Model(world, dist, scale, unit, costs, vol, cash, tuple(notes))


def expected_gold_table(model: Model) -> pa.Table:
    """The ``expected_gold`` table: monthly expectation per class and branch."""
    w = model.world
    months = w.cfg.months
    s_idx = np.repeat(np.arange(w.n_segments), months)
    m_idx = np.tile(np.arange(months), w.n_segments)
    fleet = np.add.reduceat(w.fleet_plan, w.month_start[:-1], axis=1) / np.diff(w.month_start)
    cancelled = model.vol.requests * (1.0 - model.dist.p_active)
    revenue = model._cents("revenue")
    variable = model._cents("variable")
    fixed = model._cents("fixed")

    def flat(a: FloatArray | IntArray) -> NDArray[np.float64]:
        return np.asarray(a, dtype=np.float64)[s_idx, m_idx]

    def expectation(a: FloatArray) -> pa.Array:
        return pa.array(portable(flat(a)), type=pa.float64())

    first_days = np.array(
        [(w.month_label(int(m)) - w.cfg.start_date).days + w.start_day for m in range(months)],
        dtype=np.int64,
    )
    arrays = {
        "period": date32(first_days[m_idx]),
        "class_id": pa.array([w.class_ids[int(c)] for c in w.seg_class[s_idx]]),
        "branch_id": pa.array([w.branches[int(b)].branch_id for b in w.seg_branch[s_idx]]),
        "fleet_count": expectation(fleet),
        "available_days": expectation(monthly(w, model.vol.available)),
        "rented_days": expectation(monthly(w, model.vol.rented)),
        "requests": expectation(monthly(w, model.vol.requests)),
        "bookings_count": expectation(monthly(w, model.vol.starts)),
        "cancelled_count": expectation(monthly(w, cancelled)),
        "lost_demand": expectation(monthly(w, model.vol.lost)),
        "revenue": decimal_from_int(flat(revenue).astype(np.int64), MONEY),
        "variable_costs": decimal_from_int(flat(variable).astype(np.int64), MONEY),
        "fixed_costs": decimal_from_int(flat(fixed).astype(np.int64), MONEY),
        "profit": decimal_from_int(
            (flat(revenue) - flat(variable) - flat(fixed)).astype(np.int64), MONEY
        ),
    }
    return pa.table(arrays, schema=EXPECTED_GOLD.schema)


def money_to_decimal(cents: int) -> Decimal:
    """Convert integer cents to ``Decimal`` (for JSON and logs)."""
    return Decimal(cents) / 100
