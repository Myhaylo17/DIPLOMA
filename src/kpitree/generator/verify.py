"""Verification of a generated run (checks V1 to V11 of the generator spec).

Every check reports pass or fail with the measured numbers. The checks read the files on disk
through DuckDB and PyArrow only, so they are independent of the generator's internal state.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow.parquet as pq

from kpitree.common import db
from kpitree.common.errors import ConfigError
from kpitree.contracts import schemas
from kpitree.generator.clock import US_PER_SECOND, KyivClock, days_since_epoch
from kpitree.generator.config import GeneratorConfig
from kpitree.generator.io import content_hash_of_files, file_sha256
from kpitree.generator.world import add_months

RUN_ID = re.compile(r"^[TSML]-\d+-[0-9a-f]{8}$")


@dataclass(frozen=True)
class Check:
    """One verification result."""

    code: str
    title: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class Report:
    """All checks of a run."""

    run_id: str
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return all(c.passed for c in self.checks)

    def render(self) -> str:
        lines = [f"Verification of {self.run_id}"]
        for c in self.checks:
            lines.append(f"  [{'PASS' if c.passed else 'FAIL'}] {c.code} {c.title}: {c.detail}")
        n_fail = sum(not c.passed for c in self.checks)
        lines.append(f"Result: {'all checks passed' if self.ok else f'{n_fail} check(s) failed'}")
        return "\n".join(lines)


def _glob(path: Path) -> str:
    return (path / "**" / "*.parquet").as_posix() if path.is_dir() else path.as_posix()


def _files(path: Path) -> list[Path]:
    return sorted(path.rglob("*.parquet")) if path.is_dir() else [path]


def verify_run(run_id: str, data_dir: Path = Path("data"), *, memory_limit: str = "4GB") -> Report:
    """Run checks V1 to V11 on ``data_dir/{raw,ground_truth}/<run_id>``.

    Raises:
        ConfigError: malformed run id or missing run directories.
    """
    if not RUN_ID.match(run_id):
        raise ConfigError("malformed run id", run_id=run_id)
    raw, truth = data_dir / "raw" / run_id, data_dir / "ground_truth" / run_id
    if not raw.is_dir() or not truth.is_dir():
        raise ConfigError("run not found", raw=str(raw), truth=str(truth))
    gt = json.loads((truth / "ground_truth.json").read_text(encoding="utf-8"))
    cfg = GeneratorConfig.model_validate_json((truth / "config.json").read_text(encoding="utf-8"))
    if not (cfg.sha256 == gt["config_sha256"] and run_id.endswith(f"-{cfg.sha256[:8]}")):
        raise ConfigError(
            "stored configuration does not match the run id",
            run_id=run_id,
            stored_sha256=cfg.sha256,
            ground_truth_sha256=gt["config_sha256"],
        )
    con = db.connect(memory_limit=memory_limit)
    sources = {
        "raw_bookings": raw / "bookings",
        "clean": truth / "bookings_clean.parquet",
        "defects": truth / "defects.parquet",
        "tariffs": truth / "tariff_versions_true.parquet",
        "costs": truth / "cost_versions_true.parquet",
        "fleet": truth / "fleet_versions_true.parquet",
        "gold": truth / "expected_gold.parquet",
        "maint": raw / "maintenance",
    }
    for name, path in sources.items():
        con.execute(
            f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{_glob(path)}', hive_partitioning=false)"
        )

    start = cfg.start_date
    clock = KyivClock(start, add_months(start, cfg.months))
    day0 = days_since_epoch(start)
    w_start = int(clock.midnight_utc(np.array([day0]))[0])
    w_end = int(clock.midnight_utc(np.array([days_since_epoch(add_months(start, cfg.months))]))[0])
    checks = [
        _v1(raw, truth),
        _v2(con),
        _v3(con),
        _v4(con),
        _v5(con),
        _v6(con),
        _v7(con, cfg, w_start, w_end, gt),
        _v8(con, cfg),
        _v9(con, cfg, gt),
        _v10(raw, truth),
        _v11(con),
    ]
    return Report(run_id, tuple(checks))


def _scalar(con: duckdb.DuckDBPyConnection, sql: str) -> Any:
    row = con.execute(sql).fetchone()
    return None if row is None else row[0]


def _v1(raw: Path, truth: Path) -> Check:
    bad: list[str] = []
    checked = 0
    layout = {
        "bookings": raw / "bookings",
        "tariff_snapshots": raw / "tariff_snapshots",
        "cost_rule_snapshots": raw / "cost_rule_snapshots",
        "fleet_events": raw / "fleet_events",
        "maintenance": raw / "maintenance",
        "dim_class": raw / "dim_class.parquet",
        "dim_branch": raw / "dim_branch.parquet",
        "bookings_clean": truth / "bookings_clean.parquet",
        "tariff_versions_true": truth / "tariff_versions_true.parquet",
        "cost_versions_true": truth / "cost_versions_true.parquet",
        "fleet_versions_true": truth / "fleet_versions_true.parquet",
        "defects": truth / "defects.parquet",
        "expected_gold": truth / "expected_gold.parquet",
    }
    for name, path in layout.items():
        spec = schemas.TABLES_BY_NAME[name]
        for f in _files(path):
            checked += 1
            actual = pq.read_schema(f).remove_metadata()
            if not actual.equals(spec.schema.remove_metadata(), check_metadata=False):
                bad.append(f"{name}:{f.name}")
    return Check(
        "V1", "schema conformance", not bad, f"{checked} files checked, {len(bad)} differ {bad[:3]}"
    )


def _v2(con: duckdb.DuckDBPyConnection) -> Check:
    n = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT start_ts, lag(end_ts) OVER (PARTITION BY vehicle_id ORDER BY start_ts) AS prev_end
             FROM clean WHERE status = 'completed') WHERE prev_end > start_ts""",
    )
    total = _scalar(con, "SELECT count(*) FROM clean WHERE status = 'completed'")
    return Check(
        "V2",
        "no overlapping completed bookings per vehicle",
        n == 0,
        f"{n} overlaps in {total} rentals",
    )


