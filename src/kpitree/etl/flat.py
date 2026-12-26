"""ETL of one flat booking file: CSV → bronze → DQ gate → silver → gold → atomic publish.

A profile with an ``ingest`` section (:mod:`kpitree.contracts.ingest`) is loaded here. There is
no history of rates, no fleet and no costs, so there is nothing to version or prorate by time:
a kept booking earns ``units x unit price``, one unit per day from its start date. Every run
rebuilds everything from the one file, which keeps a re-run on the same file byte-identical in
content.

Days after the last start date hold only the tail of earlier bookings, so gold stops there and
months are complete only up to it, and only from the month after the first arrival: the file
does not hold the stays that began before it (assumption A-043).

SQL is assembled from identifiers of the validated profile (quoted by :func:`ident`); every
value, including thresholds and texts, is a bound parameter. The headers of the file are turned
into such names first (:mod:`kpitree.etl.headers`).
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import yaml

from kpitree.common.db import connect, fetch_one, scalar
from kpitree.common.errors import ConfigError, ContractError, DataQualityError
from kpitree.common.hashing import file_sha256
from kpitree.common.settings import Settings
from kpitree.common.sql import ident, statement
from kpitree.contracts import pipeline as pc
from kpitree.contracts.ingest import (
    DERIVED_FIELDS,
    SYMBOLS,
    FlatIngest,
    FlatRule,
    FlatTables,
    flat_tables,
    source_name,
)
from kpitree.contracts.schemas import TableSpec
from kpitree.etl import batches
from kpitree.etl.config import EtlConfig
from kpitree.etl.headers import column_names, count_rows, read_headers
from kpitree.etl.io import bind_table, hash_query, reader, select_ordered, write_stream
from kpitree.etl.publish import archive_outgoing, prune_releases, publish, validate
from kpitree.quality.contracts import validate_batch

ETL_VERSION = "1.0.0"
PKG = "kpitree.etl"
# Texts read as "no value" in the source file.
NULL_TEXTS = ["", "NULL", "NA"]
_PROFILE_ID = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class FlatResult:
    """Outcome of one run.

    Attributes:
        run_id: ``<profile>-<first 8 hex of the file's SHA-256>``.
        rows_in: Data rows of the file.
        rows_quarantined: Rows rejected by an error rule.
        rows_warned: Accepted rows with at least one warning.
        by_rule: Rows per rule code (quarantined for errors, flagged for warnings).
        first_date: Earliest start date.
        as_of: Latest start date; gold ends here.
        content_hash: Hash over all served tables.
        source_sha256: Checksum of the input file.
        database: Published file.
    """

    run_id: str
    rows_in: int
    rows_quarantined: int
    rows_warned: int
    by_rule: dict[str, int]
    first_date: date
    as_of: date
    content_hash: str
    source_sha256: str
    database: Path


def load_ingest(settings: Settings, profile: str) -> FlatIngest:
    """The ``ingest`` section of ``<profiles_dir>/<profile>.yaml``.

    Raises:
        ConfigError: for an unknown profile or one that does not read a flat file.
    """
    if not _PROFILE_ID.fullmatch(profile):
        raise ConfigError("not a profile id", profile=profile)
    path = settings.profiles_dir / f"{profile}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        section = data["ingest"]
        return FlatIngest.model_validate(section)
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        raise ConfigError(
            "profile has no readable ingest section", profile=profile, error=str(exc)
        ) from exc


def _sql(name: str, **parts: str) -> str:
    return statement(PKG, "flat.sql", name).format(**parts)


def _load_source(con: duckdb.DuckDBPyConnection, ingest: FlatIngest, source: Path) -> None:
    """``src_rows``: the file as text, numbered in file order, with a hash of the whole row.

    Raises:
        ContractError: if the headers do not fit the profile or DuckDB did not read every row.
    """
    names = column_names(read_headers(source, ingest.delimiter), ingest)
    _warn_shadowed(names, ingest)
    expected = count_rows(source, ingest.delimiter)
    # The dialect is stated (RFC 4180), never guessed: a guess comes from the start of the file, so
    # a value quoted later would keep its quotes and become a segment of its own. Detection also
    # fails on a BOM before a quoted header, and takes `#` for a comment (DuckDB 2.0).
    # Not parallel: the row number must be the position in the file.
    relation = con.read_csv(
        source.as_posix(),
        header=True,
        auto_detect=False,
        columns=dict.fromkeys(names, "VARCHAR"),
        na_values=NULL_TEXTS,
        parallel=False,
        delimiter=ingest.delimiter,
        quotechar='"',
        escapechar='"',
        skiprows=0,
    )
    relation.create_view("src", replace=True)
    con.execute(_sql("src_rows"))
    loaded = int(scalar(con, "SELECT count(*) FROM src_rows"))
    if loaded != expected:
        raise ContractError(
            "not all rows of the source file could be read",
            file=source.name,
            rows=expected,
            loaded=loaded,
            hint="look for a quote that is not closed",
        )


def _warn_shadowed(names: list[str], ingest: FlatIngest) -> None:
    """Say so when a rule tests a derived field and the file has an unread column of that name."""
    tested = {f for r in ingest.rules if r.when is not None for f in r.when.fields}
    unread = set(names) - set(ingest.source_columns)
    for field in DERIVED_FIELDS:
        if field in tested and source_name(field) in unread:
            LOG.warning(
                "rules on %s test the derived field; the source column is %s",
                field,
                source_name(field),
            )


def _build_bronze(
    con: duckdb.DuckDBPyConnection,
    ingest: FlatIngest,
    source: Path,
    *,
    table: str,
    batch_id: str,
    now: datetime,
) -> None:
    columns = ", ".join(ident(c) for c in ingest.source_columns)
    con.execute(
        _sql("bronze", bronze=ident(table), columns=columns),
        {"batch_id": batch_id, "ingested_at": now, "source_file": source.name},
    )


def _typed(con: duckdb.DuckDBPyConnection, ingest: FlatIngest) -> None:
    """``typed``: the derived fields next to the source columns."""
    a = ingest.arrival
    units = " + ".join(f"TRY_CAST({ident(c)} AS BIGINT)" for c in ingest.units)
    columns = ", ".join(ident(c) for c in ingest.source_columns)
    con.execute(
        _sql(
            "typed",
            columns=columns,
            year=ident(a.year),
            month=ident(a.month),
            day=ident(a.day),
            units=units,
            price=ident(ingest.unit_price),
            cancel=ident(ingest.cancelled.column),
        ),
        {
            "cancelled_values": ingest.cancelled.cancelled,
            "kept_values": ingest.cancelled.kept,
        },
    )


def _condition(rule: FlatRule, params: dict[str, object]) -> str:
    """SQL of a rule's condition; NULL (unknown) never matches a comparison."""
    assert rule.when is not None
    when = rule.when
    if when.op == "is_null":
        test = " OR ".join(f"{ident(f)} IS NULL" for f in when.fields)
    elif when.range is not None:
        low, high = f"lo_{rule.code}", f"hi_{rule.code}"
        params[low], params[high] = when.range
        test = f"{ident(when.fields[0])} NOT BETWEEN ${low} AND ${high}"
    else:
        terms = " + ".join(
            ident(f) if f in DERIVED_FIELDS else f"TRY_CAST({ident(f)} AS DOUBLE)"
            for f in when.fields
        )
        name = f"v_{rule.code}"
        params[name] = when.value
        test = f"({terms}) {SYMBOLS[when.op]} ${name}"
    if not rule.include_cancelled:
        test = f"({test}) AND NOT cancelled"
    return f"coalesce({test}, FALSE)"


