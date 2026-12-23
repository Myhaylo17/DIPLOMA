"""Orchestration of one generator run: simulate, inject defects, write raw layer and truth.

Layout (run id ``{tier}-{seed}-{config_sha256[:8]}``)::

    data/raw/<run_id>/            raw extracts as a source system would export them
    data/ground_truth/<run_id>/   planted events, clean rows, true SCD2 versions, expectations
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
from numpy.typing import NDArray

from kpitree.common.errors import ConfigError
from kpitree.contracts import schemas
from kpitree.generator.arrow_utils import (
    date32,
    decimal_from_int,
    strings_from_codes,
    timestamp_us,
)
from kpitree.generator.clock import US_PER_SECOND, date_from_days
from kpitree.generator.config import GeneratorConfig, Tier, load_config
from kpitree.generator.costs import CostSeries
from kpitree.generator.defects import DESCRIPTIONS, DefectState, RawBlock, inject_defects
from kpitree.generator.fluid import (
    EXPECTATION_DECIMALS,
    Model,
    expected_gold_table,
    monthly,
    solve_model,
)
from kpitree.generator.io import (
    GENERATOR_VERSION,
    ContentHasher,
    TableWriter,
    write_manifest,
    write_single,
)
from kpitree.generator.rng import make_stream
from kpitree.generator.simulate import (
    CANCELLED,
    STATUS_NAMES,
    MonthChunk,
    simulate,
)
from kpitree.generator.world import ADDED, EVENT_TYPE_NAMES, REMOVED, World, event_branches

IntArray = NDArray[np.int64]
OPEN_END_US = 253_402_214_400 * US_PER_SECOND  # 9999-12-31T00:00:00Z
OPEN_END_DAY = (date(9999, 12, 31) - date(1970, 1, 1)).days


@dataclass(frozen=True)
class RunResult:
    """Outcome of :func:`generate`."""

    run_id: str
    raw_dir: Path
    truth_dir: Path
    summary: dict[str, Any]
    manifest_raw: dict[str, Any]
    manifest_truth: dict[str, Any]


def run_id_for(cfg: GeneratorConfig, seed: int) -> str:
    """Deterministic run id."""
    return f"{cfg.tier}-{seed}-{cfg.sha256[:8]}"


def parquet_metadata(cfg: GeneratorConfig, seed: int) -> dict[str, str]:
    """Key-value metadata written into every Parquet file (no wall-clock values)."""
    return {
        "schema_version": schemas.SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "seed": str(seed),
        "config_sha256": cfg.sha256,
        "tier": cfg.tier,
        "numpy_version": np.__version__,
    }


def _month_label(day: int) -> str:
    d = date_from_days(day)
    return f"{d.year:04d}-{d.month:02d}"


def _year_label(day: int) -> str:
    return f"{date_from_days(day).year:04d}"


def bookings_table(raw: RawBlock, world: World, midnight: IntArray) -> pa.Table:
    """Arrow table of raw bookings rows (clean and defect) following the contract."""
    b = raw.block
    classes = world.seg_class[b.segment]
    branches = world.seg_branch[b.segment]
    cancelled_valid = b.status == CANCELLED
    arrays = [
        pa.array(raw.extract_seq, type=pa.int64()),
        timestamp_us(midnight[b.extract_day + 1]),
        pa.array(b.booking_id, type=pa.int64()),
        pa.array(b.vehicle_id, type=pa.int64(), mask=raw.null_vehicle),
        strings_from_codes(classes, world.class_ids),
        strings_from_codes(branches, tuple(x.branch_id for x in world.branches)),
        timestamp_us(b.booking_ts),
        timestamp_us(b.start_ts, ~raw.null_start),
        timestamp_us(b.end_ts, ~raw.null_end),
        strings_from_codes(b.status, STATUS_NAMES),
        timestamp_us(b.cancelled_ts, cancelled_valid),
        decimal_from_int(b.price_cents, schemas.MONEY, ~raw.null_price),
        pa.array(raw.currency, type=pa.string()),
    ]
    return pa.Table.from_arrays(arrays, schema=schemas.BOOKINGS.schema)


def _fleet_events_table(world: World, ev: dict[str, IntArray]) -> pa.Table:
    arrays = [
        pa.array(ev["event_id"], type=pa.int64()),
        pa.array(ev["vehicle_id"], type=pa.int64()),
        timestamp_us(ev["event_ts"]),
        strings_from_codes(ev["kind"], EVENT_TYPE_NAMES),
        strings_from_codes(ev["cls"], world.class_ids),
        strings_from_codes(ev["br"], tuple(b.branch_id for b in world.branches)),
    ]
    return pa.Table.from_arrays(arrays, schema=schemas.FLEET_EVENTS.schema)


def fleet_versions_table(world: World, ev: dict[str, IntArray]) -> pa.Table:
    """True SCD2 fleet versions from the applied fleet events (vectorised)."""
    order = np.lexsort((ev["event_id"], ev["vehicle_id"]))
    vehicle, ts, kind = ev["vehicle_id"][order], ev["event_ts"][order], ev["kind"][order]
    cls, br = ev["cls"][order], ev["br"][order]
    n = len(vehicle)
    same_next = np.zeros(n, dtype=np.bool_)
    same_next[:-1] = vehicle[1:] == vehicle[:-1]
    next_ts = np.where(same_next, np.roll(ts, -1), OPEN_END_US)
    starts = kind != REMOVED
    first = np.ones(n, dtype=np.bool_)
    first[1:] = vehicle[1:] != vehicle[:-1]
    # added_on / removed_on per vehicle, broadcast to its rows
    local_day = world.clock.local_day(ts)
    group = np.cumsum(first) - 1
    added_on = local_day[first][group]
    removal_day = np.full(int(group.max()) + 1 if n else 0, -1, dtype=np.int64)
    is_rem = kind == REMOVED
    removal_day[group[is_rem]] = local_day[is_rem]
    removed_on = removal_day[group]
    sel = np.flatnonzero(starts)
    g_sel = group[sel]
    group_first = (
        np.concatenate([[True], g_sel[1:] != g_sel[:-1]]) if len(sel) else np.zeros(0, bool)
    )
    first_pos = np.flatnonzero(group_first)
    run_len = np.diff(np.concatenate([first_pos, [len(sel)]]))
    version = np.arange(len(sel)) - np.repeat(first_pos, run_len) + 1
    is_current = (next_ts == OPEN_END_US)[sel]
    removed_valid = removed_on[sel] >= 0
    arrays: list[Any] = [
        pa.array(vehicle[sel], type=pa.int64()),
        pa.array(version.astype(np.int32), type=pa.int32()),
        strings_from_codes(cls[sel], world.class_ids),
        strings_from_codes(br[sel], tuple(b.branch_id for b in world.branches)),
        date32(added_on[sel]),
        pa.array(np.where(removed_valid, removed_on[sel], 0).astype(np.int32), mask=~removed_valid)
        .cast(pa.int32())
        .cast(pa.date32()),
        timestamp_us(ts[sel]),
        timestamp_us(next_ts[sel]),
        pa.array(is_current, type=pa.bool_()),
    ]
    return pa.Table.from_arrays(arrays, schema=schemas.FLEET_VERSIONS_TRUE.schema)


def _runs(series: IntArray) -> IntArray:
    """Indices where a ``(K, T)`` stack of integer series changes (always includes 0)."""
    change = np.any(series[:, 1:] != series[:, :-1], axis=0)
    return np.concatenate([[0], np.flatnonzero(change) + 1])


def _version_tables(world: World, costs: CostSeries) -> tuple[pa.Table, pa.Table]:
    """True SCD2 tariff and cost versions per segment."""
    total = world.pad + world.n_days
    first_day = world.start_day - world.pad
    class_ids = world.class_ids
    branch_ids = tuple(b.branch_id for b in world.branches)
    t_rows: dict[str, list[Any]] = {k: [] for k in schemas.TARIFF_VERSIONS_TRUE.schema.names}
    c_rows: dict[str, list[Any]] = {k: [] for k in schemas.COST_VERSIONS_TRUE.schema.names}
    for s in range(world.n_segments):
        for rows, stack, names in (
            (t_rows, world.price_cents[s : s + 1], ("price_per_day",)),
            (
                c_rows,
                np.stack(
                    [
                        costs.dpu_cents[s],
                        costs.overhead_cents[s],
                        costs.variable_cents[s],
                        costs.maintenance_bp[s],
                    ]
                ),
                (
                    "dpu_per_day",
                    "fixed_daily_overhead",
                    "variable_cost_per_rental",
                    "maintenance_pct",
                ),
            ),
        ):
            idx = _runs(stack)
            ends = np.concatenate([idx[1:], [total]])
            m = len(idx)
            rows["class_id"] += [class_ids[int(world.seg_class[s])]] * m
            rows["branch_id"] += [branch_ids[int(world.seg_branch[s])]] * m
            rows["version"] += list(range(1, m + 1))
            for k, name in enumerate(names):
                rows[name] += stack[k, idx].tolist()
            rows["valid_from"] += (first_day + idx).tolist()
            rows["valid_to"] += np.where(ends >= total, OPEN_END_DAY, first_day + ends).tolist()
            rows["is_current"] += [False] * (m - 1) + [True]
    tariff = pa.Table.from_arrays(
        [
            pa.array(t_rows["class_id"], type=pa.string()),
            pa.array(t_rows["branch_id"], type=pa.string()),
            pa.array(t_rows["version"], type=pa.int32()),
            decimal_from_int(np.asarray(t_rows["price_per_day"], dtype=np.int64), schemas.MONEY),
            date32(np.asarray(t_rows["valid_from"], dtype=np.int64)),
            date32(np.asarray(t_rows["valid_to"], dtype=np.int64)),
            pa.array(t_rows["is_current"], type=pa.bool_()),
        ],
        schema=schemas.TARIFF_VERSIONS_TRUE.schema,
    )
    cost = pa.Table.from_arrays(
        [
            pa.array(c_rows["class_id"], type=pa.string()),
            pa.array(c_rows["branch_id"], type=pa.string()),
            pa.array(c_rows["version"], type=pa.int32()),
            decimal_from_int(np.asarray(c_rows["dpu_per_day"], dtype=np.int64), schemas.MONEY),
            decimal_from_int(
                np.asarray(c_rows["fixed_daily_overhead"], dtype=np.int64), schemas.MONEY
            ),
            decimal_from_int(
                np.asarray(c_rows["variable_cost_per_rental"], dtype=np.int64), schemas.MONEY
            ),
            decimal_from_int(
                np.asarray(c_rows["maintenance_pct"], dtype=np.int64), schemas.FRACTION
            ),
            date32(np.asarray(c_rows["valid_from"], dtype=np.int64)),
            date32(np.asarray(c_rows["valid_to"], dtype=np.int64)),
            pa.array(c_rows["is_current"], type=pa.bool_()),
        ],
        schema=schemas.COST_VERSIONS_TRUE.schema,
    )
    return tariff, cost


def _write_snapshots(
    world: World,
    costs: CostSeries,
    raw_dir: Path,
    meta: dict[str, str],
    row_group_size: int,
) -> tuple[TableWriter, TableWriter]:
    """Daily full snapshots of tariffs and cost rules, partitioned by snapshot month."""
    tw = TableWriter(
        raw_dir / "tariff_snapshots",
        schemas.TARIFF_SNAPSHOTS.schema,
        meta,
        row_group_size,
        "snapshot_month",
    )
    cw = TableWriter(
        raw_dir / "cost_rule_snapshots",
        schemas.COST_RULE_SNAPSHOTS.schema,
        meta,
        row_group_size,
        "snapshot_month",
    )
    total = world.pad + world.n_days
    first_day = world.start_day - world.pad
    labels = np.array([_month_label(first_day + t) for t in range(total)])
    class_ids = world.class_ids
    branch_ids = tuple(b.branch_id for b in world.branches)
    for label in dict.fromkeys(labels.tolist()):
        t_idx = np.flatnonzero(labels == label)
        k, s_count = len(t_idx), world.n_segments
        day_col = np.repeat(first_day + t_idx, s_count)
        seg = np.tile(np.arange(s_count), k)
        tt = np.repeat(t_idx, s_count)
        common = [
            date32(day_col),
            strings_from_codes(world.seg_class[seg], class_ids),
            strings_from_codes(world.seg_branch[seg], branch_ids),
        ]
        cur = pa.array(np.full(len(seg), schemas.VALID_CURRENCY), type=pa.string())
        tw.write(
            pa.Table.from_arrays(
                [*common, decimal_from_int(world.price_cents[seg, tt], schemas.MONEY), cur],
                schema=schemas.TARIFF_SNAPSHOTS.schema,
            ),
            label,
        )
        cw.write(
            pa.Table.from_arrays(
                [
                    *common,
                    decimal_from_int(costs.dpu_cents[seg, tt], schemas.MONEY),
                    decimal_from_int(costs.overhead_cents[seg, tt], schemas.MONEY),
                    decimal_from_int(costs.variable_cents[seg, tt], schemas.MONEY),
                    decimal_from_int(costs.maintenance_bp[seg, tt], schemas.FRACTION),
                ],
                schema=schemas.COST_RULE_SNAPSHOTS.schema,
            ),
            label,
        )
        tw.close_partitions()
        cw.close_partitions()
    return tw, cw


def _ground_truth(
    model: Model,
    seed: int,
    run_id: str,
    stats: dict[str, Any],
    override_ids: list[int],
) -> dict[str, Any]:
    world, cfg = model.world, model.world.cfg
    ev = cfg.events
    br = event_branches(world.branches, cfg)

    def bid(idx: list[int]) -> list[str]:
        return [world.branches[i].branch_id for i in idx]

    def months(m: int) -> str:
        return world.month_label(m - 1).isoformat()

    overhead = {
        spec.class_id: [
            {
                "branch_id": world.branches[int(world.seg_branch[s])].branch_id,
                "fixed_daily_overhead_year0": int(model.costs.overhead_cents[s, world.pad]) / 100,
            }
            for s in range(world.n_segments)
            if int(world.seg_class[s]) == c
        ]
        for c, spec in enumerate(cfg.domain.classes)
    }
    return {
        "run_id": run_id,
        "tier": cfg.tier,
        "seed": seed,
        "config_sha256": cfg.sha256,
        "schema_version": schemas.SCHEMA_VERSION,
        "window": {
            "start_date": cfg.start_date.isoformat(),
            "months": cfg.months,
            "timezone": "Europe/Kyiv",
        },
        "calibration": cfg.calibration.provenance(),
        "demand_scale": model.scale,
        "true_price_elasticity": {c.class_id: c.elasticity for c in cfg.domain.classes},
        "events": {
            "G1": {
                "type": "tariff_change",
                "factor_affected": "price",
                "from": months(ev.G1.month),
                "class_id": ev.G1.class_id,
                "branches": bid(br["G1"]),
                "price_factor": ev.G1.price_factor,
                "persistent": True,
            },
            "G2": {
                "type": "fleet_expansion",
                "factor_affected": "capacity",
                "from": months(ev.G2.month),
                "branch": bid(br["G2"]),
                "fleet_fraction_of_initial": ev.G2.fleet_fraction,
                "vehicles_added": round(ev.G2.fleet_fraction * cfg.n_vehicles),
            },
            "G3": {
                "type": "utilization_shock",
                "factor_affected": "utilization",
                "from": months(ev.G3.month_from),
                "to_exclusive": months(ev.G3.month_to + 1),
                "branch": bid(br["G3"]),
                "demand_multiplier": ev.G3.demand_mult,
            },
            "G4": {
                "type": "mix_shift",
                "factor_affected": "mix",
                "from": months(ev.G4.month),
                "demand_multipliers": ev.G4.demand_mult,
                "persistent": True,
            },
            "G5": {
                "type": "seasonality",
                "factor_affected": "background",
                "index": [round(float(x), 4) for x in cfg.calibration.season_index()],
            },
            "G6": {
                "type": "discount_campaign",
                "factor_affected": "volume_trap",
                "from": months(ev.G6.month_from),
                "to_exclusive": months(ev.G6.month_to + 1),
                "class_id": ev.G6.class_id,
                "branches": bid(br["G6"]),
                "price_factor": world.g6_factor,
                "configured_price_factor": ev.G6.price_factor,
            },
            "G7": {
                "type": "cost_shock",
                "factor_affected": "profit",
                "from": months(ev.G7.month),
                "maintenance_pct_add": ev.G7.maintenance_pct_add,
                "persistent": True,
            },
        },
        "solved_overhead": overhead,
        "notes": list(model.notes),
        "targets": {
            "bookings": cfg.target_bookings,
            "utilization": cfg.target_utilization,
            "expected_completed": round(model.completed_bookings, EXPECTATION_DECIMALS),
            "expected_utilization": round(model.utilisation, EXPECTATION_DECIMALS),
        },
        "realized": stats,
        "price_overrides": override_ids,
    }


def generate(
    tier: Tier,
    seed: int,
    *,
    config_path: Path | None = None,
    calibration_path: Path | None = None,
    out: Path = Path("data"),
    force: bool = False,
) -> RunResult:
    """Generate raw extracts and the ground-truth bundle for one tier and seed.

    Raises:
        ConfigError: the run directory exists and ``force`` is false, or the config is invalid.
    """
    started = time.perf_counter()
    cfg = load_config(tier, config_path, calibration_path)
    model = solve_model(cfg, seed)
    world = model.world
    run_id = run_id_for(cfg, seed)
    raw_dir, truth_dir = out / "raw" / run_id, out / "ground_truth" / run_id
    for directory in (raw_dir, truth_dir):
        if directory.exists():
            if not force:
                raise ConfigError(
                    "run directory exists; use --force to overwrite", path=str(directory)
                )
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
    meta = parquet_metadata(cfg, seed)
    rgs = cfg.row_group_size

    midnight = world.clock.midnight_utc(
        np.arange(world.start_day, world.start_day + world.n_days + 1)
    )
    part_label = _year_label if cfg.partition == "year" else _month_label
    part_key = "extract_year" if cfg.partition == "year" else "extract_month"
    labels = np.array([part_label(world.start_day + d + 1) for d in range(world.n_days)])

    bookings_w = TableWriter(raw_dir / "bookings", schemas.BOOKINGS.schema, meta, rgs, part_key)
    clean_w = TableWriter(truth_dir / "bookings_clean.parquet", schemas.BOOKINGS.schema, meta, rgs)
    defects_w = TableWriter(truth_dir / "defects.parquet", schemas.DEFECTS.schema, meta, rgs)
    maint_w = TableWriter(
        raw_dir / "maintenance" / "part-0000.parquet", schemas.MAINTENANCE.schema, meta, rgs
    )

    rng_defects = make_stream(seed, "defects")
    state = DefectState()
    first_tariff_ts = np.full(
        world.n_segments, int(world.clock.midnight_utc(np.array([world.start_day - world.pad]))[0])
    )
    add_day = np.full(world.plan.n_vehicles + 1, -1, dtype=np.int64)
    sel = world.plan.kind == ADDED
    add_day[world.plan.vehicle[sel]] = world.plan.day[sel]
    removed: list[IntArray] = []
    all_events: list[dict[str, IntArray]] = []
    status_counts = np.zeros(3, dtype=np.int64)
    lost_by_month = np.zeros(cfg.months, dtype=np.int64)
    requests = 0
    override_ids: list[int] = []
    defect_counts: dict[str, int] = dict.fromkeys(schemas.RULE_CODES, 0)
    clean_rows = raw_rows = 0

    chunk: MonthChunk
    for chunk in simulate(model, seed):
        future = np.flatnonzero(add_day > chunk.last_day)
        gone = np.concatenate(removed) if removed else np.zeros(0, dtype=np.int64)
        unavailable = np.unique(np.concatenate([future.astype(np.int64), gone]))
        raw, truth = inject_defects(
            chunk.bookings,
            cfg=cfg,
            state=state,
            rng=rng_defects,
            first_tariff_ts=first_tariff_ts,
            day_last=chunk.last_day,
            unavailable_vehicles=unavailable,
            phantom_base=world.plan.n_vehicles + 1000,
        )
        table = bookings_table(raw, world, midnight)
        codes = labels[raw.block.extract_day]
        for label in dict.fromkeys(codes.tolist()):
            bookings_w.write(table.filter(codes == label), label)
        bookings_w.close_partitions(keep={str(codes[-1])} if len(codes) else set())
        clean_w.write(table.filter(~raw.is_defect))
        defects_w.write(_defects_table(truth, raw))
        m = chunk.maintenance
        maint_w.write(
            pa.Table.from_arrays(
                [
                    pa.array(m["vehicle_id"], type=pa.int64()),
                    timestamp_us(m["start_ts"]),
                    timestamp_us(m["end_ts"]),
                ],
                schema=schemas.MAINTENANCE.schema,
            )
        )
        all_events.append(chunk.fleet_events)
        rem = chunk.fleet_events["kind"] == REMOVED
        removed.append(chunk.fleet_events["vehicle_id"][rem])
        clean = chunk.bookings
        status_counts += np.bincount(clean.status, minlength=3)
        override_ids.extend(clean.booking_id[clean.override].tolist())
        lost_by_month[chunk.month] = int(chunk.lost.sum())
        requests += chunk.requests
        clean_rows += len(clean)
        raw_rows += len(raw.block)
        for rule in truth.rule.tolist():
            defect_counts[rule] += 1

    for w in (bookings_w, clean_w, defects_w, maint_w):
        w.close()

    ev = {k: np.concatenate([e[k] for e in all_events]) for k in all_events[0]}
    fleet_events_w = TableWriter(
        raw_dir / "fleet_events" / "part-0000.parquet", schemas.FLEET_EVENTS.schema, meta, rgs
    )
    fleet_events_w.write(_fleet_events_table(world, ev))
    fleet_events_w.close()
    tariff_w, cost_w = _write_snapshots(world, model.costs, raw_dir, meta, rgs)

    dim_class = pa.table(
        {"class_id": list(world.class_ids), "class_name": [c.name for c in cfg.domain.classes]},
        schema=schemas.DIM_CLASS.schema,
    )
    dim_branch = pa.table(
        {
            "branch_id": [b.branch_id for b in world.branches],
            "branch_name": [b.name for b in world.branches],
            "city": [b.city for b in world.branches],
            "branch_type": [b.branch_type for b in world.branches],
            "price_factor": [b.price_factor for b in world.branches],
            "demand_factor": [b.demand_factor for b in world.branches],
        },
        schema=schemas.DIM_BRANCH.schema,
    )
    write_single(raw_dir / "dim_class.parquet", dim_class, schemas.DIM_CLASS.schema, meta)
    write_single(raw_dir / "dim_branch.parquet", dim_branch, schemas.DIM_BRANCH.schema, meta)

    tariff_true, cost_true = _version_tables(world, model.costs)
    fleet_true = fleet_versions_table(world, ev)
    gold = expected_gold_table(model)
    for name, table, spec in (
        ("tariff_versions_true", tariff_true, schemas.TARIFF_VERSIONS_TRUE),
        ("cost_versions_true", cost_true, schemas.COST_VERSIONS_TRUE),
        ("fleet_versions_true", fleet_true, schemas.FLEET_VERSIONS_TRUE),
        ("expected_gold", gold, schemas.EXPECTED_GOLD),
    ):
        write_single(truth_dir / f"{name}.parquet", table, spec.schema, meta)

    stats = {
        "clean_rows": clean_rows,
        "completed": int(status_counts[0]),
        "cancelled": int(status_counts[1]),
        "no_show": int(status_counts[2]),
        "raw_rows": raw_rows,
        "defect_rows": int(sum(defect_counts.values())),
        "defects_by_rule": defect_counts,
        "requests": requests,
        "lost_demand_total": int(lost_by_month.sum()),
        "lost_demand_by_month": lost_by_month.tolist(),
        "vehicles_ever": world.plan.n_vehicles,
        "price_overrides": len(override_ids),
    }
    # Both JSON files are deterministic (no wall-clock values) and covered by the manifest.
    gt = _ground_truth(model, seed, run_id, stats, override_ids)
    (truth_dir / "ground_truth.json").write_text(
        json.dumps(gt, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    (truth_dir / "config.json").write_text(
        cfg.canonical_json() + "\n", encoding="utf-8", newline="\n"
    )
    stats["seconds"] = round(time.perf_counter() - started, 2)

    manifest_meta = {
        "run_id": run_id,
        "tier": cfg.tier,
        "seed": seed,
        "config_sha256": cfg.sha256,
        "schema_version": schemas.SCHEMA_VERSION,
        "schema_hash": schemas.schema_hash(),
        "generator_version": GENERATOR_VERSION,
    }
    raw_tables = {
        "bookings": bookings_w,
        "tariff_snapshots": tariff_w,
        "cost_rule_snapshots": cost_w,
        "fleet_events": fleet_events_w,
        "maintenance": maint_w,
    }
    raw_manifest_tables: dict[str, tuple[list[Path], str, int]] = {
        name: (w.files, w.hasher.hexdigest(), w.hasher.rows) for name, w in raw_tables.items()
    }
    for name, table, spec in (
        ("dim_class", dim_class, schemas.DIM_CLASS),
        ("dim_branch", dim_branch, schemas.DIM_BRANCH),
    ):
        h = ContentHasher(spec.schema)
        h.update(table)
        raw_manifest_tables[name] = ([raw_dir / f"{name}.parquet"], h.hexdigest(), h.rows)
    manifest_raw = write_manifest(raw_dir, meta=manifest_meta, tables=raw_manifest_tables)

    truth_manifest_tables: dict[str, tuple[list[Path], str, int]] = {
        "bookings_clean": (clean_w.files, clean_w.hasher.hexdigest(), clean_w.hasher.rows),
        "defects": (defects_w.files, defects_w.hasher.hexdigest(), defects_w.hasher.rows),
    }
    for name, table, spec in (
        ("tariff_versions_true", tariff_true, schemas.TARIFF_VERSIONS_TRUE),
        ("cost_versions_true", cost_true, schemas.COST_VERSIONS_TRUE),
        ("fleet_versions_true", fleet_true, schemas.FLEET_VERSIONS_TRUE),
        ("expected_gold", gold, schemas.EXPECTED_GOLD),
    ):
        h = ContentHasher(spec.schema)
        h.update(table.select(spec.schema.names).cast(spec.schema))
        truth_manifest_tables[name] = ([truth_dir / f"{name}.parquet"], h.hexdigest(), h.rows)
    manifest_truth = write_manifest(
        truth_dir,
        meta=manifest_meta,
        tables=truth_manifest_tables,
        extras=(truth_dir / "ground_truth.json", truth_dir / "config.json"),
    )
    return RunResult(run_id, raw_dir, truth_dir, stats, manifest_raw, manifest_truth)


def _defects_table(truth: Any, raw: RawBlock) -> pa.Table:
    descriptions = np.array([_describe(r) for r in truth.rule.tolist()], dtype=object)
    return pa.Table.from_arrays(
        [
            pa.array(truth.booking_id, type=pa.int64()),
            pa.array(truth.extract_seq, type=pa.int64()),
            pa.array(truth.rule, type=pa.string()),
            pa.array(descriptions.tolist(), type=pa.string()),
            pa.array(truth.source_booking_id, type=pa.int64()),
        ],
        schema=schemas.DEFECTS.schema,
    )


def _describe(rule: str) -> str:
    return DESCRIPTIONS[rule]


__all__ = ["RunResult", "generate", "monthly", "run_id_for"]