def _v3(con: duckdb.DuckDBPyConnection) -> Check:
    n = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT c.booking_id, count(t.version) AS k
             FROM (SELECT booking_id, class_id, branch_id,
                          CAST(timezone('Europe/Kyiv', booking_ts) AS DATE) AS bdate FROM clean) c
             LEFT JOIN tariffs t ON t.class_id = c.class_id AND t.branch_id = c.branch_id
                  AND c.bdate >= t.valid_from AND c.bdate < t.valid_to
             GROUP BY c.booking_id) WHERE k <> 1""",
    )
    return Check(
        "V3",
        "exactly one tariff version on the booking date",
        n == 0,
        f"{n} bookings without exactly one",
    )


def _v4(con: duckdb.DuckDBPyConnection) -> Check:
    problems = 0
    detail = []
    for table, cols in (("tariffs", "class_id, branch_id"), ("costs", "class_id, branch_id")):
        gaps = _scalar(
            con,
            f"""SELECT count(*) FROM (
                  SELECT valid_to, lead(valid_from) OVER (PARTITION BY {cols} ORDER BY version) AS nxt
                  FROM {table}) WHERE nxt IS NOT NULL AND nxt <> valid_to""",
        )
        current = _scalar(
            con,
            f"""SELECT count(*) FROM (SELECT {cols}, sum(CASE WHEN is_current THEN 1 ELSE 0 END) k,
                  max(valid_to) mx FROM {table} GROUP BY {cols})
                WHERE k <> 1 OR mx <> DATE '9999-12-31'""",
        )
        empty = _scalar(con, f"SELECT count(*) FROM {table} WHERE valid_from >= valid_to")
        problems += gaps + current + empty
        detail.append(
            f"{table}: {gaps} gaps, {current} segments without exactly one open current version, "
            f"{empty} empty versions"
        )
    fleet = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT valid_to, lead(valid_from) OVER (PARTITION BY vehicle_id ORDER BY version) AS nxt
             FROM fleet) WHERE nxt IS NOT NULL AND nxt <> valid_to""",
    )
    empty_fleet = _scalar(con, "SELECT count(*) FROM fleet WHERE valid_from >= valid_to")
    problems += fleet + empty_fleet
    detail.append(f"fleet: {fleet} gaps, {empty_fleet} empty versions")
    return Check("V4", "versions contiguous, one current", problems == 0, "; ".join(detail))


