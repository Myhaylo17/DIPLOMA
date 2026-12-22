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

from kpitree.common.errors import ConfigError
from kpitree.contracts import schemas
from kpitree.generator.clock import US_PER_SECOND, KyivClock, days_since_epoch
from kpitree.generator.config import load_config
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
    cfg = load_config(gt["tier"])
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{memory_limit}'")
    con.execute("SET TimeZone='UTC'")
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
        problems += gaps + current
        detail.append(
            f"{table}: {gaps} gaps, {current} segments without exactly one open current version"
        )
    fleet = _scalar(
        con,
        """SELECT count(*) FROM (
             SELECT valid_to, lead(valid_from) OVER (PARTITION BY vehicle_id ORDER BY version) AS nxt
             FROM fleet) WHERE nxt IS NOT NULL AND nxt <> valid_to""",
    )
    problems += fleet
    detail.append(f"fleet: {fleet} gaps")
    return Check("V4", "versions contiguous, one current", problems == 0, "; ".join(detail))


def _v5(con: duckdb.DuckDBPyConnection) -> Check:
    outside = _scalar(
        con,
        """SELECT count(*) FROM clean b WHERE b.status = 'completed' AND NOT EXISTS (
             SELECT 1 FROM fleet f WHERE f.vehicle_id = b.vehicle_id AND f.class_id = b.class_id
               AND f.branch_id = b.branch_id AND f.valid_from <= b.start_ts AND b.end_ts <= f.valid_to)""",
    )
    in_maint = _scalar(
        con,
        """SELECT count(*) FROM clean b JOIN maint m ON m.vehicle_id = b.vehicle_id
           WHERE b.status = 'completed' AND m.start_ts < b.end_ts AND m.end_ts > b.start_ts""",
    )
    return Check(
        "V5",
        "vehicle in fleet and in service for the whole rental",
        outside == 0 and in_maint == 0,
        f"{outside} rentals outside the fleet window, {in_maint} during maintenance",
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


def _v9(con: duckdb.DuckDBPyConnection, cfg: Any, gt: dict[str, Any]) -> Check:
    ev = gt["events"]
    months = cfg.months
    notes: list[str] = []
    ok_all = True

    def relative_util(branch_ids: list[str], exclude: list[str], m_from: int, m_to: int) -> float:
        """Utilisation of ``branch_ids`` divided by that of all branches outside both lists."""
        inside = ",".join(f"'{b}'" for b in branch_ids)
        outside = ",".join(f"'{b}'" for b in [*branch_ids, *exclude])
        q = f"""SELECT
                  sum(rented_days) FILTER (WHERE branch_id IN ({inside}))
                    / sum(available_days) FILTER (WHERE branch_id IN ({inside})),
                  sum(rented_days) FILTER (WHERE branch_id NOT IN ({outside}))
                    / sum(available_days) FILTER (WHERE branch_id NOT IN ({outside}))
                FROM gold
                WHERE period >= (SELECT min(period) FROM gold) + INTERVAL ({m_from - 1}) MONTH
                  AND period < (SELECT min(period) FROM gold) + INTERVAL ({m_to}) MONTH"""
        a, b = con.execute(q).fetchone() or (0.0, 1.0)
        return float(a) / float(b)

    base_to = cfg.baseline_months
    # G1: tariff up for the class in the affected branches
    g1_b = ",".join(f"'{b}'" for b in ev["G1"]["branches"])
    g1 = con.execute(
        f"""WITH t AS (SELECT class_id, branch_id, price_per_day, valid_from FROM tariffs
                      WHERE class_id = '{ev["G1"]["class_id"]}' AND branch_id IN ({g1_b}))
            SELECT count(*), min(a.price_per_day / b.price_per_day)
            FROM t a JOIN t b ON a.class_id = b.class_id AND a.branch_id = b.branch_id
            WHERE a.valid_from = DATE '{ev["G1"]["from"]}'
              AND b.valid_from = (SELECT max(valid_from) FROM t x WHERE x.class_id = a.class_id
                                  AND x.branch_id = a.branch_id AND x.valid_from < a.valid_from)""",
    ).fetchone()
    ok = bool(g1 and g1[0] > 0 and g1[1] >= 1.05)
    ok_all &= ok
    notes.append(
        f"G1 price step x{g1[1]:.3f} in {g1[0]} segments" if g1 and g1[0] else "G1 no step found"
    )
    # G2: capacity up in the branch
    br2 = ev["G2"]["branch"][0]
    f = con.execute(
        f"""SELECT sum(fleet_count) FILTER (WHERE period = DATE '{ev["G2"]["from"]}'),
                   sum(fleet_count) FILTER (WHERE period = DATE '{ev["G2"]["from"]}' - INTERVAL 1 MONTH)
            FROM gold WHERE branch_id = '{br2}'"""
    ).fetchone()
    added = ev["G2"]["vehicles_added"]
    ok = bool(f and f[0] - f[1] >= 0.8 * added)
    ok_all &= ok
    notes.append(f"G2 fleet {f[1]:.0f}->{f[0]:.0f} (+{added} planned)" if f else "G2 n/a")
    # G3: utilisation of the branch drops relative to the others
    br3 = ev["G3"]["branch"]
    m3a = (
        (date.fromisoformat(ev["G3"]["from"]).year - cfg.start_date.year) * 12
        + date.fromisoformat(ev["G3"]["from"]).month
        - cfg.start_date.month
        + 1
    )
    m3b = (
        (date.fromisoformat(ev["G3"]["to"]).year - cfg.start_date.year) * 12
        + date.fromisoformat(ev["G3"]["to"]).month
        - cfg.start_date.month
        + 1
    )
    r_base = relative_util(br3, ev["G2"]["branch"], 1, base_to)
    r_g3 = relative_util(br3, ev["G2"]["branch"], m3a, m3b)
    ok = r_g3 / r_base <= 0.92
    ok_all &= ok
    notes.append(f"G3 relative utilisation x{r_g3 / r_base:.3f} vs baseline")
    # G4: class mix shifts towards the boosted class
    boosted = max(ev["G4"]["demand_multipliers"], key=lambda k: ev["G4"]["demand_multipliers"][k])
    m4 = (
        (date.fromisoformat(ev["G4"]["from"]).year - cfg.start_date.year) * 12
        + date.fromisoformat(ev["G4"]["from"]).month
        - cfg.start_date.month
        + 1
    )

    def share(lo: int, hi: int) -> float:
        value = _scalar(
            con,
            f"""SELECT sum(bookings_count) FILTER (WHERE class_id = '{boosted}')
                       / sum(bookings_count) FROM gold
                WHERE period >= (SELECT min(period) FROM gold) + INTERVAL ({lo - 1}) MONTH
                  AND period < (SELECT min(period) FROM gold) + INTERVAL ({hi}) MONTH""",
        )
        return float(value)

    s_before, s_after = share(1, base_to), share(m4, months)
    ok = s_after > s_before
    ok_all &= ok
    notes.append(f"G4 {boosted} share {s_before:.3f}->{s_after:.3f}")
    # G6: negative margin in a campaign segment-month, utilisation up
    g6 = ev["G6"]
    g6_b = ",".join(f"'{b}'" for b in g6["branches"])
    neg = _scalar(
        con,
        f"""SELECT count(*) FROM gold WHERE class_id = '{g6["class_id"]}' AND branch_id IN ({g6_b})
            AND period >= DATE '{g6["from"]}' AND period <= DATE '{g6["to"]}' AND profit < 0 AND revenue > 0""",
    )
    ok = neg >= 1
    ok_all &= ok
    notes.append(f"G6 {neg} negative-margin segment-months (price factor {g6['price_factor']})")
    # G7: maintenance share of revenue steps up
    c7 = con.execute(
        f"""SELECT min(a.maintenance_pct - b.maintenance_pct)
            FROM costs a JOIN costs b ON a.class_id = b.class_id AND a.branch_id = b.branch_id
              AND a.version = b.version + 1 WHERE a.valid_from = DATE '{ev["G7"]["from"]}'"""
    ).fetchone()
    ok = bool(c7 and c7[0] is not None and float(c7[0]) >= ev["G7"]["maintenance_pct_add"] - 1e-9)
    ok_all &= ok
    notes.append(
        f"G7 maintenance_pct step +{float(c7[0]):.4f}" if c7 and c7[0] is not None else "G7 no step"
    )
    return Check("V9", "planted events visible in expected_gold", ok_all, "; ".join(notes))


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
            by_table.setdefault(entry["table"], []).append(path)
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