def _reason(rule: FlatRule, ingest: FlatIngest, params: dict[str, object]) -> str:
    """``<title>: field=value, ...`` for the rows the rule claims."""
    params[f"t_{rule.code}"] = rule.title
    if rule.when is None:
        return f"${f't_{rule.code}'}"
    # A date or a flag that could not be read is explained by the columns it was made of.
    made_of = {
        "event_date": [ingest.arrival.year, ingest.arrival.month, ingest.arrival.day],
        "cancelled": [ingest.cancelled.column],
    }
    fields = [x for f in rule.when.fields for x in made_of.get(f, [f])]
    pieces = []
    for i, f in enumerate(fields):
        params[f"f_{rule.code}_{i}"] = f
        value = f"coalesce(CAST({ident(f)} AS VARCHAR), 'empty')"
        pieces.append(f"concat(${f'f_{rule.code}_{i}'}, '=', {value})")
    return f"concat(${f't_{rule.code}'}, ': ', concat_ws(', ', {', '.join(pieces)}))"


def _build_dq(
    con: duckdb.DuckDBPyConnection,
    ingest: FlatIngest,
    *,
    batch_id: str,
    now: datetime,
) -> None:
    errors = [r for r in ingest.rules if r.severity == "error"]
    warnings = [r for r in ingest.rules if r.severity == "warning"]

    # The first error rule a row fails claims it.
    params: dict[str, object] = {}
    cases = []
    for r in errors:
        params[f"c_{r.code}"] = r.code
        params[f"n_{r.code}"] = r.name
        cond = _condition(r, params)
        cases.append(
            f"WHEN {cond} THEN {{'code': ${f'c_{r.code}'}, 'name': ${f'n_{r.code}'}, "
            f"'reason': {_reason(r, ingest, params)}}}"
        )
    hit = f"CASE {' '.join(cases)} END" if cases else "NULL"
    con.execute(_sql("dq_hits", hit=hit), params)
    con.execute(
        _sql("quarantine_records"),
        {"batch_id": batch_id, "source_table": ingest.source_table, "detected_at": now},
    )

    parts = []
    params = {}
    for r in warnings:
        params[f"c_{r.code}"] = r.code
        if r.duplicate:
            cond = "_is_copy" if r.include_cancelled else "_is_copy AND NOT cancelled"
        else:
            cond = _condition(r, params)
        parts.append(
            _sql(
                "warning",
                code=f"${f'c_{r.code}'}",
                reason=_reason(r, ingest, params),
                condition=cond,
            )
        )
    if parts:
        union = " UNION ALL ".join(parts)
        params |= {"batch_id": batch_id, "source_table": ingest.source_table}
        con.execute(_sql("dq_warnings", union=union), params)
    else:
        con.execute(_sql("dq_warnings_empty"))
    con.execute(_sql("dq_batch_summary"), {"batch_id": batch_id})