def _v5(con: duckdb.DuckDBPyConnection) -> Check:
    outside = _scalar(
        con,
        """SELECT count(*) FROM clean b WHERE b.status = 'completed' AND NOT EXISTS (
             SELECT 1 FROM fleet f WHERE f.vehicle_id = b.vehicle_id AND f.class_id = b.class_id
               AND f.branch_id = b.branch_id AND f.valid_from <= b.start_ts AND b.end_ts <= f.valid_to)""",
    )
    pickup = _scalar(
        con,
        """SELECT count(*) FROM clean b WHERE b.status <> 'completed' AND NOT EXISTS (
             SELECT 1 FROM fleet f WHERE f.vehicle_id = b.vehicle_id
               AND f.valid_from <= b.start_ts AND b.start_ts < f.valid_to)""",
    )
    in_maint = _scalar(
        con,
        """SELECT count(*) FROM clean b JOIN maint m ON m.vehicle_id = b.vehicle_id
           WHERE b.status = 'completed' AND m.start_ts < b.end_ts AND m.end_ts > b.start_ts""",
    )
    return Check(
        "V5",
        "vehicle in fleet and in service for the whole rental",
        outside == 0 and pickup == 0 and in_maint == 0,
        f"{outside} rentals outside the fleet window, {in_maint} during maintenance; "
        f"{pickup} cancelled or no-show rows with a pickup outside the fleet",
    )


def _v6(con: duckdb.DuckDBPyConnection) -> Check:
    order = _scalar(
        con, "SELECT count(*) FROM clean WHERE NOT (booking_ts <= start_ts AND start_ts < end_ts)"
    )
    cancel = _scalar(
        con,
        """SELECT count(*) FROM clean WHERE
             (status = 'cancelled' AND (cancelled_ts IS NULL OR cancelled_ts < booking_ts OR cancelled_ts > start_ts))
          OR (status <> 'cancelled' AND cancelled_ts IS NOT NULL)""",
    )
    return Check(
        "V6",
        "booking_ts <= start_ts < end_ts; cancellation timestamps consistent",
        order == 0 and cancel == 0,
        f"{order} ordering violations, {cancel} cancellation inconsistencies",
    )


def _v7(
    con: duckdb.DuckDBPyConnection, cfg: Any, w_start: int, w_end: int, gt: dict[str, Any]
) -> Check:
    completed = _scalar(con, "SELECT count(*) FROM clean WHERE status = 'completed'")
    rows = _scalar(con, "SELECT count(*) FROM clean")
    rented_us = _scalar(
        con,
        f"""SELECT sum(epoch_us(least(end_ts, make_timestamptz({w_end}))) - epoch_us(start_ts))
            FROM clean WHERE status = 'completed'""",
    )
    in_fleet_us = _scalar(
        con,
        f"""SELECT sum(epoch_us(least(valid_to, make_timestamptz({w_end}))) - epoch_us(greatest(valid_from, make_timestamptz({w_start}))))
            FROM fleet""",
    )
    maint_us = _scalar(
        con,
        f"""SELECT coalesce(sum(epoch_us(least(end_ts, make_timestamptz({w_end}))) - epoch_us(greatest(start_ts, make_timestamptz({w_start})))), 0)
            FROM maint""",
    )
    day = 86_400 * US_PER_SECOND
    available = (in_fleet_us - maint_us) / day
    util = (rented_us / day) / available
    maint_share = maint_us / in_fleet_us
    book_err = completed / cfg.target_bookings - 1.0
    ok_b = abs(book_err) <= cfg.bookings_tolerance
    ok_u = abs(util - cfg.target_utilization) <= cfg.utilization_tolerance
    return Check(
        "V7",
        "bookings and utilisation within tier targets",
        ok_b and ok_u,
        f"completed {completed} vs target {cfg.target_bookings} ({book_err:+.1%}, tolerance "
        f"{cfg.bookings_tolerance:.0%}); all clean rows {rows}; utilisation {util:.3f} vs "
        f"{cfg.target_utilization} (tolerance {cfg.utilization_tolerance}); maintenance "
        f"{maint_share:.1%} of in-fleet days; lost demand {gt['realized']['lost_demand_total']}",
    )


