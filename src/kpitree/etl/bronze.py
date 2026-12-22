"""Bronze: append-only copies of the raw extracts, one directory per batch (KB §2, §3.10).

Each source table has a watermark that makes appends idempotent:

* ``bookings``: ``extract_seq`` (monotone); ``fleet_events``: ``event_id``;
* ``tariff_snapshots``, ``cost_rule_snapshots``: ``snapshot_date``;
* ``maintenance``, ``dim_class``, ``dim_branch``: no ordered key, so rows whose ``_row_hash``
  is already in bronze are skipped.

``cutoff`` (a local date, exclusive) simulates data arriving over time: only rows extracted,
snapshotted or started before local midnight of that date are taken.

A batch is committed by rewriting ``batches.jsonl`` (temp file + replace) after the run that
appended it has published successfully. Directories of a batch that never reached the ledger
(a crash, a failed check, a failed publish) are removed before the next batch starts, and the
same rows are appended again.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from kpitree.common.db import BUSINESS_TZ, scalar
from kpitree.common.errors import ContractError
from kpitree.common.sql import ident
from kpitree.contracts import schemas
from kpitree.contracts.pipeline import BRONZE_BY_SOURCE
from kpitree.contracts.schemas import TableSpec
from kpitree.etl.config import EtlConfig
from kpitree.etl.io import reader, view_over, write_stream
from kpitree.etl.paths import RunPaths
from kpitree.quality.contracts import validate_batch

LEDGER = "batches.jsonl"
NULL_MARK = "\\N"


@dataclass(frozen=True)
class Source:
    """How one raw table is appended.

    Attributes:
        spec: Raw contract.
        watermark: Column compared with ``>`` against the bronze maximum, or ``None``.
        cutoff: Column compared with ``<`` against the cutoff, or ``None``.
        cutoff_is_date: The cutoff column is a date (else a UTC timestamp).
    """

    spec: TableSpec
    watermark: str | None
    cutoff: str | None
    cutoff_is_date: bool = False


SOURCES: tuple[Source, ...] = (
    Source(schemas.BOOKINGS, "extract_seq", "extract_ts"),
    Source(schemas.TARIFF_SNAPSHOTS, "snapshot_date", "snapshot_date", cutoff_is_date=True),
    Source(schemas.COST_RULE_SNAPSHOTS, "snapshot_date", "snapshot_date", cutoff_is_date=True),
    Source(schemas.FLEET_EVENTS, "event_id", "event_ts"),
    Source(schemas.MAINTENANCE, None, "start_ts"),
    Source(schemas.DIM_CLASS, None, None),
    Source(schemas.DIM_BRANCH, None, None),
)


@dataclass(frozen=True)
class BatchResult:
    """Outcome of one bronze append.

    Attributes:
        batch_id: New batch id, or ``None`` when no source had new rows.
        rows: New rows per source table.
    """

    batch_id: str | None
    rows: dict[str, int]
    entry: dict[str, Any] | None = None


def read_ledger(paths: RunPaths) -> list[dict[str, Any]]:
    """Committed batches in order."""
    ledger = paths.bronze / LEDGER
    if not ledger.is_file():
        return []
    return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]


def batch_files(paths: RunPaths, table: str, ledger: list[dict[str, Any]]) -> list[Path]:
    """Bronze files of ``table`` in batch order (only committed batches)."""
    out = []
    for entry in ledger:
        path = paths.bronze / table / f"batch={entry['batch_id']}" / "part-0000.parquet"
        if path.is_file():
            out.append(path)
    return out


def _remove_orphans(paths: RunPaths, committed: set[str]) -> None:
    for source in SOURCES:
        root = paths.bronze / source.spec.name
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if child.name.removeprefix("batch=") not in committed:
                shutil.rmtree(child)


def raw_files(paths: RunPaths, table: str) -> list[Path]:
    """Raw files of ``table`` as listed in the generator's manifest (sorted)."""
    manifest = json.loads((paths.raw / "manifest.json").read_text(encoding="utf-8"))
    files = sorted(paths.raw / f["path"] for f in manifest["files"] if f["table"] == table)
    if not files:
        raise ContractError("raw manifest lists no files", table=table, run=paths.run_id)
    return files


def _row_hash_expr(spec: TableSpec) -> str:
    parts = ", ".join(
        f"coalesce(CAST({ident(n)} AS VARCHAR), '{NULL_MARK}')" for n in spec.schema.names
    )
    return f"sha256(concat_ws(chr(31), {parts}))"


