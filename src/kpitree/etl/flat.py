"""ETL of one flat booking file: CSV → bronze → DQ gate → silver → gold → atomic publish.

A profile with an ``ingest`` section (:mod:`kpitree.contracts.ingest`) is loaded here. There is
no history of rates, no fleet and no costs, so there is nothing to version or prorate by time:
a kept booking earns ``units x unit price``, one unit per day from its start date, or, with
``spread: none``, its whole value on its own date (ADR-0026). Every run rebuilds everything from
the one file, which keeps a re-run on the same file byte-identical in content.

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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import yaml

from kpitree.common.db import attach, connect, fetch_one, scalar
from kpitree.common.errors import ConfigError, ContractError, DataQualityError
from kpitree.common.hashing import file_sha256
from kpitree.common.settings import Settings, is_workspace_id
from kpitree.common.sql import ident, statement
from kpitree.common.values import date_sql, number_sql, tidy_sql, whole_sql
from kpitree.contracts import pipeline as pc
from kpitree.contracts.ingest import (
    DERIVED_FIELDS,
    SYMBOLS,
    EventDate,
    FlatIngest,
    FlatRule,
    FlatTables,
    flat_tables,
    source_name,
)
from kpitree.contracts.schemas import TableSpec
from kpitree.contracts.worker import GateCounts, StageId
from kpitree.etl import batches
from kpitree.etl.config import EtlConfig
from kpitree.etl.headers import column_names, count_rows, read_headers
from kpitree.etl.io import (
    bind_table,
    hash_query,
    read_text,
    reader,
    select_ordered,
    write_stream,
)
from kpitree.etl.publish import archive_outgoing, prune_releases, publish, validate
from kpitree.quality.contracts import validate_batch

ETL_VERSION = "1.0.0"
PKG = "kpitree.etl"
_PROFILE_ID = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
LOG = logging.getLogger(__name__)
_PUBLISHED = "published"  # the new database while the served tables are copied to it
# Called when a stage starts; with the counts of the gate when the DQ gate has finished.
Progress = Callable[[StageId, GateCounts | None], None]


class FlatDataError(DataQualityError):
    """The file was read, but nothing can be published from it; ``code`` says why."""

    def __init__(self, code: str, message: str, **context: object) -> None:
        super().__init__(message, **context)
        self.code = code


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
        notes: What a person should know about the result, in sentences (``spread: none`` only).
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
    notes: tuple[str, ...] = ()


def load_ingest(settings: Settings, profile: str) -> FlatIngest:
    """The ``ingest`` section of ``<profiles_dir>/<profile>.yaml``.

    Raises:
        ConfigError: for an unknown profile or one that does not read a flat file.
    """
    if not _PROFILE_ID.fullmatch(profile):
        raise ConfigError("not a profile id", profile=profile)
    path = settings.profile_path(profile)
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


def _load_source(con: duckdb.DuckDBPyConnection, ingest: FlatIngest, source: Path) -> list[str]:
    """``src_rows``: the file as text, numbered in file order, with a hash of the whole row.

    Returns the names of all columns of the file, in file order.

    Raises:
        ContractError: if the headers do not fit the profile or DuckDB did not read every row.
    """
    names = column_names(read_headers(source, ingest.delimiter), ingest)
    _warn_shadowed(names, ingest)
    expected = count_rows(source, ingest.delimiter)
    read_text(con, source, names, ingest.delimiter).create_view("src", replace=True)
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
    return names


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
    lenient = ingest.lenient
    params: dict[str, object] = {}
    cancelled = "FALSE"
    if ingest.cancelled is not None:
        flag = f"trim({ident(ingest.cancelled.column)})"
        if lenient:
            flag = f"lower({tidy_sql(ident(ingest.cancelled.column))})"
        cancelled = (
            f"CASE WHEN list_contains($cancelled_values, {flag}) THEN TRUE "
            f"WHEN list_contains($kept_values, {flag}) THEN FALSE END"
        )
        params = {
            "cancelled_values": ingest.cancelled.cancelled,
            "kept_values": ingest.cancelled.kept,
        }
    a = ingest.arrival
    if isinstance(a, EventDate):
        event_date = date_sql(ident(a.column), a.format)
    else:
        parts = " || '-' || ".join(ident(c) for c in (a.year, a.month, a.day))
        event_date = f"CAST(try_strptime({parts}, ['%Y-%B-%d', '%Y-%m-%d']) AS DATE)"

    value = ident(ingest.value_column)
    if lenient:  # more digits than the money type has, so that rounding happens once, on the row
        units = [whole_sql(number_sql(ident(c), ingest.decimal)) for c in ingest.units]
        stated = f"TRY_CAST({number_sql(value, ingest.decimal)} AS DECIMAL(28, 6))"
        total = "TRY_CAST(_stated * TRY_CAST(_units AS DECIMAL(10, 0)) AS DECIMAL(12, 2))"
    else:
        units = [f"TRY_CAST({ident(c)} AS BIGINT)" for c in ingest.units]
        stated = f"TRY_CAST({value} AS DECIMAL(12, 2))"
        total = "TRY_CAST(_units * _stated AS DECIMAL(12, 2))"
    unit_price = "TRY_CAST(_stated AS DECIMAL(12, 2))"
    if ingest.amount is not None:
        total = "TRY_CAST(_stated AS DECIMAL(12, 2))"
        unit_price = f"TRY_CAST({total} / nullif(_units, 0) AS DECIMAL(12, 2))"
    con.execute(
        _sql(
            "typed",
            columns=", ".join(
                f"{tidy_sql(ident(c))} AS {ident(c)}" if lenient else ident(c)
                for c in ingest.source_columns
            ),
            event_date=event_date,
            units=" + ".join(units) or "CAST(1 AS BIGINT)",
            stated=stated,
            unit_price=unit_price,
            total=total,
            cancelled=cancelled,
        ),
        params or None,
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
    made_of: dict[str, list[str]] = {
        "event_date": list(ingest.date_columns),
        "cancelled": [ingest.cancelled.column] if ingest.cancelled else [],
    }
    shown: dict[str, str] = {}
    if ingest.lenient:  # the values as written, under the headers of the file
        made_of |= {
            "units": ingest.units,
            "stated_value": [ingest.value_column],
            "price_total": [*ingest.units, ingest.value_column],
        }
        shown = dict(ingest.column_mapping)
    fields = list(dict.fromkeys(x for f in rule.when.fields for x in made_of.get(f, [f])))
    pieces = []
    for i, f in enumerate(fields):
        params[f"f_{rule.code}_{i}"] = shown.get(f, f)
        value = f"coalesce(CAST({ident(f)} AS VARCHAR), 'empty')"
        pieces.append(f"concat(${f'f_{rule.code}_{i}'}, '=', {value})")
    return f"concat(${f't_{rule.code}'}, ': ', concat_ws(', ', {', '.join(pieces)}))"


def _build_dq(
    con: duckdb.DuckDBPyConnection,
    ingest: FlatIngest,
    names: list[str],
    *,
    batch_id: str,
    now: datetime,
) -> None:
    """Rejected rows, warnings and their summary. ``names`` are the columns of the file: the
    payload of a rejected row holds all of them, and only rejected rows get one."""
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
        _sql(
            "quarantine_records",
            payload=", ".join(f"{ident(n)} := _t.{ident(n)}" for n in names),
        ),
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


def _gate_counts(con: duckdb.DuckDBPyConnection, ingest: FlatIngest) -> GateCounts:
    """What the gate decided, for the progress callback."""
    row = fetch_one(
        con, "SELECT rows_in, rows_ok, rows_quarantined, rows_warned FROM dq_batch_summary"
    )
    assert row is not None
    errors = {r.code for r in ingest.rules if r.severity == "error"}
    by_rule = {
        str(code): int(rows)
        for code, rows in con.execute(_sql("rows_by_rule")).fetchall()
        if code in errors
    }
    return GateCounts(
        rows_in=int(row[0]),
        rows_passed=int(row[1]),
        rows_quarantined=int(row[2]),
        rows_warned=int(row[3]),
        by_rule=by_rule,
    )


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


def _booked_months(first: date, last: date, *, monthly_file: bool) -> tuple[date, date]:
    """As :func:`_complete_months` for rows that are booked on their own date.

    Nothing reaches into the file from before it, so the first month counts when the data start on
    its first day. A file whose dates are all the first day, or all the last day, of a month holds
    one row per month: there every month is complete.
    """
    after_last = (last.replace(day=28) + timedelta(days=4)).replace(day=1)
    if monthly_file:
        return first.replace(day=1), after_last
    start = first if first.day == 1 else (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = after_last if last + timedelta(days=1) == after_last else last.replace(day=1)
    return start, end


def _covered(
    con: duckdb.DuckDBPyConnection, ingest: FlatIngest, first: date, last: date
) -> tuple[date, date]:
    """First and last day the file speaks about, within the months of the accepted rows.

    ``first`` and ``last`` are the dates of accepted rows. A shop that sold on 1 January is covered
    from that day, also when the amounts of the day could not be read. Rows whose date itself was
    rejected (missing, implausible) say nothing.
    """
    params: dict[str, object] = {"first": first, "last": last}
    on_date = [
        r
        for r in ingest.rules
        if r.severity == "error" and r.when is not None and r.when.fields == ["event_date"]
    ]
    implausible = " OR ".join(_condition(r, params) for r in on_date) or "FALSE"
    row = fetch_one(con, _sql("covered_dates", implausible=implausible), params)
    assert row is not None
    return row[0], row[1]


def _check_months(con: duckdb.DuckDBPyConnection, needed: int, first: date, last: date) -> None:
    """Every page compares two months, so an upload needs at least two complete ones."""
    months = int(scalar(con, "SELECT count(DISTINCT period) FROM gold_kpi_agg"))
    if months < needed:
        raise FlatDataError(
            "not_enough_months",
            f"The usable rows run from {first} to {last} and hold {months} complete "
            f"{'month' if months == 1 else 'months'}; at least {needed} are needed. A month is "
            "complete when the data reach from its first to its last day. A file with one row per "
            "month needs the first or the last day of the month as its date.",
        )


def _build_silver(
    con: duckdb.DuckDBPyConnection, ingest: FlatIngest, tables: FlatTables
) -> tuple[date, date, bool]:
    """Silver; returns the first and the last date, and whether the file has one row per month."""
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
        raise FlatDataError("no_valid_rows", "no row passed the data-quality rules")
    return row[0], row[1], bool(row[2])


def _build_gold(
    con: duckdb.DuckDBPyConnection,
    ingest: FlatIngest,
    tables: FlatTables,
    span: tuple[date, date, bool],
    min_months: int,
) -> tuple[date, date]:
    """Gold: the daily table up to the last start date, the monthly one with complete months.

    Returns the first day of the first complete month and the day after the last one.
    """
    first, last, monthly_file = span
    dims = ", ".join(ident(d) for d in ingest.dimensions)
    try:
        if ingest.spread == "daily":
            con.execute(_sql("gold_kpi_daily", dims=dims), {"last": last})
            start, end = _complete_months(first, last)
        else:
            con.execute(_sql("gold_kpi_daily_on_date", dims=dims))
            covered = _covered(con, ingest, first, last)
            start, end = _booked_months(*covered, monthly_file=monthly_file)
        con.execute(_sql("gold_kpi_agg", dims=dims), {"start": start, "end": end})
    except duckdb.ConversionException as exc:
        raise FlatDataError(
            "amount_too_large",
            "The amounts of one segment add up to more than 9,999,999,999.99 in a month, which is "
            "the largest amount that can be stored.",
        ) from exc
    nothing = tables.alerts.schema.empty_table()
    bind_table(con, "dq_alerts_src", nothing)
    con.execute(_sql("dq_alerts"))
    con.unregister("dq_alerts_src")
    if ingest.spread == "none":
        _check_months(con, min_months, first, last)
    elif not scalar(con, "SELECT count(*) FROM gold_kpi_agg"):
        raise FlatDataError("not_enough_months", "the file holds no complete month")
    return start, end


def _notes(
    con: duckdb.DuckDBPyConnection, ingest: FlatIngest, start: date, end: date
) -> tuple[str, ...]:
    """What happened to kept rows without any rule: left out of the months, or rounded."""
    if ingest.spread == "daily":
        return ()
    notes = []
    row = fetch_one(con, _sql("left_out_months"), {"start": start, "end": end})
    assert row is not None
    if row[0]:
        months = " and ".join(row[1])
        notes.append(
            f"Only complete months are compared: {int(row[0]):,} accepted rows of {months} are in "
            "no monthly total, because the data do not cover these months from the first to the "
            "last day."
        )
    exact = "stated_value"
    if ingest.amount is None:
        exact = "CAST(units AS DECIMAL(10, 0)) * stated_value"
    rounded = int(scalar(con, _sql("rounded_rows", exact=exact)))
    if rounded:
        notes.append(
            f"{rounded:,} accepted rows have a value with more than two decimals. It was rounded "
            "to two decimals, row by row."
        )
    return tuple(notes)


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


def _copy_served(con: duckdb.DuckDBPyConnection, tables: FlatTables, target: Path) -> None:
    """Write the served tables to the new file ``target``.

    DuckDB does not give the space of dropped tables back, so the tables of the work stay in a
    database of their own: 15 million rows left a file of 2.9 GB for 3 MB of results (ADR-0027).
    """
    attach(con, target, _PUBLISHED)
    for spec in tables.served:
        published = f"{ident(_PUBLISHED)}.{ident(spec.name)}"
        con.execute(
            _sql("publish_table", published=published, select=select_ordered(spec, spec.name))
        )
    con.execute(f"DETACH {ident(_PUBLISHED)}")  # writes the checkpoint


def _remove_database(path: Path) -> None:
    for stale in (path, path.with_name(path.name + ".wal")):
        stale.unlink(missing_ok=True)


def run_flat(
    profile: str,
    source: Path,
    cfg: EtlConfig | None = None,
    *,
    settings: Settings | None = None,
    progress: Progress | None = None,
) -> FlatResult:
    """Load ``source`` with the rules of ``profile`` and publish the profile's database.

    ``progress`` is called when a stage starts, and once more with the counts of the gate.

    Raises:
        ConfigError: unknown profile, two headers for one column, or the target database belongs
            to another data set.
        ContractError: the file lacks a column or a result violates its contract.
        FlatDataError: nothing is left to publish, or an amount is too large to be stored.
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
        report = progress or (lambda stage, counts: None)
        result = _run(ingest, profile, source, digest, run_id, target, cfg, settings, report)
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
    progress: Progress,
) -> FlatResult:
    tables = flat_tables(ingest)
    next_name = f"{target.name}.tmp" if is_workspace_id(profile) else f"{target.stem}.next.duckdb"
    next_db = target.with_name(next_name)
    work_db = settings.duckdb_temp_dir / f"{target.stem}.work.duckdb"
    _remove_database(next_db)
    _remove_database(work_db)
    next_db.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)

    # A file and not the memory, so that tables larger than the limit can leave it. Statements
    # that need an order say so; the others may store their rows as they come.
    con = connect(work_db, settings=settings, keep_order=False)
    try:
        progress("raw", None)
        names = _load_source(con, ingest, source)
        progress("bronze", None)
        _build_bronze(con, ingest, source, table=tables.bronze.name, batch_id=run_id, now=now)
        progress("dq_gate", None)
        _typed(con, ingest)
        _build_dq(con, ingest, names, batch_id=run_id, now=now)
        progress("dq_gate", _gate_counts(con, ingest))
        progress("silver", None)
        span = _build_silver(con, ingest, tables)
        first, last, _ = span
        progress("gold", None)
        start, end = _build_gold(con, ingest, tables, span, settings.ingest_min_months)
        notes = _notes(con, ingest, start, end)
        progress("publish", None)
        if not is_workspace_id(profile):  # nothing reads the layers of a workspace (ADR-0027)
            _export(con, settings.layer_dir("bronze", profile), (tables.bronze,), cfg)
            _export(
                con,
                settings.layer_dir("silver", profile),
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
        _copy_served(con, tables, next_db)
        expected = {s.name: counts[s.name] for s in tables.served if s.name != pc.ETL_META.name}
        expected[pc.ETL_META.name] = len(meta)
    finally:
        con.close()
        _remove_database(work_db)
    validate(next_db, expected, settings=settings)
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
        notes=notes,
    )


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