def _complete_months(first: date, last: date) -> tuple[date, date]:
    """First day of the first complete month and the day after the last complete one.

    The month of the first arrival never counts: stays that began before the file are not in it,
    so their nights of that month are missing (A-043). Both dates come from accepted rows, so a
    profile needs a rule against implausible dates: one mistyped year would move the window.
    """
    start = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_end = calendar.monthrange(last.year, last.month)[1]
    end = last + timedelta(days=1) if last.day == month_end else last.replace(day=1)
    return start, end


def _build_gold(
    con: duckdb.DuckDBPyConnection, ingest: FlatIngest, tables: FlatTables
) -> tuple[date, date]:
    """Silver and gold; returns the first and the last start date."""
    dims = ", ".join(ident(d) for d in ingest.dimensions)
    silver_dims = ", ".join(
        f"{ident(column)} AS {ident(gold)}" for gold, column in ingest.dimensions.items()
    )
    booked = "CAST(NULL AS DATE)"
    if ingest.lead_time:
        lead = f"TRY_CAST({ident(ingest.lead_time)} AS INTEGER)"
        booked = f"CAST(event_date - {lead} AS DATE)"
    con.execute(_sql("silver_bookings", dims=silver_dims, booked=booked))
    # Fails loudly if the profile's rules let a row through that the contract cannot hold.
    for batch in reader(con, select_ordered(tables.silver, "silver_bookings")):
        validate_batch(tables.silver, batch)
    row = fetch_one(con, _sql("start_dates"))
    if row is None or row[0] is None:
        raise DataQualityError("no row passed the data-quality rules")
    first, last = row
    con.execute(_sql("gold_kpi_daily", dims=dims), {"last": last})
    start, end = _complete_months(first, last)
    con.execute(_sql("gold_kpi_agg", dims=dims), {"start": start, "end": end})
    nothing = tables.alerts.schema.empty_table()
    bind_table(con, "dq_alerts_src", nothing)
    con.execute(_sql("dq_alerts"))
    con.unregister("dq_alerts_src")
    months = scalar(con, "SELECT count(*) FROM gold_kpi_agg")
    if not months:
        raise DataQualityError("the file holds no complete month")
    return first, last