def _ingest_sql(source: Source, has_existing: bool) -> str:
    spec = source.spec
    cols = ", ".join(ident(n) for n in spec.schema.names)
    where = ["TRUE"]
    if source.watermark is not None:
        where.append(f"($watermark IS NULL OR {ident(source.watermark)} > $watermark)")
    if source.cutoff is not None:
        bound = "$cutoff_date" if source.cutoff_is_date else "$cutoff_ts"
        where.append(f"({bound} IS NULL OR {ident(source.cutoff)} < {bound})")
    dedupe = ""
    if source.watermark is None and has_existing:
        dedupe = "AND _row_hash NOT IN (SELECT _row_hash FROM existing)"
    keys = ", ".join(ident(k) for k in spec.key)
    return f"""
        SELECT * FROM (
          SELECT {cols},
                 $batch_id AS _batch_id,
                 CAST($ingested_at AS TIMESTAMPTZ) AS _ingested_at,
                 replace(filename, $prefix, '') AS _source_file,
                 {_row_hash_expr(spec)} AS _row_hash
          FROM src
          WHERE {" AND ".join(where)}
        ) WHERE TRUE {dedupe}
        ORDER BY {keys}
    """


def _watermark(con: duckdb.DuckDBPyConnection, column: str | None) -> object:
    if column is None:
        return None
    return scalar(con, f"SELECT max({ident(column)}) FROM existing")


def append_batch(
    con: duckdb.DuckDBPyConnection,
    paths: RunPaths,
    cfg: EtlConfig,
    *,
    cutoff: date | None,
    ingested_at: datetime | None = None,
) -> BatchResult:
    """Append every raw row past its watermark (and before ``cutoff``) as one new batch.

    Each streamed Arrow batch is validated with the Pandera schema of its raw contract before
    it is written, so a malformed source fails the batch and nothing is committed.

    Returns:
        The batch id (``None`` if there was nothing new), new rows per table and the ledger
        entry, which the caller commits with :func:`commit_batch` once the run has published.

    Raises:
        ContractError: if a source violates its contract.
    """
    ledger = read_ledger(paths)
    _remove_orphans(paths, {e["batch_id"] for e in ledger})
    batch_id = f"B{len(ledger) + 1:04d}"
    now = ingested_at or datetime.now(UTC)
    cutoff_ts = None
    if cutoff is not None:
        cutoff_ts = scalar(
            con, "SELECT timezone($tz, CAST($d AS TIMESTAMP))", {"tz": BUSINESS_TZ, "d": cutoff}
        )
    rows: dict[str, int] = {}
    prefix = paths.data_dir.as_posix().rstrip("/") + "/"
    for source in SOURCES:
        spec = source.spec
        bronze_spec = BRONZE_BY_SOURCE[spec.name]
        existing = batch_files(paths, spec.name, ledger)
        view_over(con, "existing", existing, bronze_spec)
        files = raw_files(paths, spec.name)
        con.read_parquet(
            [f.as_posix() for f in files], hive_partitioning=False, filename=True
        ).create_view("src", replace=True)
        params: dict[str, object] = {
            "batch_id": batch_id,
            "ingested_at": now,
            "prefix": prefix,
        }
        if source.watermark is not None:
            params["watermark"] = _watermark(con, source.watermark)
        if source.cutoff is not None:
            if source.cutoff_is_date:
                params["cutoff_date"] = cutoff
            else:
                params["cutoff_ts"] = cutoff_ts
        out = paths.bronze / spec.name / f"batch={batch_id}" / "part-0000.parquet"

        def check(batch: pa.RecordBatch, spec: TableSpec = spec) -> None:
            validate_batch(spec, batch.select(spec.schema.names), batch_id=batch_id)

        n = write_stream(
            out,
            bronze_spec,
            reader(con, _ingest_sql(source, bool(existing)), params, cfg.batch_rows),
            row_group_size=cfg.row_group_size,
            on_batch=check,
        )
        if n == 0:
            shutil.rmtree(out.parent)
        rows[spec.name] = n
    for name in ("existing", "src"):
        con.execute(f"DROP VIEW IF EXISTS {ident(name)}")
        con.unregister(name)
    if not any(rows.values()):
        return BatchResult(None, rows)
    entry = {
        "batch_id": batch_id,
        "cutoff": cutoff.isoformat() if cutoff else None,
        "rows": rows,
        "ingested_at": now.isoformat(timespec="seconds"),
    }
    return BatchResult(batch_id, rows, entry)


def commit_batch(paths: RunPaths, entry: dict[str, Any]) -> None:
    """Add ``entry`` to the ledger atomically (the whole file is rewritten and replaced)."""
    ledger = [*read_ledger(paths), entry]
    paths.bronze.mkdir(parents=True, exist_ok=True)
    tmp = paths.bronze / (LEDGER + ".tmp")
    tmp.write_text(
        "".join(json.dumps(e, sort_keys=True) + "\n" for e in ledger),
        encoding="utf-8",
        newline="\n",
    )
    os.replace(tmp, paths.bronze / LEDGER)


def bronze_views(
    con: duckdb.DuckDBPyConnection, paths: RunPaths, pending: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Create one view per bronze table (``bronze_<raw name>``) over all committed batches and
    the ``pending`` batch of this run.

    Returns:
        The ledger including the pending entry.
    """
    ledger = read_ledger(paths) + ([pending] if pending else [])
    for source in SOURCES:
        spec = BRONZE_BY_SOURCE[source.spec.name]
        view_over(con, spec.name, batch_files(paths, source.spec.name, ledger), spec)
    return ledger
