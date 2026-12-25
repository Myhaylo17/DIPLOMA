"""Tier-T pipeline: ground-truth checks, idempotency, incremental replay, both gold paths,
atomic publish, contract failures (Phase 2 gate)."""

from __future__ import annotations

import os
import shutil
import threading
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from kpitree.common.errors import ContractError, DataQualityError
from kpitree.common.settings import Settings
from kpitree.contracts import pipeline as pc
from kpitree.contracts.schemas import TableSpec, fields_of, make_spec
from kpitree.etl import batches, bronze, pipeline
from kpitree.etl import publish as publish_module
from kpitree.etl.config import EtlConfig
from kpitree.etl.io import hash_query, select_ordered
from kpitree.etl.paths import RunPaths, resolve_run
from kpitree.etl.pipeline import EtlResult, run_etl
from kpitree.etl.publish import PublishError, publish
from kpitree.etl.verify import verify_etl

CFG = EtlConfig()
BATCH_COLUMNS = {"_batch_id", "batch_id", "detected_batch_id"}
Run = tuple[RunPaths, Settings]


def _copy_run(src: Run, dest: Path) -> Run:
    paths, settings = src
    for part in ("raw", "ground_truth"):
        shutil.copytree(paths.data_dir / part / paths.run_id, dest / part / paths.run_id)
    clone = settings.model_copy(
        update={
            "data_dir": dest,
            "analytic_db": dest / "gold" / "analytic.duckdb",
            "app_state_db": dest / "app_state" / "app_state.sqlite",
            "duckdb_temp_dir": dest / "tmp",
        }
    )
    return resolve_run(dest, clone.analytic_db, run_id=paths.run_id), clone


def _run(run: Run, **kw: object) -> EtlResult:
    paths, settings = run
    cfg = kw.pop("cfg", CFG)
    assert isinstance(cfg, EtlConfig)
    return run_etl(paths, cfg, settings=settings, **kw)  # type: ignore[arg-type]