def _v8(con: duckdb.DuckDBPyConnection, cfg: Any) -> Check:
    total = _scalar(con, "SELECT count(*) FROM defects")
    clean_rows = _scalar(con, "SELECT count(*) FROM clean")
    by_rule = dict(con.execute("SELECT rule_code, count(*) FROM defects GROUP BY 1").fetchall())
    problems: list[str] = []
    parts: list[str] = []
    for rule, share in cfg.defects.shares.items():
        expected = share * total
        got = by_rule.get(rule, 0)
        parts.append(f"{rule}={got}")
        if abs(got - expected) > max(0.10 * expected, 1.0):
            problems.append(f"{rule}: {got} vs {expected:.1f}")
    rate = total / clean_rows
    if abs(rate - cfg.defects.rate) > 0.10 * cfg.defects.rate:
        problems.append(f"rate {rate:.4f} vs {cfg.defects.rate}")
    in_clean = _scalar(
        con,
        "SELECT count(*) FROM defects d JOIN clean c ON c.extract_seq = d.extract_seq",
    )
    extra = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT * FROM raw_bookings WHERE extract_seq NOT IN (SELECT extract_seq FROM defects)
             EXCEPT SELECT * FROM clean)""",
    )
    missing = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT * FROM clean
             EXCEPT SELECT * FROM raw_bookings WHERE extract_seq NOT IN (SELECT extract_seq FROM defects))""",
    )
    ok = not problems and in_clean == 0 and extra == 0 and missing == 0
    return Check(
        "V8",
        "defects: counts per rule, absent from clean, raw minus defects equals clean",
        ok,
        f"{total} defects on {clean_rows} clean rows ({rate:.2%}); {', '.join(parts)}; "
        f"{in_clean} defect rows inside clean; raw-minus-defects differs from clean by "
        f"{extra} extra and {missing} missing rows; {problems or 'counts within tolerance'}",
    )


def _month_index(iso: str, cfg: Any) -> int:
    """1-based month number of an ISO date inside the simulated window."""
    d = date.fromisoformat(iso)
    return int((d.year - cfg.start_date.year) * 12 + d.month - cfg.start_date.month + 1)


def _in(column: str, values: list[str]) -> str:
    """SQL ``column IN (...)`` over ids that come from the run's own ground-truth file."""
    return f"{column} IN ({','.join(repr(v) for v in values)})"


def _period(lo: int, hi: int) -> str:
    """SQL predicate for months ``lo..hi`` (1-based, inclusive) of the window."""
    return (
        f"period >= (SELECT min(period) FROM gold) + INTERVAL ({lo - 1}) MONTH "
        f"AND period < (SELECT min(period) FROM gold) + INTERVAL ({hi}) MONTH"
    )


def _ratio(
    con: duckdb.DuckDBPyConnection, num: str, den: str, where: str, scope: str = "TRUE"
) -> float:
    """``sum(num) / sum(den)`` over the gold rows matching ``scope`` within ``where``."""
    value = _scalar(
        con,
        f"SELECT sum({num}) FILTER (WHERE {scope}) / sum({den}) FILTER (WHERE {scope}) "
        f"FROM gold WHERE {where}",
    )
    return float(value)


def _relative_utilisation(
    con: duckdb.DuckDBPyConnection, inside: str, control: str, lo: int, hi: int
) -> float:
    """Utilisation of the ``inside`` segments divided by that of the ``control`` segments."""
    where = _period(lo, hi)
    return _ratio(con, "rented_days", "available_days", where, inside) / _ratio(
        con, "rented_days", "available_days", where, control
    )


