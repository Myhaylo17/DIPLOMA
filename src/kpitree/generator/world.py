"""The structural world: branches, segments, fleet plan, tariffs, cost versions, demand drivers.

Everything here is deterministic given ``(config, seed)`` and does not depend on bookings.
The stochastic simulation (``simulate``) and the noise-free fluid model (``fluid``) both read
this world, so they cannot disagree about prices, fleet or planted events.

Conventions: segment index ``s = branch_idx * n_classes + class_idx``; day index ``t`` counts
Kyiv calendar days from ``start_date`` (``t = 0``); price and cost arrays are padded with ``PAD``
days before the window so that bookings made before the window still find a tariff.
Money is integer cents; fractions of money are integer basis points (1/10000).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import ConfigError
from kpitree.generator.clock import KyivClock, days_since_epoch
from kpitree.generator.config import BRANCH_TYPES, BranchType, GeneratorConfig
from kpitree.generator.rng import make_stream

IntArray = NDArray[np.int64]
FloatArray = NDArray[np.float64]

BP: Final[int] = 10_000  # basis points per unit
ADDED, REMOVED, TRANSFERRED, RECLASSIFIED = 0, 1, 2, 3
EVENT_TYPE_NAMES: Final[tuple[str, ...]] = ("added", "removed", "transferred", "reclassified")
DAYS_PER_MONTH: Final[float] = 30.4375


@dataclass(frozen=True)
class Branch:
    branch_id: str
    name: str
    city: str
    branch_type: BranchType
    price_factor: float
    demand_factor: float


@dataclass(frozen=True)
class FleetPlan:
    """Planned fleet events, sorted by ``(day, sequence)``.

    ``prev_*`` is the segment before the event (``-1`` for ``added``); ``cls``/``br`` the segment
    after it (for ``removed`` the segment it leaves).
    """

    day: IntArray
    vehicle: IntArray
    kind: IntArray
    cls: IntArray
    br: IntArray
    prev_cls: IntArray
    prev_br: IntArray
    n_vehicles: int  # total vehicle ids ever used (ids are 1..n_vehicles)


@dataclass(frozen=True)
class World:
    cfg: GeneratorConfig
    seed: int
    clock: KyivClock
    start_day: int  # days since epoch of start_date
    n_days: int
    month_of_day: IntArray  # 0-based month index of each day
    month_start: IntArray  # day index of each month start, length months + 1
    class_ids: tuple[str, ...]
    branches: tuple[Branch, ...]
    n_classes: int
    n_branches: int
    n_segments: int
    seg_class: IntArray
    seg_branch: IntArray
    veh0: IntArray  # initial vehicles per segment
    plan: FleetPlan
    fleet_plan: FloatArray  # planned vehicles per segment and day, shape (S, n_days)
    price_cents: IntArray  # tariff per segment, shape (S, PAD + n_days)
    price_initial_cents: IntArray  # P_ref per segment
    demand_base: FloatArray  # season * weekday * holiday * trend per day, shape (n_days,)
    event_mult: FloatArray  # planted demand multipliers, shape (S, n_days)
    elasticity: FloatArray  # per segment
    g6_factor: float
    notes: tuple[str, ...]

    @property
    def pad(self) -> int:
        return pad_days(self.cfg)

    def month_label(self, m: int) -> date:
        """First day of 0-based month ``m``."""
        return add_months(self.cfg.start_date, m)


def pad_days(cfg: GeneratorConfig) -> int:
    """Days of tariff history before the window (covers the longest lead plus DST slack)."""
    return cfg.model.max_lead_days + 3


def add_months(d: date, months: int) -> date:
    """Return the first-of-month date ``months`` after ``d`` (``d`` must be a first of month)."""
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def _largest_remainder(weights: FloatArray, total: int) -> IntArray:
    """Apportion ``total`` units proportionally to ``weights`` (Hamilton method, stable)."""
    quotas = weights / weights.sum() * total
    base = np.floor(quotas).astype(np.int64)
    remainder = total - int(base.sum())
    order = np.argsort(-(quotas - base), kind="stable")
    base[order[:remainder]] += 1
    return base


def build_branches(cfg: GeneratorConfig) -> tuple[Branch, ...]:
    """Create branches ordered by type (airport, city_center, station, suburban)."""
    total = sum(cfg.branch_counts.get(t, 0) for t in BRANCH_TYPES)
    width = max(2, len(str(total)))
    out: list[Branch] = []
    cities = cfg.domain.cities
    for btype in BRANCH_TYPES:
        spec = cfg.domain.branch_types[btype]
        for _ in range(cfg.branch_counts.get(btype, 0)):
            i = len(out)
            city = cities[i % len(cities)]
            out.append(
                Branch(
                    branch_id=f"BR{i + 1:0{width}d}",
                    name=f"{city} {btype.replace('_', ' ')}",
                    city=city,
                    branch_type=btype,
                    price_factor=spec.price_factor,
                    demand_factor=spec.demand_factor,
                )
            )
    return tuple(out)


def initial_fleet(cfg: GeneratorConfig, branches: tuple[Branch, ...]) -> IntArray:
    """Initial vehicles per segment: class share x branch weight, at least one per segment."""
    classes = cfg.domain.classes
    nb, nc = len(branches), len(classes)
    exponent = cfg.model.fleet_branch_weight_exponent
    branch_w = np.array([b.demand_factor**exponent for b in branches], dtype=np.float64)
    class_w = np.array([c.fleet_share for c in classes], dtype=np.float64)
    weights = np.outer(branch_w, class_w).ravel()  # index = branch * nc + class
    if cfg.n_vehicles < nb * nc:
        raise ConfigError("n_vehicles is smaller than the number of segments", segments=nb * nc)
    counts = _largest_remainder(weights, cfg.n_vehicles)
    while (counts < 1).any():  # take from the largest segment
        counts[int(np.argmax(counts))] -= 1
        counts[int(np.argmin(counts))] += 1
    return counts


def _pick_branches(
    branches: tuple[Branch, ...], order: tuple[BranchType, ...], n: int
) -> list[int]:
    ranked = [i for t in order for i, b in enumerate(branches) if b.branch_type == t]
    rest = [i for i in range(len(branches)) if i not in ranked]
    return (ranked + rest)[:n]


def event_branches(branches: tuple[Branch, ...], cfg: GeneratorConfig) -> dict[str, list[int]]:
    """Branch indices affected by each planted event (deterministic, by branch type)."""
    airports = [i for i, b in enumerate(branches) if b.branch_type == "airport"]
    cities = [i for i, b in enumerate(branches) if b.branch_type == "city_center"]
    g1 = airports + cities[: cfg.events.G1.city_branches]
    g2 = _pick_branches(branches, ("airport",), 1)
    g3 = _pick_branches(branches, ("city_center",), 1)
    g6 = _pick_branches(
        branches, ("city_center", "station", "airport", "suburban"), cfg.events.G6.n_branches
    )
    return {"G1": g1 or g2, "G2": g2, "G3": g3, "G6": g6}


def _poisson_count(rng: np.random.Generator, mean: float) -> int:
    return int(rng.poisson(mean)) if mean > 0 else 0


def plan_fleet(
    cfg: GeneratorConfig, branches: tuple[Branch, ...], veh0: IntArray, n_days: int, seed: int
) -> FleetPlan:
    """Plan all fleet events with the ``fleet_events`` stream.

    Initial vehicles are added on day 0. Organic removals (with probabilistic replacement),
    transfers and reclassifications follow Poisson processes; G2 adds vehicles in one month.
    A segment never loses its last vehicle.
    """
    rng = make_stream(seed, "fleet_events")
    nc, nb = len(cfg.domain.classes), len(branches)
    fl = cfg.model.fleet
    class_shares = np.array([c.fleet_share for c in cfg.domain.classes])

    rows: list[tuple[int, int, int, int, int, int, int]] = []  # day, veh, kind, cls, br, pcls, pbr
    veh_cls: list[int] = []
    veh_br: list[int] = []
    veh_active: list[bool] = []
    count = np.zeros((nb, nc), dtype=np.int64)
    pending_adds: dict[int, list[tuple[int, int]]] = {}

    def add_vehicle(day: int, c: int, b: int) -> None:
        veh_cls.append(c)
        veh_br.append(b)
        veh_active.append(True)
        count[b, c] += 1
        rows.append((day, len(veh_cls), ADDED, c, b, -1, -1))

    for s in range(nb * nc):
        b, c = divmod(s, nc)
        for _ in range(int(veh0[s])):
            add_vehicle(0, c, b)

    g2 = cfg.events.G2
    g2_day = int(_month_start_days(cfg.start_date, cfg.months)[g2.month - 1])
    g2_branch = event_branches(branches, cfg)["G2"][0]
    g2_total = round(g2.fleet_fraction * cfg.n_vehicles)
    g2_mix = _largest_remainder(class_shares, g2_total)
    g2_pending = g2_day < n_days and g2_total > 0

    def pick_active(min_in_segment: int) -> int | None:
        n = len(veh_cls)
        for _ in range(60):
            v = int(rng.integers(0, n))
            if veh_active[v] and count[veh_br[v], veh_cls[v]] >= min_in_segment:
                return v
        return None

    years = 1.0 / 365.0
    for day in range(1, n_days):
        for c, b in pending_adds.pop(day, []):
            add_vehicle(day, c, b)
        if g2_pending and day >= g2_day:
            for c in range(nc):
                for _ in range(int(g2_mix[c])):
                    add_vehicle(day, c, g2_branch)
            g2_pending = False
        active = int(count.sum())
        for _ in range(_poisson_count(rng, fl.removal_rate_per_year * years * active)):
            v = pick_active(2)
            if v is None:
                continue
            c, b = veh_cls[v], veh_br[v]
            veh_active[v] = False
            count[b, c] -= 1
            rows.append((day, v + 1, REMOVED, c, b, c, b))
            if rng.random() < fl.replacement_prob:
                pending_adds.setdefault(day + fl.replacement_delay_days, []).append((c, b))
        for _ in range(_poisson_count(rng, fl.transfer_rate_per_year * years * active)):
            v = pick_active(2)
            if v is None or nb < 2:
                continue
            c, b = veh_cls[v], veh_br[v]
            nb_new = int(rng.integers(0, nb - 1))
            nb_new += nb_new >= b
            count[b, c] -= 1
            count[nb_new, c] += 1
            veh_br[v] = nb_new
            rows.append((day, v + 1, TRANSFERRED, c, nb_new, c, b))
        for _ in range(_poisson_count(rng, fl.reclassify_rate_per_year * years * active)):
            v = pick_active(2)
            if v is None or nc < 2:
                continue
            c, b = veh_cls[v], veh_br[v]
            nc_new = int(rng.integers(0, nc - 1))
            nc_new += nc_new >= c
            count[b, c] -= 1
            count[b, nc_new] += 1
            veh_cls[v] = nc_new
            rows.append((day, v + 1, RECLASSIFIED, nc_new, b, c, b))

    arr = np.asarray(rows, dtype=np.int64).reshape(-1, 7)
    order = np.argsort(arr[:, 0], kind="stable")
    arr = arr[order]
    return FleetPlan(
        day=arr[:, 0].copy(),
        vehicle=arr[:, 1].copy(),
        kind=arr[:, 2].copy(),
        cls=arr[:, 3].copy(),
        br=arr[:, 4].copy(),
        prev_cls=arr[:, 5].copy(),
        prev_br=arr[:, 6].copy(),
        n_vehicles=len(veh_cls),
    )


def fleet_by_segment(plan: FleetPlan, n_classes: int, n_segments: int, n_days: int) -> FloatArray:
    """Planned vehicles per segment and day (events take effect on their planned day)."""
    delta = np.zeros((n_segments, n_days + 1), dtype=np.float64)
    seg_new = plan.br * n_classes + plan.cls
    seg_old = np.where(plan.prev_br >= 0, plan.prev_br * n_classes + plan.prev_cls, 0)
    is_add = plan.kind == ADDED
    is_rem = plan.kind == REMOVED
    is_move = (plan.kind == TRANSFERRED) | (plan.kind == RECLASSIFIED)
    np.add.at(delta, (seg_new[is_add], plan.day[is_add]), 1.0)
    np.add.at(delta, (seg_new[is_rem], plan.day[is_rem]), -1.0)
    np.add.at(delta, (seg_old[is_move], plan.day[is_move]), -1.0)
    np.add.at(delta, (seg_new[is_move], plan.day[is_move]), 1.0)
    return np.cumsum(delta, axis=1)[:, :n_days]


def _mul_bp(cents: int, factor_bp: int) -> int:
    """Integer ``round_half_up(cents * factor_bp / 10000)``; no floats on money."""
    return (cents * factor_bp + BP // 2) // BP


def _month_start_days(start: date, months: int) -> IntArray:
    base = days_since_epoch(start)
    return np.array(
        [days_since_epoch(add_months(start, m)) - base for m in range(months + 1)], dtype=np.int64
    )


def build_tariffs(
    cfg: GeneratorConfig,
    branches: tuple[Branch, ...],
    month_of_day: IntArray,
    n_days: int,
    seed: int,
    g6_factor: float,
) -> tuple[IntArray, IntArray, IntArray]:
    """Build tariff series per segment: regular drift (``tariffs`` stream) times event factors.

    Returns:
        ``price_cents`` of shape ``(S, PAD + n_days)``, the initial price per segment and the
        ``P_ref``-style event factor in basis points (shape ``(S, PAD + n_days)``).
    """
    rng = make_stream(seed, "tariffs")
    nc, nb = len(cfg.domain.classes), len(branches)
    pad = pad_days(cfg)
    total = pad + n_days
    tcfg = cfg.model.tariff
    initial = np.zeros(nb * nc, dtype=np.int64)
    regular = np.zeros((nb * nc, total), dtype=np.int64)
    for s in range(nb * nc):
        b, c = divmod(s, nc)
        spec = cfg.domain.classes[c]
        p0 = int(
            (
                Decimal(str(spec.initial_price)) * Decimal(str(branches[b].price_factor)) * 100
            ).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        )
        initial[s] = p0
        price = p0
        cursor = 0
        regular[s, :] = p0
        while True:
            months = int(rng.integers(tcfg.interval_months_min, tcfg.interval_months_max + 1))
            cursor += round(months * DAYS_PER_MONTH)
            if cursor >= total:
                break
            pct = float(rng.uniform(tcfg.change_pct_min, tcfg.change_pct_max))
            sign = 1.0 if rng.random() < tcfg.positive_share else -1.0
            price = _mul_bp(price, round((1.0 + sign * pct / 100.0) * BP))
            regular[s, cursor:] = price

    factor = np.full((nb * nc, total), BP, dtype=np.int64)
    ev = cfg.events
    branches_by_event = event_branches(branches, cfg)
    month_idx = np.concatenate([np.full(pad, -1, dtype=np.int64), month_of_day.astype(np.int64)])
    class_index = {c.class_id: i for i, c in enumerate(cfg.domain.classes)}
    g1_c = class_index[ev.G1.class_id]
    g1_mask = month_idx >= ev.G1.month - 1
    for b in branches_by_event["G1"]:
        factor[b * nc + g1_c, g1_mask] = np.round(ev.G1.price_factor * BP).astype(np.int64)
    g6_c = class_index[ev.G6.class_id]
    g6_mask = (month_idx >= ev.G6.month_from - 1) & (month_idx <= ev.G6.month_to - 1)
    for b in branches_by_event["G6"]:
        seg = b * nc + g6_c
        factor[seg, g6_mask] = (factor[seg, g6_mask] * round(g6_factor * BP) + BP // 2) // BP
    final_cents = (regular * factor + BP // 2) // BP
    return final_cents, initial, factor


def demand_drivers(cfg: GeneratorConfig, n_days: int, start_day: int) -> FloatArray:
    """Daily demand multiplier: seasonality x weekday x holidays x trend (mean ~1 before trend)."""
    cal = cfg.calibration
    season, weekday = cal.season_index(), cal.weekday_index()
    out = np.ones(n_days, dtype=np.float64)
    epoch = date(1970, 1, 1)
    for t in range(n_days):
        d = date.fromordinal(epoch.toordinal() + start_day + t)
        mult = season[d.month - 1] * weekday[d.weekday()]
        md = f"{d.month:02d}-{d.day:02d}"
        for w in cal.holidays.value:
            if w.from_md <= md <= w.to_md:
                mult *= w.mult
        out[t] = mult * (1.0 + cfg.model.trend_annual_growth) ** (t / 365.0)
    return out


def planted_demand_multipliers(
    cfg: GeneratorConfig,
    branches: tuple[Branch, ...],
    month_of_day: IntArray,
    n_days: int,
) -> FloatArray:
    """Planted demand multipliers per segment and day (G3 utilisation shock, G4 mix shift)."""
    nc, nb = len(cfg.domain.classes), len(branches)
    mult = np.ones((nb * nc, n_days), dtype=np.float64)
    ev = cfg.events
    g3_branch = event_branches(branches, cfg)["G3"][0]
    g3_mask = (month_of_day >= ev.G3.month_from - 1) & (month_of_day <= ev.G3.month_to - 1)
    for c in range(nc):
        mult[g3_branch * nc + c, g3_mask] *= ev.G3.demand_mult
    g4_mask = month_of_day >= ev.G4.month - 1
    for c, spec in enumerate(cfg.domain.classes):
        factor = ev.G4.demand_mult.get(spec.class_id, 1.0)
        for b in range(nb):
            mult[b * nc + c, g4_mask] *= factor
    return mult


def build_world(cfg: GeneratorConfig, seed: int, g6_factor: float | None = None) -> World:
    """Construct the deterministic world for ``(cfg, seed)``.

    Args:
        cfg: Validated configuration.
        seed: Run seed.
        g6_factor: Price factor of the G6 campaign; defaults to the configured depth.

    Raises:
        ConfigError: ``start_date`` is not a first-of-month date or the baseline window overlaps
            a planted event.
    """
    if cfg.start_date.day != 1:
        raise ConfigError("start_date must be the first day of a month", start_date=cfg.start_date)
    ev = cfg.events
    first_event = min(ev.G1.month, ev.G2.month, ev.G3.month_from, ev.G4.month, ev.G6.month_from)
    if cfg.baseline_months >= first_event:
        raise ConfigError(
            "baseline_months must end before the first planted event",
            baseline_months=cfg.baseline_months,
            first_event_month=first_event,
        )
    start_day = days_since_epoch(cfg.start_date)
    month_start = _month_start_days(cfg.start_date, cfg.months)
    n_days = int(month_start[-1])
    month_of_day = np.repeat(np.arange(cfg.months, dtype=np.int64), np.diff(month_start))
    # The clock must cover the tariff pre-history and rentals that end after the window.
    pad = pad_days(cfg)
    clock = KyivClock(
        cfg.start_date - timedelta(days=pad + 10),
        add_months(cfg.start_date, cfg.months) + timedelta(days=cfg.model.duration.max_days + 10),
    )

    branches = build_branches(cfg)
    nc, nb = len(cfg.domain.classes), len(branches)
    ns = nc * nb
    seg_class = np.tile(np.arange(nc, dtype=np.int64), nb)
    seg_branch = np.repeat(np.arange(nb, dtype=np.int64), nc)
    veh0 = initial_fleet(cfg, branches)
    plan = plan_fleet(cfg, branches, veh0, n_days, seed)
    factor6 = ev.G6.price_factor if g6_factor is None else g6_factor
    price, initial, _ = build_tariffs(cfg, branches, month_of_day, n_days, seed, factor6)
    return World(
        cfg=cfg,
        seed=seed,
        clock=clock,
        start_day=start_day,
        n_days=n_days,
        month_of_day=month_of_day,
        month_start=month_start,
        class_ids=tuple(c.class_id for c in cfg.domain.classes),
        branches=branches,
        n_classes=nc,
        n_branches=nb,
        n_segments=ns,
        seg_class=seg_class,
        seg_branch=seg_branch,
        veh0=veh0,
        plan=plan,
        fleet_plan=fleet_by_segment(plan, nc, ns, n_days),
        price_cents=price,
        price_initial_cents=initial,
        demand_base=demand_drivers(cfg, n_days, start_day),
        event_mult=planted_demand_multipliers(cfg, branches, month_of_day, n_days),
        elasticity=np.array([cfg.domain.classes[c].elasticity for c in seg_class]),
        g6_factor=factor6,
        notes=(),
    )
