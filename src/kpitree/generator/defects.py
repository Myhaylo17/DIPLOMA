"""Defect injection: new rows appended to the raw bookings extract, clean rows never change.

Every injector builds *new* rows (new ``extract_seq``) from a clean source row so that each row
trips exactly its own rule when the DQ rules run in the documented order R07, R10, R02, R05,
R04, R06, R01, R03 (structural, then per-row, then cross-row). To keep R03 free of side effects,
copies made for R02, R04, R05, R06 and R07 carry status ``cancelled``: a cancelled booking
occupies no vehicle, so it can never overlap another rental.

Counts per rule are allocated cumulatively (running total x share), so the global counts match the
configured shares to within one row even at tier T. Defect ``booking_id`` values come from a
separate range so they can never collide with clean ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from kpitree.generator.clock import US_PER_HOUR, US_PER_SECOND
from kpitree.generator.config import GeneratorConfig
from kpitree.generator.simulate import CANCELLED, COMPLETED, STRIDE_BITS, BookingBlock

IntArray = NDArray[np.int64]

DEFECT_ID_BASE = 1_000_000_000_000
INVALID_CURRENCIES = ("USD", "EUR", "PLN", "XXX")
MAX_EXTRACT_DELAY_DAYS = 3
RULE_ORDER = ("R01", "R02", "R03", "R04", "R05", "R06", "R07")
DESCRIPTIONS = {
    "R01": "exact duplicate of an existing booking_id (later extract_seq)",
    "R02": "copy with end_ts <= start_ts",
    "R03": "overlaps a completed booking of the same vehicle, booked later",
    "R04": "booking_ts before the first tariff version of its segment",
    "R05": "invalid currency code",
    "R06": "vehicle outside its added-removed window",
    "R07": "null in a mandatory field",
}
NULLABLE_FIELDS = ("vehicle_id", "start_ts", "end_ts", "price_total")


@dataclass
class DefectState:
    """Running totals that make the per-rule allocation cumulative across chunks."""

    clean_rows: int = 0
    done: dict[str, int] = field(default_factory=lambda: dict.fromkeys(RULE_ORDER, 0))
    next_id: int = DEFECT_ID_BASE
    phantom: int = 0


@dataclass
class RawBlock:
    """Raw bookings rows of a chunk (clean plus defect rows) with null masks and currency."""

    block: BookingBlock
    currency: NDArray[np.str_]
    null_vehicle: NDArray[np.bool_]
    null_start: NDArray[np.bool_]
    null_end: NDArray[np.bool_]
    null_price: NDArray[np.bool_]
    extract_seq: IntArray
    is_defect: NDArray[np.bool_]


@dataclass
class DefectTruth:
    booking_id: IntArray
    extract_seq: IntArray
    rule: NDArray[np.str_]
    source_booking_id: IntArray


def _take(block: BookingBlock, idx: IntArray) -> BookingBlock:
    return BookingBlock(*(getattr(block, f)[idx] for f in BookingBlock.__dataclass_fields__))


def _allocate(cfg: GeneratorConfig, state: DefectState, n_clean: int) -> dict[str, int]:
    state.clean_rows += n_clean
    total = round(cfg.defects.rate * state.clean_rows)
    wanted = {r: round(cfg.defects.shares[r] * total) for r in RULE_ORDER}
    return {r: max(0, wanted[r] - state.done[r]) for r in RULE_ORDER}


def inject_defects(
    clean: BookingBlock,
    *,
    cfg: GeneratorConfig,
    state: DefectState,
    rng: np.random.Generator,
    first_tariff_ts: IntArray,
    day_last: int,
    unavailable_vehicles: IntArray,
    phantom_base: int,
) -> tuple[RawBlock, DefectTruth]:
    """Append defect rows to a chunk of clean bookings.

    Args:
        clean: Clean bookings of the chunk, in ``extract_seq`` order.
        cfg: Configuration (rate and shares).
        state: Running allocation state, updated in place.
        rng: The ``defects`` stream.
        first_tariff_ts: UTC instant of the first tariff version per segment (R04).
        day_last: Last extract day of the chunk (inclusive).
        unavailable_vehicles: Vehicle ids outside their fleet window for the whole chunk (R06).
        phantom_base: First id of ids that never existed, used when no real candidate exists.
    """
    n = len(clean)
    counts = _allocate(cfg, state, n)
    completed = np.flatnonzero(clean.status == COMPLETED)
    # Copies other than R01 must carry the tariff price, otherwise they would also trip the
    # price-deviation warning; rows with a planted price override are therefore never copied.
    plain = np.flatnonzero(~clean.override)
    plain_completed = completed[~clean.override[completed]]
    long_enough = plain_completed[
        (clean.end_ts[plain_completed] - clean.start_ts[plain_completed]) >= 2 * US_PER_HOUR
    ]

    parts: list[BookingBlock] = []
    rules: list[str] = []
    sources: list[IntArray] = []
    currency: list[NDArray[np.str_]] = []
    nulls: list[NDArray[np.int64]] = []  # -1 none, else index into NULLABLE_FIELDS

    def choose(pool: IntArray, k: int) -> IntArray:
        if k == 0 or len(pool) == 0:
            return np.zeros(0, dtype=np.int64)
        return rng.choice(pool, size=k, replace=len(pool) < k)

    everything = np.arange(n, dtype=np.int64)
    for rule in RULE_ORDER:
        k = counts[rule]
        pool = everything if rule == "R01" else (long_enough if rule == "R03" else plain)
        src = choose(pool, k)
        if len(src) == 0:
            continue
        base = _take(clean, src)
        m = len(src)
        new_ids = state.next_id + 1 + np.arange(m, dtype=np.int64)
        copy_status = np.full(m, CANCELLED, dtype=np.int64)
        cur = np.full(m, "UAH")
        null_idx = np.full(m, -1, dtype=np.int64)
        if rule != "R01":
            state.next_id += m
            base.booking_id = new_ids
            base.status = copy_status
            base.cancelled_ts = base.booking_ts + 60 * US_PER_SECOND
            base.override = np.zeros(m, dtype=np.bool_)
        if rule == "R02":
            base.end_ts = base.start_ts - rng.integers(0, 24 * 3600, m) * US_PER_SECOND
        elif rule == "R03":
            span = base.end_ts - base.start_ts
            base.start_ts = base.start_ts + span // 4 // US_PER_SECOND * US_PER_SECOND
            base.end_ts = base.end_ts - span // 4 // US_PER_SECOND * US_PER_SECOND
            base.booking_ts = base.booking_ts + rng.integers(1, 31, m) * 60 * US_PER_SECOND
            base.status = np.full(m, COMPLETED, dtype=np.int64)
            base.cancelled_ts = np.zeros(m, dtype=np.int64)
        elif rule == "R04":
            days_before = rng.integers(1, 6, m)
            base.booking_ts = first_tariff_ts[base.segment] - days_before * 86_400 * US_PER_SECOND
            base.cancelled_ts = base.booking_ts + 60 * US_PER_SECOND
        elif rule == "R05":
            cur = np.asarray(INVALID_CURRENCIES)[rng.integers(0, len(INVALID_CURRENCIES), m)]
        elif rule == "R06":
            if len(unavailable_vehicles):
                base.vehicle_id = unavailable_vehicles[
                    rng.integers(0, len(unavailable_vehicles), m)
                ]
            else:
                base.vehicle_id = phantom_base + state.phantom + np.arange(m, dtype=np.int64)
                state.phantom += m
        elif rule == "R07":
            null_idx = rng.integers(0, len(NULLABLE_FIELDS), m)
        # R01 shares the id and status of its source; the copy is identical in content.
        delay = rng.integers(0, MAX_EXTRACT_DELAY_DAYS + 1, m)
        base.extract_day = np.minimum(base.extract_day + delay, day_last)
        state.done[rule] += m
        parts.append(base)
        rules.extend([rule] * m)
        sources.append(clean.booking_id[src])
        currency.append(cur)
        nulls.append(null_idx)

    if not parts:
        empty = np.zeros(0, dtype=np.int64)
        raw, _ = _raw(
            clean, np.full(n, "UAH"), np.full(n, -1, dtype=np.int64), np.zeros(n, dtype=np.bool_)
        )
        return raw, DefectTruth(empty, empty, np.zeros(0, dtype=np.str_), empty)

    defect = _concat_blocks(parts)
    merged = _concat_blocks([clean, defect])
    cur_all = np.concatenate([np.full(n, "UAH"), *currency])
    null_all = np.concatenate([np.full(n, -1, dtype=np.int64), *nulls])
    is_def = np.concatenate([np.zeros(n, dtype=np.bool_), np.ones(len(defect), dtype=np.bool_)])
    raw, order = _raw(merged, cur_all, null_all, is_def)
    rule_all = np.concatenate([np.full(n, ""), np.asarray(rules)])[order]
    source_all = np.concatenate([np.zeros(n, dtype=np.int64), *sources])[order]
    mask = raw.is_defect
    truth = DefectTruth(
        booking_id=raw.block.booking_id[mask],
        extract_seq=raw.extract_seq[mask],
        rule=rule_all[mask],
        source_booking_id=source_all[mask],
    )
    return raw, truth


def _concat_blocks(blocks: list[BookingBlock]) -> BookingBlock:
    return BookingBlock(
        *(
            np.concatenate([getattr(b, f) for b in blocks])
            for f in BookingBlock.__dataclass_fields__
        )
    )


def _raw(
    block: BookingBlock,
    currency: NDArray[np.str_],
    null_idx: IntArray,
    is_defect: NDArray[np.bool_],
) -> tuple[RawBlock, IntArray]:
    """Assign ``extract_seq`` (day block + row) and sort the chunk by it.

    Returns the sorted block and the permutation applied to the input arrays.
    """
    row = block.row_in_day.copy()
    day = block.extract_day
    for d in np.unique(day[is_defect]) if is_defect.any() else []:
        in_day = day == d
        clean_in_day = in_day & ~is_defect
        clean_max = int(row[clean_in_day].max()) + 1 if clean_in_day.any() else 0
        sel = np.flatnonzero(in_day & is_defect)
        row[sel] = clean_max + np.arange(len(sel))
    seq = (day << STRIDE_BITS) | row
    order = np.argsort(seq, kind="stable")
    raw = RawBlock(
        block=_take(block, order),
        currency=currency[order],
        null_vehicle=(null_idx == 0)[order],
        null_start=(null_idx == 1)[order],
        null_end=(null_idx == 2)[order],
        null_price=(null_idx == 3)[order],
        extract_seq=seq[order],
        is_defect=is_defect[order],
    )
    return raw, order
