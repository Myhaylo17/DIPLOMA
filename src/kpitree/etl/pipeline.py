"""One ETL run: raw → bronze (incremental) → DQ gate → silver → gold → atomic publish.

Bronze is append-only and incremental. DQ, silver and gold are rebuilt from all of bronze on
every run (ADR-0013): an overlap (R03) can be decided only when both rows are known, and a row
of a later batch may have been booked earlier than a row already accepted, so judgements are
global and deterministic over bronze, not frozen per batch. A rebuild over the same bronze gives
the same content hashes, which is what makes a re-run idempotent.

The pipeline never reads the ground truth; :mod:`kpitree.etl.verify` does that afterwards.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from kpitree.common.db import BUSINESS_TZ, connect, fetch_one, scalar
from kpitree.common.errors import DataQualityError, KpiTreeError
from kpitree.common.hashing import file_sha256
from kpitree.common.settings import Settings
from kpitree.common.sql import ident, statement
from kpitree.contracts import pipeline as pc
from kpitree.contracts import schemas
from kpitree.contracts.schemas import TableSpec
from kpitree.etl import batches, bronze
from kpitree.etl.config import EtlConfig
from kpitree.etl.io import (
    bind_table,
    hash_query,
    reader,
    select_ordered,
    write_json,
    write_stream,
)
from kpitree.etl.paths import RunPaths
from kpitree.etl.publish import archive_outgoing, prune_releases, publish, validate
from kpitree.quality import gate
from kpitree.quality.contracts import validate_batch

ETL_VERSION = "1.0.0"
PKG = "kpitree.etl"
LOG = logging.getLogger(__name__)

# Tables written to the published database, and tables exported to silver Parquet.
SERVED: tuple[TableSpec, ...] = (
    pc.DIM_TARIFFS,
    pc.DIM_COST_RULES,
    pc.DIM_FLEET,
    *[t for t in pc.GOLD_TABLES if t is not pc.ETL_META],
    *pc.DQ_TABLES,
)
SILVER_EXPORT: tuple[TableSpec, ...] = (
    pc.SILVER_BOOKINGS,
    pc.DIM_TARIFFS,
    pc.DIM_COST_RULES,
    pc.DIM_FLEET,
    pc.SILVER_MAINTENANCE,
    *pc.DQ_TABLES,
)
# Tables of one batch of vehicles, in order of dependency: name -> statement in gold.sql.
BATCH_CHAIN = {
    "fleet_days": "fleet_days_body",
    "maint_days": "maint_days_body",
    "rental_pieces": "rental_pieces_body",
    "vehicle_days_batch": "vehicle_days_body",
    "batch_day_sums": "vehicle_day_sums_body",
}


@dataclass
class EtlResult:
    """Outcome of one run (also written to ``silver/<run>/manifest.json``).

    Attributes:
        run_id: Run.
        batch_id: New bronze batch, ``None`` for a run without new rows.
        status: ``succeeded`` or ``noop``.
        new_rows: New bronze rows per raw table.
        gate: Rows rejected per error rule, over all of bronze.
        tables: ``layer.name -> {"rows", "content_hash"}``.
        content_hash: Hash over all table hashes.
        as_of: Last snapshot date (data as-of, local).
        seconds: Wall time per step.
        publish_retries: Failed replace attempts before the publish went through.
        gold_batches: Batches of vehicles gold was built in (ADR-0023).
    """

    run_id: str
    batch_id: str | None
    status: str
    new_rows: dict[str, int]
    gate: dict[str, int]
    tables: dict[str, dict[str, Any]]
    content_hash: str
    as_of: str
    seconds: dict[str, float] = field(default_factory=dict)
    publish_retries: int = 0
    gold_batches: int = 0


def _sql(file: str, name: str) -> str:
    return statement(PKG, file, name)


def _scalar(
    con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, object] | None = None
) -> Any:
    return scalar(con, sql, params)


def _fail_on(con: duckdb.DuckDBPyConnection, sql: str, what: str, **params: object) -> None:
    rows = con.execute(sql, params or None).fetchall()
    bad = [r for r in rows if r[-1]]
    if bad:
        raise DataQualityError(f"{what} failed", problems=[tuple(map(str, r)) for r in bad])


def _build_scd2(con: duckdb.DuckDBPyConnection) -> None:
    _fail_on(con, _sql("scd2.sql", "conflicting_snapshots"), "snapshot consistency")
    con.execute(_sql("scd2.sql", "dim_tariffs"))
    con.execute(_sql("scd2.sql", "dim_cost_rules"))
    con.execute(_sql("scd2.sql", "dim_fleet"), {"tz": BUSINESS_TZ})
    _fail_on(con, _sql("scd2.sql", "scd2_violations"), "SCD2 invariants")
    _fail_on(con, _sql("scd2.sql", "fleet_violations"), "fleet SCD2 invariants")


def _raw_payload_expr() -> str:
    cols = ", ".join(f"{ident(n)} := b.{ident(n)}" for n in schemas.BOOKINGS.schema.names)
    return f"CAST(to_json(struct_pack({cols})) AS VARCHAR)"


def _build_dq(
    con: duckdb.DuckDBPyConnection,
    paths: RunPaths,
    cfg: EtlConfig,
    *,
    current_batch: str,
    mode: str,
    now: datetime,
    ledger: list[dict[str, Any]],
) -> gate.GateResult:
    result = gate.apply_error_rules(con, currency=schemas.VALID_CURRENCY)
    con.execute(_sql("silver.sql", "accepted"), {"tz": BUSINESS_TZ})
    con.execute(
        "CREATE OR REPLACE TABLE dq_warnings AS "
        "SELECT batch_id, 'bookings' AS source_table, extract_seq, booking_id, "
        "'R08' AS rule_code, 'warning' AS severity, reason, expected_amount, actual_amount, "
        f"deviation FROM ({gate.warning_sql()})",
        gate.r08_params(cfg.r08_max_discount, cfg.r08_max_markup, cfg.r08_tolerance),
    )
    bind_table(
        con,
        "dq_rule_catalog",
        pa.table(
            {
                "rule_code": [r.code for r in pc.DQ_RULES],
                "rule_name": [r.name for r in pc.DQ_RULES],
                "severity": [r.severity for r in pc.DQ_RULES],
            }
        ),
    )
    previous = paths.silver / "quarantine_records.parquet"
    if not previous.is_file():  # a crash between the two renames of _export_silver
        previous = paths.silver.with_name(paths.silver.name + ".old") / previous.name
    if mode == "incremental" and previous.is_file():
        con.read_parquet(previous.as_posix()).create_view("dq_previous_view", replace=True)
        con.execute(
            "CREATE OR REPLACE TEMP TABLE dq_previous AS "
            "SELECT extract_seq, rule_code, detected_batch_id, detected_at FROM dq_previous_view"
        )
        con.execute("DROP VIEW dq_previous_view")
    else:
        con.execute(
            "CREATE OR REPLACE TEMP TABLE dq_previous (extract_seq BIGINT, rule_code VARCHAR, "
            "detected_batch_id VARCHAR, detected_at TIMESTAMPTZ)"
        )
    con.execute(
        f"""
        CREATE OR REPLACE TABLE quarantine_records AS
        SELECT b._batch_id AS batch_id,
               coalesce(p.detected_batch_id, $batch) AS detected_batch_id,
               'bookings' AS source_table,
               h.extract_seq, b.booking_id, h.rule_code, r.rule_name, r.severity, h.reason,
               {_raw_payload_expr()} AS raw_payload,
               coalesce(p.detected_at, CAST($now AS TIMESTAMPTZ)) AS detected_at
        FROM dq_hits h
        JOIN bronze_bookings b USING (extract_seq)
        JOIN dq_rule_catalog r USING (rule_code)
        LEFT JOIN dq_previous p ON p.extract_seq = h.extract_seq AND p.rule_code = h.rule_code
        """,
        {"batch": current_batch, "now": now},
    )
    bind_table(con, "dq_ledger", pa.table({"batch_id": [e["batch_id"] for e in ledger]}))
    con.execute(
        """
        CREATE OR REPLACE TABLE dq_batch_summary AS
        WITH per AS (
          SELECT l.batch_id,
                 count(b.extract_seq) AS rows_in,
                 count(q.extract_seq) AS rows_quarantined,
                 count(w.extract_seq) AS rows_warned
          FROM dq_ledger l
          LEFT JOIN bronze_bookings b ON b._batch_id = l.batch_id
          LEFT JOIN quarantine_records q ON q.extract_seq = b.extract_seq
          LEFT JOIN dq_warnings w ON w.extract_seq = b.extract_seq
          GROUP BY l.batch_id
        )
        SELECT batch_id,
               CAST(rows_in AS BIGINT) AS rows_in,
               CAST(rows_in - rows_quarantined AS BIGINT) AS rows_ok,
               CAST(rows_warned AS BIGINT) AS rows_warned,
               CAST(rows_quarantined AS BIGINT) AS rows_quarantined,
               CASE WHEN rows_in = 0 THEN NULL
                    ELSE 1 - rows_quarantined / rows_in END AS health_score
        FROM per
        """
    )
    for name in ("dq_rule_catalog", "dq_ledger"):
        con.unregister(name)
    return result


def _build_silver(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(_sql("silver.sql", "silver_bookings"))
    con.execute(_sql("silver.sql", "fact_bookings"))
    for name in ("dq_accepted", "dq_candidates"):  # bronze-sized and not read again
        con.execute(f"DROP TABLE {ident(name)}")
    con.execute(_sql("silver.sql", "silver_maintenance"))
    con.execute(_sql("silver.sql", "gold_dims"))
    _fail_on(con, _sql("silver.sql", "dims_conflicts"), "dimension keys")


def _append(con: duckdb.DuckDBPyConnection, table: str, sql: str, *, create: bool) -> None:
    head = (
        f"CREATE OR REPLACE TEMP TABLE {ident(table)} AS"
        if create
        else f"INSERT INTO {ident(table)}"
    )
    con.execute(f"{head} {sql}")


def _build_gold(
    con: duckdb.DuckDBPyConnection, *, materialize: bool, batch_rows: int, first: date, as_of: date
) -> int:
    """Build ``dim_date``, the gold tables and ``dq_alerts``; returns the number of batches.

    Vehicle-days are computed for one range of ``vehicle_id`` at a time and kept only as sums per
    cell (ADR-0023), so the memory needed does not grow with the size of the fleet. With
    ``materialize`` the rows also go to ``vehicle_days`` for the silver export.
    """
    last = _scalar(
        con,
        "SELECT CAST(timezone($tz, max(end_ts) - INTERVAL 1 MICROSECOND) AS DATE) "
        "FROM silver_bookings WHERE status = 'completed'",
        {"tz": BUSINESS_TZ},
    )
    last = max(as_of, last) if last is not None else as_of
    con.execute(_sql("gold.sql", "dim_date"), {"first": first, "last": last, "tz": BUSINESS_TZ})
    con.execute(_sql("gold.sql", "completed_rentals"))
    ranges = con.execute(_sql("gold.sql", "vehicle_batches"), {"target": batch_rows}).fetchall()
    for i, (lo, hi) in enumerate(ranges):
        for name, body in BATCH_CHAIN.items():
            sql = _sql("gold.sql", body)
            bounds = {"lo": lo, "hi": hi} if "$lo" in sql else None
            con.execute(f"CREATE OR REPLACE TEMP TABLE {ident(name)} AS {sql}", bounds)
        _append(con, "gold_batch_checks", _sql("gold.sql", "batch_checks_body"), create=i == 0)
        if materialize:
            _append(con, "vehicle_days", "SELECT * FROM vehicle_days_batch", create=i == 0)
        source = _sql("gold.sql", "merge_day_sums_body") if i else "SELECT * FROM batch_day_sums"
        con.execute(f"CREATE OR REPLACE TEMP TABLE vehicle_day_sums AS {source}")
    for name in (*BATCH_CHAIN, "completed_rentals"):
        con.execute(f"DROP TABLE {ident(name)}")
    params = {"first": first, "as_of": as_of}
    con.execute(_sql("gold.sql", "gold_kpi_daily"), params)
    con.execute(_sql("gold.sql", "gold_kpi_agg"), params)
    con.execute(_sql("gold.sql", "dq_alerts"))
    _fail_on(con, _sql("gold.sql", "integrity"), "gold integrity", **params)
    return len(ranges)


def _as_of(con: duckdb.DuckDBPyConnection) -> date:
    """Last local day for which every source is complete.

    Snapshots are complete through their last ``snapshot_date``. Bookings of pickup day ``d``
    are extracted in the nightly batch after ``d`` (assumption A-005), so the extract is
    complete only through the day before its last ``extract_ts`` date: with a cutoff, the
    pickups of the cutoff's eve are not in bronze yet (A-013).
    """
    as_of = _scalar(
        con,
        "SELECT least((SELECT max(snapshot_date) FROM bronze_tariff_snapshots),"
        " (SELECT max(snapshot_date) FROM bronze_cost_rule_snapshots),"
        " (SELECT CAST(timezone($tz, max(extract_ts)) AS DATE) - 1 FROM bronze_bookings))",
        {"tz": BUSINESS_TZ},
    )
    if as_of is None:
        raise KpiTreeError("cannot determine the as-of date: a source is empty")
    return as_of  # type: ignore[no-any-return]


def _validate_silver_bookings(con: duckdb.DuckDBPyConnection, cfg: EtlConfig) -> None:
    sql = select_ordered(pc.SILVER_BOOKINGS, "silver_bookings")
    for batch in reader(con, sql, batch_rows=cfg.batch_rows):
        validate_batch(pc.SILVER_BOOKINGS, batch, table="silver_bookings")


def _export_silver(
    con: duckdb.DuckDBPyConnection, paths: RunPaths, cfg: EtlConfig, *, materialize: bool
) -> None:
    tmp = paths.silver.with_name(paths.silver.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    specs = (*SILVER_EXPORT, pc.VEHICLE_DAYS) if materialize else SILVER_EXPORT
    for spec in specs:
        write_stream(
            tmp / f"{spec.name}.parquet",
            spec,
            reader(con, select_ordered(spec, spec.name), batch_rows=cfg.batch_rows),
            row_group_size=cfg.row_group_size,
        )
    # Swap so that a crash at any point leaves a complete silver directory (current or .old),
    # which the next run reads detection history from.
    old = paths.silver.with_name(paths.silver.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if paths.silver.exists():
        paths.silver.rename(old)
    tmp.rename(paths.silver)
    if old.exists():
        shutil.rmtree(old)


def _hash_tables(
    con: duckdb.DuckDBPyConnection, *, materialize: bool, cfg: EtlConfig
) -> dict[str, dict[str, Any]]:
    specs: list[TableSpec] = list(pc.BRONZE_TABLES)
    specs += [pc.SILVER_BOOKINGS, pc.SILVER_MAINTENANCE]
    if materialize:
        specs.append(pc.VEHICLE_DAYS)
    specs += list(SERVED)
    out: dict[str, dict[str, Any]] = {}
    for spec in specs:
        digest, rows = hash_query(con, spec, select_ordered(spec, spec.name), cfg.batch_rows)
        out[f"{spec.layer}.{spec.name}"] = {"rows": rows, "content_hash": digest}
    return out


def _overall_hash(tables: dict[str, dict[str, Any]]) -> str:
    import hashlib

    payload = json.dumps({k: v["content_hash"] for k, v in sorted(tables.items())})
    return hashlib.sha256(payload.encode()).hexdigest()


def _drop_transients(con: duckdb.DuckDBPyConnection) -> None:
    for (name,) in con.execute(
        "SELECT view_name FROM duckdb_views() WHERE NOT internal AND NOT temporary"
    ).fetchall():
        con.execute(f"DROP VIEW {ident(name)}")


def run_etl(
    paths: RunPaths,
    cfg: EtlConfig,
    *,
    mode: str = "incremental",
    cutoff: date | None = None,
    settings: Settings | None = None,
) -> EtlResult:
    """Run the pipeline once and publish ``analytic.duckdb``.

    Args:
        paths: Run layout.
        cfg: ETL configuration.
        mode: ``incremental`` appends rows past the watermarks; ``full`` drops bronze and silver
            of the run and rebuilds from the raw extracts.
        cutoff: Take only rows before local midnight of this date (simulated arrival).
        settings: DuckDB limits and the app-state path.

    Raises:
        ContractError: a source violates its contract (nothing is committed).
        DataQualityError: an integrity check failed (nothing is published).
        PublishError: the live database could not be replaced.
    """
    if mode not in ("incremental", "full"):
        raise KpiTreeError("mode must be incremental or full", mode=mode)
    settings = settings or Settings()
    app_state = settings.app_state_db
    row_id = batches.start(
        app_state,
        run_id=paths.run_id,
        mode=mode,
        cutoff=cutoff.isoformat() if cutoff else None,
        source_file=f"raw/{paths.run_id}",
    )
    try:
        result = _run(paths, cfg, mode=mode, cutoff=cutoff, settings=settings)
    except Exception as exc:
        batches.fail(app_state, row_id, f"{type(exc).__name__}: {exc}")
        raise
    summary = _batch_numbers(paths, result)
    batches.finish(app_state, row_id, summary)
    return result


def _batch_numbers(paths: RunPaths, result: EtlResult) -> batches.BatchOutcome:
    rows_in = rows_ok = warned = quarantined = 0
    health: float | None = None
    if result.batch_id is not None:
        path = paths.silver / "dq_batch_summary.parquet"
        con = connect()
        try:
            con.read_parquet(path.as_posix()).create_view("s")
            row = fetch_one(
                con,
                "SELECT rows_in, rows_ok, rows_warned, rows_quarantined, health_score "
                "FROM s WHERE batch_id = $b",
                {"b": result.batch_id},
            )
        finally:
            con.close()
        if row is not None:
            rows_in, rows_ok, warned, quarantined, health = row
    return batches.BatchOutcome(
        result.batch_id, rows_in, rows_ok, warned, quarantined, health, result.content_hash
    )


def _run(
    paths: RunPaths,
    cfg: EtlConfig,
    *,
    mode: str,
    cutoff: date | None,
    settings: Settings,
) -> EtlResult:
    seconds: dict[str, float] = {}
    tick = time.perf_counter()

    def step(name: str) -> None:
        nonlocal tick
        now_t = time.perf_counter()
        seconds[name] = round(now_t - tick, 3)
        tick = now_t

    if mode == "full":
        for d in (paths.bronze, paths.silver, paths.silver.with_name(paths.silver.name + ".old")):
            if d.exists():
                shutil.rmtree(d)
    next_db = paths.next_db
    for stale in (next_db, next_db.with_name(next_db.name + ".wal")):
        stale.unlink(missing_ok=True)
    next_db.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    materialize = cfg.vehicle_days_for(paths.tier)

    con = connect(next_db, settings=settings)
    try:
        appended = bronze.append_batch(con, paths, cfg, cutoff=cutoff, ingested_at=now)
        ledger = bronze.bronze_views(con, paths, appended.entry)
        if not ledger:
            raise KpiTreeError("bronze is empty: nothing before the cutoff", run=paths.run_id)
        step("bronze")
        _build_scd2(con)
        step("scd2")
        current = appended.batch_id or ledger[-1]["batch_id"]
        result = _build_dq(
            con, paths, cfg, current_batch=current, mode=mode, now=now, ledger=ledger
        )
        _build_silver(con)
        _validate_silver_bookings(con, cfg)
        step("dq_silver")
        as_of = _as_of(con)
        first = _scalar(
            con,
            "SELECT CAST(timezone($tz, min(valid_from)) AS DATE) FROM dim_fleet",
            {"tz": BUSINESS_TZ},
        )
        gold_batches = _build_gold(
            con, materialize=materialize, batch_rows=cfg.gold_batch_rows, first=first, as_of=as_of
        )
        step("gold")
        _export_silver(con, paths, cfg, materialize=materialize)
        step("silver_export")
        tables = _hash_tables(con, materialize=materialize, cfg=cfg)
        content_hash = _overall_hash(tables)
        meta = {
            "run_id": paths.run_id,
            "tier": paths.tier,
            "as_of": as_of.isoformat(),
            "first_date": first.isoformat(),
            "etl_version": ETL_VERSION,
            "pipeline_schema_version": pc.PIPELINE_SCHEMA_VERSION,
            "pipeline_schema_hash": pc.pipeline_schema_hash(),
            "content_hash": content_hash,
            "batches": json.dumps([e["batch_id"] for e in ledger]),
            "vehicle_days_materialized": json.dumps(materialize),
        }
        bind_table(
            con,
            "etl_meta_src",
            pa.table({"key": list(meta), "value": [str(v) for v in meta.values()]}),
        )
        con.execute("CREATE OR REPLACE TABLE etl_meta AS SELECT key, value FROM etl_meta_src")
        con.unregister("etl_meta_src")
        step("hash")
        expected = {t.name: tables[f"{t.layer}.{t.name}"]["rows"] for t in SERVED}
        expected["etl_meta"] = len(meta)
        _drop_transients(con)
        con.execute("CHECKPOINT")
    finally:
        con.close()
    validate(next_db, expected)
    archive_outgoing(
        settings.analytic_db,
        content_hash,
        monthly_table=pc.GOLD_KPI_AGG.name,
        settings=settings,
    )
    retries = publish(
        next_db,
        settings.analytic_db,
        retries=cfg.publish_retries,
        pause_seconds=cfg.publish_retry_seconds,
    )
    if appended.entry is not None:
        bronze.commit_batch(paths, appended.entry)
    prune_releases(settings.analytic_db)
    step("publish")
    out = EtlResult(
        run_id=paths.run_id,
        batch_id=appended.batch_id,
        status="succeeded" if appended.batch_id else "noop",
        new_rows=appended.rows,
        gate=result.rejected,
        tables=tables,
        content_hash=content_hash,
        as_of=as_of.isoformat(),
        seconds=seconds,
        publish_retries=retries,
        gold_batches=gold_batches,
    )
    _write_manifest(paths, out, ledger)
    return out


def _write_manifest(paths: RunPaths, result: EtlResult, ledger: list[dict[str, Any]]) -> None:
    raw_manifest = paths.raw / "manifest.json"
    write_json(
        paths.silver / "manifest.json",
        {
            "run_id": result.run_id,
            "etl_version": ETL_VERSION,
            "pipeline_schema_hash": pc.pipeline_schema_hash(),
            "raw_manifest_sha256": file_sha256(raw_manifest),
            "as_of": result.as_of,
            "batches": [{k: v for k, v in e.items() if k != "ingested_at"} for e in ledger],
            "gate": result.gate,
            "tables": result.tables,
            "content_hash": result.content_hash,
        },
    )


def default_paths_settings(settings: Settings) -> tuple[Path, Path]:
    """Data dir and live analytic DB from settings."""
    return settings.data_dir, settings.analytic_db