def _v9(con: duckdb.DuckDBPyConnection, cfg: Any, gt: dict[str, Any]) -> Check:
    """Every planted event must show up in ``expected_gold`` in its documented direction."""
    ev = gt["events"]
    base_to = cfg.baseline_months
    notes: list[str] = []
    ok_all = True

    def record(ok: bool, text: str) -> None:
        nonlocal ok_all
        ok_all &= ok
        notes.append(text if ok else f"{text} (FAILED)")

    # G1: the tariff steps up for the class, and the realised price per rented day of those
    # segments follows it (rentals booked before the change still pay the old tariff, so the
    # month after the event is compared with the month before it).
    g1 = ev["G1"]
    m1 = _month_index(g1["from"], cfg)
    after_month = min(m1 + 1, cfg.months)
    hit = f"{_in('class_id', [g1['class_id']])} AND {_in('branch_id', g1['branches'])}"
    gold_ratio = _ratio(
        con, "revenue", "rented_days", _period(after_month, after_month), hit
    ) / _ratio(con, "revenue", "rented_days", _period(m1 - 1, m1 - 1), hit)
    tariff_ratio = _tariff_ratio(con, g1, cfg, m1 - 1, after_month)
    record(
        tariff_ratio >= 1.0 + 0.5 * (g1["price_factor"] - 1.0)
        and gold_ratio >= 1.0 + 0.5 * (tariff_ratio - 1.0),
        f"G1 tariff x{tariff_ratio:.3f}, expected revenue per rented day x{gold_ratio:.3f} "
        f"(price factor {g1['price_factor']})",
    )

    # G2: fleet jumps in the branch and its utilisation falls against the control branches.
    g2 = ev["G2"]
    m2 = _month_index(g2["from"], cfg)
    in2 = _in("branch_id", g2["branch"])
    fleet = [
        float(_scalar(con, f"SELECT sum(fleet_count) FROM gold WHERE {in2} AND {_period(m, m)}"))
        for m in (m2 - 1, m2)
    ]
    quiet = [b for b in _branches(con) if b not in g2["branch"] and b not in ev["G3"]["branch"]]
    rel_before = _relative_utilisation(con, in2, _in("branch_id", quiet), 1, base_to)
    rel_after = _relative_utilisation(con, in2, _in("branch_id", quiet), m2, m2 + 2)
    record(
        fleet[1] - fleet[0] >= 0.8 * g2["vehicles_added"] and rel_after < rel_before,
        f"G2 fleet {fleet[0]:.0f}->{fleet[1]:.0f} (+{g2['vehicles_added']} planned), relative "
        f"utilisation x{rel_after / rel_before:.3f}",
    )

    # G3: utilisation of the branch falls against the control branches.
    g3 = ev["G3"]
    lo3, hi3 = _month_index(g3["from"], cfg), _month_index(g3["to_exclusive"], cfg) - 1
    in3 = _in("branch_id", g3["branch"])
    control3 = _in("branch_id", [b for b in _branches(con) if b not in g3["branch"] + g2["branch"]])
    r3 = _relative_utilisation(con, in3, control3, lo3, hi3) / _relative_utilisation(
        con, in3, control3, 1, base_to
    )
    record(r3 <= 0.92, f"G3 relative utilisation x{r3:.3f} vs baseline")

    # G4: the boosted class gains booking share.
    g4 = ev["G4"]
    boosted = max(g4["demand_multipliers"], key=lambda k: g4["demand_multipliers"][k])
    lo4 = _month_index(g4["from"], cfg)
    share = [
        float(
            _scalar(
                con,
                f"SELECT sum(bookings_count) FILTER (WHERE class_id = '{boosted}') "
                f"/ sum(bookings_count) FROM gold WHERE {w}",
            )
        )
        for w in (_period(1, base_to), _period(lo4, cfg.months))
    ]
    record(share[1] > share[0], f"G4 {boosted} booking share {share[0]:.3f}->{share[1]:.3f}")

    # G6: campaign segments run at a loss while their utilisation rises against the others.
    g6 = ev["G6"]
    lo6, hi6 = _month_index(g6["from"], cfg), _month_index(g6["to_exclusive"], cfg) - 1
    camp = f"class_id = '{g6['class_id']}' AND {_in('branch_id', g6['branches'])}"
    neg = _scalar(
        con,
        f"SELECT count(*) FROM gold WHERE {camp} AND {_period(lo6, hi6)} "
        "AND profit < 0 AND revenue > 0",
    )
    r6 = _relative_utilisation(con, camp, f"NOT ({camp})", lo6, hi6) / _relative_utilisation(
        con, camp, f"NOT ({camp})", 1, base_to
    )
    record(
        neg >= 1 and r6 > 1.0,
        f"G6 {neg} negative-margin segment-months, relative utilisation x{r6:.3f} "
        f"(price factor {g6['price_factor']})",
    )

    # G7: the variable-cost share of revenue steps up by about the maintenance increase.
    m7 = _month_index(ev["G7"]["from"], cfg)
    add = ev["G7"]["maintenance_pct_add"]
    share7 = [_ratio(con, "variable_costs", "revenue", _period(m, m)) for m in (m7 - 1, m7)]
    record(
        share7[1] - share7[0] >= 0.7 * add,
        f"G7 variable cost share of revenue {share7[0]:.3f}->{share7[1]:.3f} (+{add} planned)",
    )
    return Check("V9", "planted events visible in expected_gold", ok_all, "; ".join(notes))