def _check_target(target: Path, profile: str, settings: Settings) -> None:
    """Refuse to replace a database that another data set was published to."""
    if not target.exists():
        return
    con = connect(target, read_only=True, settings=settings)
    try:
        owner = scalar(con, "SELECT value FROM etl_meta WHERE key = 'profile'")
    except duckdb.Error:
        owner = None
    finally:
        con.close()
    if owner != profile:
        raise ConfigError(
            "the target database holds another data set", target=str(target), profile=profile
        )


def _export(
    con: duckdb.DuckDBPyConnection, directory: Path, specs: tuple[TableSpec, ...], cfg: EtlConfig
) -> None:
    if directory.exists():
        shutil.rmtree(directory)
    for spec in specs:
        write_stream(
            directory / f"{spec.name}.parquet",
            spec,
            reader(con, select_ordered(spec, spec.name), batch_rows=cfg.batch_rows),
            row_group_size=cfg.row_group_size,
        )


def run_flat(
    profile: str,
    source: Path,
    cfg: EtlConfig | None = None,
    *,
    settings: Settings | None = None,
) -> FlatResult:
    """Load ``source`` with the rules of ``profile`` and publish the profile's database.

    Raises:
        ConfigError: unknown profile, two headers for one column, or the target database belongs
            to another data set.
        ContractError: the file lacks a column or a result violates its contract.
        DataQualityError: nothing is left to publish.
        PublishError: the live database could not be replaced.
    """
    settings = settings or Settings()
    cfg = cfg or EtlConfig()
    ingest = load_ingest(settings, profile)
    if not source.is_file():
        raise ConfigError("source file not found", file=str(source))
    target = settings.analytic_path(profile)
    _check_target(target, profile, settings)
    digest = file_sha256(source)
    run_id = f"{profile}-{digest[:8]}"
    row_id = batches.start(
        settings.app_state_db,
        run_id=run_id,
        mode="full",
        cutoff=None,
        source_file=source.name,
    )
    try:
        result = _run(ingest, profile, source, digest, run_id, target, cfg, settings)
    except Exception as exc:
        batches.fail(settings.app_state_db, row_id, f"{type(exc).__name__}: {exc}")
        raise
    ok = result.rows_in - result.rows_quarantined
    batches.finish(
        settings.app_state_db,
        row_id,
        batches.BatchOutcome(
            run_id,
            result.rows_in,
            ok,
            result.rows_warned,
            result.rows_quarantined,
            ok / result.rows_in if result.rows_in else None,
            result.content_hash,
        ),
    )
    return result


