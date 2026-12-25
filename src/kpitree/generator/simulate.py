"""Stochastic simulation: the day-by-day booking model, vectorised across segments and vehicles.

Per day ``d`` (Europe/Kyiv calendar day):
    1. apply due fleet events (adds immediately, the rest on the vehicle's first idle day);
    2. start maintenance on idle vehicles;
    3. draw gross requests per segment (negative binomial) and their attributes;
    4. decide cancellations (before capacity: cancelled rows never occupy a vehicle);
    5. give the remaining requests free vehicles of their segment (random keys, rank in segment);
       the rest is lost demand;
    6. price every row from the tariff valid on its booking date, in integer cents.

Nothing loops over individual bookings; the only Python loops are over days and over the few
pending fleet events. Every random array has a size that depends only on the number of
requests, so the number of draws per stream is reproducible.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from kpitree.generator.clock import US_PER_HOUR, US_PER_SECOND
from kpitree.generator.fluid import Model, lead_clip_bounds
from kpitree.generator.rng import make_streams
from kpitree.generator.world import ADDED, EVENT_TYPE_NAMES, REMOVED, World

IntArray = NDArray[np.int64]

COMPLETED, CANCELLED, NO_SHOW = 0, 1, 2
STATUS_NAMES: tuple[str, ...] = ("completed", "cancelled", "no_show")
STRIDE_BITS = 22  # extract_seq = day << STRIDE_BITS | row in day
US_PER_MINUTE = 60 * US_PER_SECOND
EVENT_OFFSET_US = US_PER_MINUTE  # fleet events take effect one minute after local midnight


@dataclass
class BookingBlock:
    """Columnar bookings of one chunk (all arrays have the same length)."""

    extract_day: IntArray  # day index of the nightly extract that carries the row
    row_in_day: IntArray
    booking_id: IntArray
    vehicle_id: IntArray
    segment: IntArray
    booking_ts: IntArray
    start_ts: IntArray
    end_ts: IntArray
    status: IntArray
    cancelled_ts: IntArray  # 0 where not cancelled
    price_cents: IntArray
    override: NDArray[np.bool_]

    def __len__(self) -> int:
        return len(self.booking_id)


@dataclass
class MonthChunk:
    """Everything produced while simulating one calendar month."""

    month: int
    first_day: int
    last_day: int  # inclusive
    bookings: BookingBlock
    maintenance: dict[str, IntArray]
    fleet_events: dict[str, IntArray]
    lost: IntArray  # lost demand per segment this month
    requests: int
    rows_per_day: IntArray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))


def _empty_block() -> BookingBlock:
    z = np.zeros(0, dtype=np.int64)
    return BookingBlock(z, z, z, z, z, z, z, z, z, z, z, np.zeros(0, dtype=np.bool_))


def _concat(blocks: list[BookingBlock]) -> BookingBlock:
    if not blocks:
        return _empty_block()
    return BookingBlock(
        *(
            np.concatenate([getattr(b, f) for b in blocks])
            for f in BookingBlock.__dataclass_fields__
        )
    )


def simulate(model: Model, seed: int) -> Iterator[MonthChunk]:
    """Run the simulation and yield one :class:`MonthChunk` per calendar month.

    Args:
        model: Solved fluid model (supplies the world, distributions and demand scale).
        seed: Run seed; every concern draws from its own named stream.
    """
    world, cfg = model.world, model.world.cfg
    mcfg = cfg.model
    rng = make_streams(seed)
    n_seg = world.n_segments
    n_vehicles = world.plan.n_vehicles
    plan = world.plan
    clock = world.clock

    midnight = clock.midnight_utc(np.arange(world.start_day, world.start_day + world.n_days + 1))
    turnaround = mcfg.turnaround_hours * US_PER_HOUR
    lo_h, hi_h = lead_clip_bounds(cfg)
    lt = cfg.calibration.lead_time
    mu, sigma = np.log(lt.median_days * 24.0), lt.sigma
    hourly = cfg.calibration.hourly_probs()
    dcfg = mcfg.duration
    p_dur = dcfg.extra_size / (dcfg.extra_size + dcfg.extra_mean)
    delta_values = np.asarray(mcfg.return_delta_hours.values, dtype=np.int64)
    delta_p = np.asarray(mcfg.return_delta_hours.weights, dtype=np.float64)

    v_seg = np.full(n_vehicles + 1, -1, dtype=np.int64)  # current segment, -1 = not in fleet
    v_active = np.zeros(n_vehicles + 1, dtype=np.bool_)
    busy_until = np.zeros(n_vehicles + 1, dtype=np.int64)
    # Events take effect at 00:01, so a pickup at 00:00 of that day would come before them.
    added_ts = np.zeros(n_vehicles + 1, dtype=np.int64)  # when the vehicle joined the fleet
    segment_ts = np.zeros(n_vehicles + 1, dtype=np.int64)  # start of its current fleet version
    pending: list[int] = []
    ev_ptr = 0
    event_id = 0
    booking_id = 0

    for month in range(cfg.months):
        d0, d1 = int(world.month_start[month]), int(world.month_start[month + 1])
        blocks: list[BookingBlock] = []
        maint_rows: list[tuple[IntArray, IntArray, IntArray]] = []
        ev_rows: list[tuple[int, int, int, int, int, int]] = []
        lost = np.zeros(n_seg, dtype=np.int64)
        rows_per_day = np.zeros(d1 - d0, dtype=np.int64)
        requests_total = 0

        for d in range(d0, d1):
            day_start, day_end = int(midnight[d]), int(midnight[d + 1])

            # 1. fleet events -----------------------------------------------------------
            while ev_ptr < len(plan.day) and plan.day[ev_ptr] <= d:
                pending.append(ev_ptr)
                ev_ptr += 1
            if pending:
                still: list[int] = []
                blocked: set[int] = set()
                touched: set[int] = set()  # at most one event per vehicle and day
                for e in pending:
                    v, kind = int(plan.vehicle[e]), int(plan.kind[e])
                    if v in touched:
                        blocked.add(v)
                        still.append(e)
                        continue
                    if kind == ADDED:
                        v_seg[v] = int(plan.br[e] * world.n_classes + plan.cls[e])
                        v_active[v] = True
                        added_ts[v] = day_start + EVENT_OFFSET_US
                    elif v in blocked or busy_until[v] > day_start:
                        blocked.add(v)
                        still.append(e)
                        continue
                    elif kind == REMOVED:
                        v_active[v] = False
                    else:
                        v_seg[v] = int(plan.br[e] * world.n_classes + plan.cls[e])
                    touched.add(v)
                    segment_ts[v] = day_start + EVENT_OFFSET_US
                    event_id += 1
                    ev_rows.append(
                        (
                            event_id,
                            v,
                            day_start + EVENT_OFFSET_US,
                            kind,
                            int(plan.cls[e]),
                            int(plan.br[e]),
                        )
                    )
                pending = still

            # 2. maintenance on idle vehicles -------------------------------------------
            idle = np.flatnonzero(v_active & (busy_until <= day_start))
            u_m = rng["maintenance"].random(len(idle))
            length = rng["maintenance"].integers(
                mcfg.maintenance.min_days, mcfg.maintenance.max_days + 1, len(idle)
            )
            starts_m = idle[u_m < mcfg.maintenance.start_prob_per_idle_day]
            if len(starts_m):
                lengths = length[u_m < mcfg.maintenance.start_prob_per_idle_day]
                end_idx = np.minimum(d + lengths, world.n_days)
                m_end = midnight[end_idx]
                busy_until[starts_m] = m_end
                maint_rows.append(
                    (starts_m.astype(np.int64), np.full(len(starts_m), day_start), m_end)
                )

            # 3. requests ------------------------------------------------------------------
            lam = model.scale * model.unit[:, d]
            phi = mcfg.dispersion
            n_req = rng["demand"].negative_binomial(phi, phi / (phi + lam)).astype(np.int64)
            n = int(n_req.sum())
            requests_total += n
            if n == 0:
                continue
            seg_req = np.repeat(np.arange(n_seg, dtype=np.int64), n_req)
            hour = rng["demand"].choice(24, size=n, p=hourly).astype(np.int64)
            minute = rng["demand"].integers(0, 60, n).astype(np.int64)
            days_rent = np.clip(
                1 + rng["duration"].negative_binomial(dcfg.extra_size, p_dur, n),
                dcfg.min_days,
                dcfg.max_days,
            ).astype(np.int64)
            delta = rng["duration"].choice(delta_values, size=n, p=delta_p)
            lead_h = np.clip(
                np.floor(np.exp(mu + sigma * rng["lead"].standard_normal(n))), lo_h, hi_h
            ).astype(np.int64)
            u_cancel, u_noshow, u_when = (rng["cancel"].random(n) for _ in range(3))
            p_cancel = 1.0 / (
                1.0
                + np.exp(
                    -(
                        cfg.calibration.cancellation.intercept
                        + cfg.calibration.cancellation.slope * np.log1p(lead_h / 24.0)
                    )
                )
            )
            status = np.where(
                u_cancel < p_cancel,
                CANCELLED,
                np.where(u_noshow < mcfg.no_show_rate, NO_SHOW, COMPLETED),
            ).astype(np.int64)

            wall_start = (
                (world.start_day + d) * 86_400 * US_PER_SECOND
                + hour * US_PER_HOUR
                + minute * US_PER_MINUTE
            )
            start_ts = clock.wall_to_utc(wall_start)

            # 5. capacity ----------------------------------------------------------------
            eligible = v_active & (busy_until + turnaround <= day_end - US_PER_MINUTE)
            cand = np.flatnonzero(eligible)
            keys = v_seg[cand] + rng["vehicle_choice"].random(len(cand))
            cand = cand[np.argsort(keys, kind="stable")]
            free = np.bincount(v_seg[cand], minlength=n_seg)
            free_start = np.cumsum(free) - free

            act = np.flatnonzero(status == COMPLETED)
            seg_a = seg_req[act]
            n_act = np.bincount(seg_a, minlength=n_seg)
            rank = np.arange(len(act)) - (np.cumsum(n_act) - n_act)[seg_a]
            served = rank < free[seg_a]
            lost += np.maximum(n_act - free, 0)

            vehicle = np.zeros(n, dtype=np.int64)
            keep = np.zeros(n, dtype=np.bool_)
            act_served = act[served]
            vehicle[act_served] = cand[free_start[seg_a[served]] + rank[served]]
            keep[act_served] = True
            start_ts[act_served] = np.maximum(
                start_ts[act_served],
                np.maximum(
                    busy_until[vehicle[act_served]] + turnaround, segment_ts[vehicle[act_served]]
                ),
            )

            # cancelled / no-show rows: any vehicle of the segment, nothing is occupied
            other = np.flatnonzero(status != COMPLETED)
            u_veh = rng["vehicle_choice"].random(len(other))
            in_fleet = np.flatnonzero(v_active)
            order = in_fleet[np.argsort(v_seg[in_fleet], kind="stable")]
            seg_count = np.bincount(v_seg[in_fleet], minlength=n_seg)
            seg_first = np.cumsum(seg_count) - seg_count
            cnt = seg_count[seg_req[other]]
            ok = cnt > 0
            pick = seg_first[seg_req[other]] + np.minimum(
                (u_veh * cnt).astype(np.int64), np.maximum(cnt - 1, 0)
            )
            vehicle[other[ok]] = order[pick[ok]]
            keep[other[ok]] = True
            start_ts[other[ok]] = np.maximum(start_ts[other[ok]], added_ts[vehicle[other[ok]]])

            # times ----------------------------------------------------------------------
            wall0 = clock.utc_to_wall(start_ts)
            end_ts = clock.wall_to_utc(
                wall0 + days_rent * 86_400 * US_PER_SECOND + delta * US_PER_HOUR
            )
            busy_until[vehicle[act_served]] = end_ts[act_served]
            booking_ts = start_ts - lead_h * US_PER_HOUR
            cancelled_ts = np.where(
                status == CANCELLED,
                booking_ts + ((start_ts - booking_ts) * u_when // US_PER_SECOND) * US_PER_SECOND,
                0,
            ).astype(np.int64)

            # 6. price (integer cents, tariff valid on the booking date) -------------------
            b_day = clock.local_day(booking_ts) - world.start_day
            tariff = world.price_cents[seg_req, world.pad + b_day]
            promo_u, promo_pct = (
                rng["price"].random(n),
                rng["price"].integers(mcfg.promo.min_pct, mcfg.promo.max_pct + 1, n),
            )
            ovr_u, ovr_pct, ovr_sign = (
                rng["price"].random(n),
                rng["price"].integers(mcfg.overrides.min_pct, mcfg.overrides.max_pct + 1, n),
                rng["price"].integers(0, 2, n) * 2 - 1,
            )
            promo = np.where(promo_u < mcfg.promo.share_without, 0, promo_pct)
            total = (tariff * days_rent * (100 - promo) + 50) // 100
            is_override = ovr_u < mcfg.overrides.share
            total = np.where(is_override, (total * (100 + ovr_sign * ovr_pct) + 50) // 100, total)

            idx = np.flatnonzero(keep)
            m = len(idx)
            rows_per_day[d - d0] = m
            if m >= (1 << (STRIDE_BITS - 1)):
                raise ValueError("too many bookings in one day for the extract_seq stride")
            ids = booking_id + 1 + np.arange(m, dtype=np.int64)
            booking_id += m
            blocks.append(
                BookingBlock(
                    extract_day=np.full(m, d, dtype=np.int64),
                    row_in_day=np.arange(m, dtype=np.int64),
                    booking_id=ids,
                    vehicle_id=vehicle[idx],
                    segment=seg_req[idx],
                    booking_ts=booking_ts[idx],
                    start_ts=start_ts[idx],
                    end_ts=end_ts[idx],
                    status=status[idx],
                    cancelled_ts=cancelled_ts[idx],
                    price_cents=total[idx],
                    override=is_override[idx],
                )
            )

        mt = (
            tuple(np.concatenate([r[i] for r in maint_rows]) for i in range(3))
            if maint_rows
            else (np.zeros(0, np.int64),) * 3
        )
        ev = np.asarray(ev_rows, dtype=np.int64).reshape(-1, 6)
        yield MonthChunk(
            month=month,
            first_day=d0,
            last_day=d1 - 1,
            bookings=_concat(blocks),
            maintenance={"vehicle_id": mt[0], "start_ts": mt[1], "end_ts": mt[2]},
            fleet_events={
                "event_id": ev[:, 0],
                "vehicle_id": ev[:, 1],
                "event_ts": ev[:, 2],
                "kind": ev[:, 3],
                "cls": ev[:, 4],
                "br": ev[:, 5],
            },
            lost=lost,
            requests=requests_total,
            rows_per_day=rows_per_day,
        )


def event_type_name(kind: int) -> str:
    """Name of a fleet event kind."""
    return EVENT_TYPE_NAMES[kind]


def segment_codes(world: World, segment: IntArray) -> tuple[IntArray, IntArray]:
    """Class and branch indices of segment indices."""
    return world.seg_class[segment], world.seg_branch[segment]