def test_full_run_matches_the_ground_truth(fresh: Run) -> None:
    paths, settings = fresh
    result = _run(fresh, mode="full")
    report = verify_etl(paths)
    assert report.ok, report.render()
    assert result.status == "succeeded" and result.batch_id == "B0001"
    planted = {r: v["tp"] for r, v in report.checks[0].numbers["per_rule"].items()}
    assert result.gate == {**planted, "R10": 0}  # the generator plants no negative price
    history = batches.history(settings.app_state_db, paths.run_id)
    assert [h["status"] for h in history] == ["succeeded"]
    assert history[0]["rows_quarantined"] == sum(result.gate.values())
    assert history[0]["health_score"] == pytest.approx(
        1 - sum(result.gate.values()) / result.new_rows["bookings"]
    )
    con = duckdb.connect(str(settings.analytic_db), read_only=True)
    try:
        meta = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())
        tables = {r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        views = con.execute("SELECT count(*) FROM duckdb_views() WHERE NOT internal").fetchall()
    finally:
        con.close()
    assert meta["run_id"] == paths.run_id and meta["content_hash"] == result.content_hash
    assert {t.name for t in (*pc.GOLD_TABLES, *pc.DQ_TABLES)} <= tables
    assert "silver_bookings" not in tables and "vehicle_days" not in tables
    assert views == [(0,)]
    assert not paths.next_db.exists()


def test_rebuild_is_identical_and_rerun_without_new_rows_is_a_noop(fresh: Run) -> None:
    paths, settings = fresh
    first = _run(fresh, mode="full")
    second = _run(fresh, mode="full")
    assert second.tables == first.tables
    assert second.content_hash == first.content_hash
    third = _run(fresh, mode="incremental")
    assert third.status == "noop" and third.batch_id is None
    assert set(third.new_rows.values()) == {0}
    assert third.tables == first.tables
    assert [e["batch_id"] for e in bronze.read_ledger(paths)] == ["B0001"]
    statuses = [h["status"] for h in batches.history(settings.app_state_db, paths.run_id)]
    assert statuses == ["superseded", "succeeded", "noop"]


def _spec_without(spec: TableSpec, drop: set[str]) -> TableSpec:
    drop = drop | set(spec.volatile)
    fields = [f for f in fields_of(spec) if f[0] not in drop]
    return make_spec(spec.name, spec.layer, spec.grain, fields, spec.key)


def _hashes_without_batches(paths: RunPaths) -> dict[str, tuple[str, int]]:
    """Hash every silver/DQ table and the gold database with batch-id columns removed."""
    out: dict[str, tuple[str, int]] = {}
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    try:
        for spec in (*pc.SILVER_TABLES, *pc.DQ_TABLES):
            if spec is pc.DQ_BATCH_SUMMARY:
                continue  # one row per batch by definition
            con.read_parquet((paths.silver / f"{spec.name}.parquet").as_posix()).create_view(
                spec.name, replace=True
            )
            trimmed = _spec_without(spec, BATCH_COLUMNS)
            out[spec.name] = hash_query(con, trimmed, select_ordered(trimmed, spec.name))
    finally:
        con.close()
    db = duckdb.connect(str(paths.analytic_db), read_only=True)
    db.execute("SET TimeZone = 'UTC'")  # the machine zone would leak into Arrow types
    try:
        for spec in pc.GOLD_TABLES:
            if spec is pc.ETL_META:
                continue
            trimmed = _spec_without(spec, BATCH_COLUMNS)
            out["gold." + spec.name] = hash_query(db, trimmed, select_ordered(trimmed, spec.name))
    finally:
        db.close()
    return out


def test_replay_in_batches_gives_the_same_silver_and_gold_as_one_batch(
    fresh: Run, tmp_path: Path
) -> None:
    single = _copy_run(fresh, tmp_path / "single")
    _run(single, mode="full")
    for cutoff in (date(2023, 3, 1), date(2023, 5, 1), None):
        result = _run(fresh, mode="incremental", cutoff=cutoff)
        assert result.status == "succeeded"
    paths, _ = fresh
    ledger = bronze.read_ledger(paths)
    assert [e["batch_id"] for e in ledger] == ["B0001", "B0002", "B0003"]
    total = sum(e["rows"]["bookings"] for e in ledger)
    raw_rows = sum(pq.ParquetFile(f).metadata.num_rows for f in bronze.raw_files(paths, "bookings"))
    assert total == raw_rows  # watermarks: nothing skipped, nothing twice
    assert _hashes_without_batches(paths) == _hashes_without_batches(single[0])
    assert verify_etl(paths).ok
    summary = pq.read_table(paths.silver / "dq_batch_summary.parquet").to_pylist()
    assert [s["batch_id"] for s in summary] == ["B0001", "B0002", "B0003"]
    assert sum(s["rows_in"] for s in summary) == raw_rows


def test_gold_is_the_same_with_and_without_materialized_vehicle_days(
    fresh: Run, tmp_path: Path
) -> None:
    """ADR-0009: gold does not depend on whether the rows of vehicle_days are kept (not at L)."""
    other = _copy_run(fresh, tmp_path / "views")
    a = _run(fresh, mode="full", cfg=EtlConfig(materialize_vehicle_days=True))
    b = _run(other, mode="full", cfg=EtlConfig(materialize_vehicle_days=False))
    served = {k for k in a.tables if k.startswith(("gold.", "dq."))}
    assert served and {k: a.tables[k] for k in served} == {k: b.tables[k] for k in served}
    assert "silver.vehicle_days" in a.tables and "silver.vehicle_days" not in b.tables
    assert not (other[0].silver / "vehicle_days.parquet").exists()


@pytest.mark.parametrize("materialize", [True, False])
def test_batches_of_vehicles_do_not_change_any_table(
    fresh: Run, tmp_path: Path, materialize: bool
) -> None:
    """ADR-0023: one batch, some batches and one batch per vehicle give the same content."""
    results = []
    for i, rows in enumerate((10**9, 2_000, 1)):
        run = _copy_run(fresh, tmp_path / str(i))
        cfg = EtlConfig(materialize_vehicle_days=materialize, gold_batch_rows=rows)
        results.append(_run(run, mode="full", cfg=cfg))
    one, some, each = results
    assert one.gold_batches == 1 < some.gold_batches < each.gold_batches
    assert one.tables == some.tables == each.tables
    assert one.content_hash == some.content_hash == each.content_hash


def test_an_integrity_error_in_any_batch_stops_the_publication(
    fresh: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checks are summed over the batches: a vehicle of a late batch counts as well."""
    build = pipeline._build_silver

    def drop_last_vehicle(con: duckdb.DuckDBPyConnection) -> None:
        build(con)
        con.execute(
            "DELETE FROM dim_fleet WHERE vehicle_id = "
            "(SELECT max(vehicle_id) FROM silver_bookings WHERE status = 'completed')"
        )

    monkeypatch.setattr(pipeline, "_build_silver", drop_last_vehicle)
    with pytest.raises(DataQualityError) as error:
        _run(fresh, mode="full", cfg=EtlConfig(gold_batch_rows=2_000))
    assert "pieces_outside_fleet" in str(error.value.context)
    assert not fresh[0].analytic_db.exists()


def test_publish_waits_for_a_reader_to_let_go(tmp_path: Path) -> None:
    live, nxt = tmp_path / "live.duckdb", tmp_path / "next.duckdb"
    duckdb.connect(str(live)).execute("CREATE TABLE v AS SELECT 1 AS x").close()
    duckdb.connect(str(nxt)).execute("CREATE TABLE v AS SELECT 2 AS x").close()
    reader = duckdb.connect(str(live), read_only=True)
    timer = threading.Timer(0.3, reader.close)
    timer.start()
    try:
        failed = publish(nxt, live, retries=50, pause_seconds=0.05)
    finally:
        timer.join()
    con = duckdb.connect(str(live), read_only=True)
    assert con.execute("SELECT x FROM v").fetchall() == [(2,)]
    con.close()
    assert failed >= 0  # > 0 on Windows (file locked), 0 where replace ignores readers


def test_publish_gives_up_when_the_file_stays_locked(tmp_path: Path) -> None:
    live, nxt = tmp_path / "live.duckdb", tmp_path / "next.duckdb"
    duckdb.connect(str(live)).execute("CREATE TABLE v AS SELECT 1 AS x").close()
    duckdb.connect(str(nxt)).execute("CREATE TABLE v AS SELECT 2 AS x").close()
    reader = duckdb.connect(str(live), read_only=True)
    try:
        try:
            publish(nxt, live, retries=3, pause_seconds=0.01)
        except PublishError:
            assert nxt.exists()  # nothing lost: the next file is still there
        else:
            pytest.skip("this platform replaces open files")
    finally:
        reader.close()


def test_a_contract_violation_fails_the_batch_and_commits_nothing(fresh: Run) -> None:
    paths, settings = fresh
    target = bronze.raw_files(paths, "bookings")[0]
    table = pq.read_table(target)
    status = table.column("status").to_pylist()
    status[0] = "lost"  # not in the status vocabulary
    bad = table.set_column(
        table.schema.get_field_index("status"), "status", pa.array(status, pa.string())
    )
    pq.write_table(bad, target)
    with pytest.raises(ContractError, match="violates its contract"):
        _run(fresh, mode="full")
    assert bronze.read_ledger(paths) == []
    assert not settings.analytic_db.exists()
    history = batches.history(settings.app_state_db, paths.run_id)
    assert [h["status"] for h in history] == ["failed"]
    assert "ContractError" in str(history[0]["error"])


def test_cutoff_takes_only_rows_before_local_midnight_and_as_of_waits_for_the_extract(
    fresh: Run, tmp_path: Path
) -> None:
    paths, settings = fresh
    # Bookings of Jan 31 are extracted at local midnight of Feb 1: a cutoff of Feb 1 leaves
    # them out, so January is not complete yet and must not be published as a month.
    early = _run(fresh, mode="full", cutoff=date(2023, 2, 1))
    assert early.as_of == "2023-01-30"
    assert early.tables["gold.gold_kpi_agg"]["rows"] == 0
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    try:
        files = bronze.batch_files(paths, "bookings", bronze.read_ledger(paths))
        con.read_parquet([f.as_posix() for f in files]).create_view("b")
        late = con.execute(
            "SELECT count(*) FROM b WHERE timezone('Europe/Kyiv', extract_ts) >= '2023-02-01'"
        ).fetchall()
    finally:
        con.close()
    assert late == [(0,)]
    # One day later January is complete and equals January of a run over the whole extract.
    jan = _run(fresh, mode="full", cutoff=date(2023, 2, 2))
    assert jan.as_of == "2023-01-31"
    full = _copy_run(fresh, tmp_path / "full")
    _run(full, mode="full")

    def january(db: Path) -> list[tuple[object, ...]]:
        c = duckdb.connect(str(db), read_only=True)
        try:
            return c.execute(
                "SELECT class_id, branch_id, bookings_count, revenue, rented_days, profit "
                "FROM gold_kpi_agg WHERE period = DATE '2023-01-01' ORDER BY 1, 2"
            ).fetchall()
        finally:
            c.close()

    assert january(full[1].analytic_db) == january(settings.analytic_db)
    assert len(january(settings.analytic_db)) > 0


class _LockedLiveFile:
    """``os`` for the publish module whose ``replace`` onto ``live`` fails as on Windows while a
    reader holds the file (WinError 5). Linux and macOS replace open files, so a held reader
    cannot make the publish fail there; this makes the failure the same on every platform."""

    def __init__(self, live: Path) -> None:
        self.live = live

    def replace(self, src: object, dst: object) -> None:
        if Path(str(dst)) == self.live:
            raise PermissionError(13, "simulated lock by a reader", str(dst))
        os.replace(src, dst)  # type: ignore[arg-type]

    def __getattr__(self, name: str) -> object:
        return getattr(os, name)


def test_a_failed_publish_commits_no_batch_and_the_next_run_redoes_it(
    fresh: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths, settings = fresh
    _run(fresh, mode="full", cutoff=date(2023, 3, 1))
    with monkeypatch.context() as m:
        m.setattr(publish_module, "os", _LockedLiveFile(settings.analytic_db))
        with pytest.raises(PublishError):
            _run(fresh, cfg=EtlConfig(publish_retries=2, publish_retry_seconds=0.01))
    assert [e["batch_id"] for e in bronze.read_ledger(paths)] == ["B0001"]
    again = _run(fresh)
    assert again.batch_id == "B0002" and again.status == "succeeded"
    statuses = [h["status"] for h in batches.history(settings.app_state_db, paths.run_id)]
    assert statuses == ["succeeded", "failed", "succeeded"]
    assert verify_etl(paths).ok