def _tariff_ratio(
    con: duckdb.DuckDBPyConnection, g1: dict[str, Any], cfg: Any, before: int, after: int
) -> float:
    """Mean tariff of the G1 segments on the 15th of month ``after`` over that of ``before``."""
    start = cfg.start_date

    def mid(month: int) -> str:
        total = start.year * 12 + start.month - 1 + month - 1
        return date(total // 12, total % 12 + 1, 15).isoformat()

    sql = (
        "SELECT avg(price_per_day) FROM tariffs WHERE class_id = ? AND "
        f"{_in('branch_id', g1['branches'])} AND valid_from <= CAST(? AS DATE) "
        "AND CAST(? AS DATE) < valid_to"
    )
    prices = []
    for month in (before, after):
        row = con.execute(sql, [g1["class_id"], mid(month), mid(month)]).fetchone()
        prices.append(float(row[0]) if row else float("nan"))
    return prices[1] / prices[0]


def _branches(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [str(r[0]) for r in con.execute("SELECT DISTINCT branch_id FROM gold").fetchall()]


def _v10(raw: Path, truth: Path) -> Check:
    problems: list[str] = []
    n_files = 0
    n_tables = 0
    for directory in (raw, truth):
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        by_table: dict[str, list[Path]] = {}
        for entry in manifest["files"]:
            path = directory / entry["path"]
            n_files += 1
            if file_sha256(path) != entry["sha256"]:
                problems.append(f"sha256 {entry['path']}")
            if entry["table"] is not None:
                by_table.setdefault(entry["table"], []).append(path)
                if pq.ParquetFile(path).metadata.num_rows != entry["rows"]:
                    problems.append(f"rows {entry['path']}")
        for table, files in by_table.items():
            n_tables += 1
            spec = schemas.TABLES_BY_NAME[table]
            digest, rows = content_hash_of_files(sorted(files), spec.schema)
            info = manifest["tables"][table]
            if digest != info["content_hash"] or rows != info["rows"]:
                problems.append(f"content {table}")
    return Check(
        "V10",
        "manifest hashes match files",
        not problems,
        f"{n_files} files and {n_tables} tables re-hashed, {len(problems)} mismatches {problems[:3]}",
    )


MONEY_COLUMNS = frozenset(
    {
        "price_total",
        "price_per_day",
        "dpu_per_day",
        "fixed_daily_overhead",
        "variable_cost_per_rental",
        "revenue",
        "variable_costs",
        "fixed_costs",
        "profit",
    }
)


def _v11(con: duckdb.DuckDBPyConnection) -> Check:
    bad = _scalar(
        con, "SELECT count(*) FROM clean WHERE price_total IS NOT NULL AND price_total <= 0"
    )
    wrong = [
        f"{spec.name}.{f.name}:{f.type}"
        for spec in schemas.ALL_TABLES
        for f in spec.schema
        if f.name in MONEY_COLUMNS and f.type != schemas.MONEY
    ]
    return Check(
        "V11",
        "money is decimal128(12,2), never float",
        bad == 0 and not wrong,
        f"{bad} non-positive prices; money columns with a different type: {wrong or 'none'}",
    )