def _run(
    ingest: FlatIngest,
    profile: str,
    source: Path,
    digest: str,
    run_id: str,
    target: Path,
    cfg: EtlConfig,
    settings: Settings,
) -> FlatResult:
    tables = flat_tables(ingest)
    next_db = target.with_name(target.stem + ".next.duckdb")
    for stale in (next_db, next_db.with_name(next_db.name + ".wal")):
        stale.unlink(missing_ok=True)
    next_db.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)

    con = connect(next_db, settings=settings)
    try:
        _load_source(con, ingest, source)
        _build_bronze(con, ingest, source, table=tables.bronze.name, batch_id=run_id, now=now)
        _typed(con, ingest)
        _build_dq(con, ingest, batch_id=run_id, now=now)
        first, last = _build_gold(con, ingest, tables)
        _export(con, settings.data_dir / "bronze" / profile, (tables.bronze,), cfg)
        _export(
            con,
            settings.data_dir / "silver" / profile,
            (tables.silver, pc.QUARANTINE_RECORDS, tables.warnings, pc.DQ_BATCH_SUMMARY),
            cfg,
        )
        hashed = (tables.bronze, tables.silver, *tables.served)
        counts: dict[str, int] = {}
        hashes: dict[str, str] = {}
        for spec in hashed:
            if spec.name == pc.ETL_META.name:
                continue
            hashes[spec.name], counts[spec.name] = hash_query(
                con, spec, select_ordered(spec, spec.name), cfg.batch_rows
            )
        content_hash = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        meta = {
            "profile": profile,
            "run_id": run_id,
            "as_of": last.isoformat(),
            "first_date": first.isoformat(),
            "etl_version": ETL_VERSION,
            "content_hash": content_hash,
            "source_file": source.name,
            "source_sha256": digest,
        }
        bind_table(con, "etl_meta_src", pa.table({"key": list(meta), "value": list(meta.values())}))
        con.execute(_sql("etl_meta"))
        con.unregister("etl_meta_src")
        summary = fetch_one(
            con,
            "SELECT rows_in, rows_quarantined, rows_warned FROM dq_batch_summary",
        )
        assert summary is not None
        by_rule = {
            str(code): int(rows) for code, rows in con.execute(_sql("rows_by_rule")).fetchall()
        }
        _drop_working(con, tables)
        expected = {s.name: counts[s.name] for s in tables.served if s.name != pc.ETL_META.name}
        expected[pc.ETL_META.name] = len(meta)
        con.execute("CHECKPOINT")
    finally:
        con.close()
    validate(next_db, expected)
    archive_outgoing(target, content_hash, monthly_table=pc.GOLD_KPI_AGG.name, settings=settings)
    publish(next_db, target, retries=cfg.publish_retries, pause_seconds=cfg.publish_retry_seconds)
    prune_releases(target)
    rows_in, quarantined, warned = summary
    return FlatResult(
        run_id=run_id,
        rows_in=int(rows_in),
        rows_quarantined=int(quarantined),
        rows_warned=int(warned),
        by_rule=by_rule,
        first_date=first,
        as_of=last,
        content_hash=content_hash,
        source_sha256=digest,
        database=target,
    )


def _drop_working(con: duckdb.DuckDBPyConnection, tables: FlatTables) -> None:
    """Only the served tables stay in the published file."""
    con.execute("DROP VIEW IF EXISTS src")
    for table in ("src_rows", "typed", "dq_hits", tables.bronze.name, tables.silver.name):
        con.execute(f"DROP TABLE IF EXISTS {ident(table)}")


def result_summary(result: FlatResult) -> dict[str, Any]:
    """JSON form of a result (for the CLI and the experiment)."""
    return {
        "run_id": result.run_id,
        "rows_in": result.rows_in,
        "rows_quarantined": result.rows_quarantined,
        "rows_warned": result.rows_warned,
        "by_rule": result.by_rule,
        "first_date": result.first_date.isoformat(),
        "as_of": result.as_of.isoformat(),
        "content_hash": result.content_hash,
        "source_sha256": result.source_sha256,
    }
