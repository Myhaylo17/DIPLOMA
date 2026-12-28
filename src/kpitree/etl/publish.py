"""Atomic publication of ``analytic.duckdb`` (ADR-0008, ADR-0014).

The ETL builds ``analytic.next.duckdb``, checks it, then replaces the live file with
``os.replace``. On Windows the replace fails with ``PermissionError`` while any process still
has the live file open (measured: ``WinError 5``), so the replace is retried for a bounded time;
readers open one short-lived connection per request and release the file quickly.

Before the replace, :func:`archive_outgoing` keeps the monthly table and ``etl_meta`` of the
outgoing file as a release (ADR-0021), so the next publication can be compared with it.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa

from kpitree.common import db
from kpitree.common.db import fetch_one
from kpitree.common.errors import KpiTreeError
from kpitree.common.releases import (
    KEEP_RELEASES,
    archived_versions,
    release_path,
    version_of,
)
from kpitree.common.settings import Settings
from kpitree.common.sql import ident
from kpitree.etl.io import bind_table

LOG = logging.getLogger(__name__)
ETL_META = "etl_meta"
RELEASE_META = "release_meta"


class PublishError(KpiTreeError):
    """The new database could not be validated or put in place."""


def validate(
    path: Path, expected_rows: dict[str, int], *, settings: Settings | None = None
) -> None:
    """Open the built database read-only and compare table row counts.

    Raises:
        PublishError: if a table is missing or has a different row count.
    """
    con = db.connect(path, read_only=True, settings=settings)
    try:
        present = {r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        views = fetch_one(con, "SELECT count(*) FROM duckdb_views() WHERE NOT internal")
        if views and views[0]:
            raise PublishError("database still holds views", path=str(path))
        for table, rows in sorted(expected_rows.items()):
            if table not in present:
                raise PublishError("table missing from database", table=table, path=str(path))
            got = fetch_one(con, f'SELECT count(*) FROM "{table}"')
            if got is None or int(got[0]) != rows:
                raise PublishError("row count changed", table=table, expected=rows, got=got)
    finally:
        con.close()


def publish(next_db: Path, live_db: Path, *, retries: int, pause_seconds: float) -> int:
    """Replace ``live_db`` with ``next_db``.

    Returns:
        Number of failed attempts before the replace succeeded.

    Raises:
        PublishError: if the file stays locked for all attempts.
    """
    live_db.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(retries):
        try:
            os.replace(next_db, live_db)
            return attempt
        except PermissionError as exc:
            last = exc
            time.sleep(pause_seconds)
    raise PublishError(
        "analytic database stays locked by a reader",
        live=str(live_db),
        attempts=retries,
        error=str(last),
    )


def _read_outgoing(
    live_db: Path, monthly_table: str, settings: Settings
) -> tuple[pa.Table, pa.Table]:
    """The monthly table and ``etl_meta`` of the live file; the connection is closed on return."""
    con = db.connect(live_db, read_only=True, settings=settings)
    try:
        monthly = con.sql(f"SELECT * FROM {ident(monthly_table)}").to_arrow_table()
        meta = con.sql(f"SELECT * FROM {ident(ETL_META)}").to_arrow_table()
    finally:
        con.close()
    return monthly, meta


def _write_release(
    path: Path,
    tables: dict[str, pa.Table],
    published_at: str,
    settings: Settings,
) -> None:
    """A database of ``tables`` and ``release_meta`` (checkpointed and closed on return)."""
    con = db.connect(path, settings=settings)
    try:
        for name, table in tables.items():
            bind_table(con, "release_src", table)
            con.execute(f"CREATE TABLE {ident(name)} AS SELECT * FROM release_src")
            con.unregister("release_src")
        con.execute(f"CREATE TABLE {ident(RELEASE_META)} (key VARCHAR, value VARCHAR)")
        con.execute(
            f"INSERT INTO {ident(RELEASE_META)} VALUES ('published_at', $published_at)",
            {"published_at": published_at},
        )
        con.execute("CHECKPOINT")
    finally:
        con.close()


def prune_releases(live_db: Path) -> None:
    """Delete all but the :data:`KEEP_RELEASES` newest archives (by modification time).

    Called after :func:`publish`, so a failed publication never costs an old release. A failure
    here is logged as a warning.
    """
    try:
        files = archived_versions(live_db).values()
        newest_first = sorted(files, key=lambda f: (f.stat().st_mtime_ns, f.name), reverse=True)
        for stale in newest_first[KEEP_RELEASES:]:
            stale.unlink()
    except OSError:
        LOG.warning("could not delete an old release", exc_info=True)


def _archive(live_db: Path, new_hash: str, monthly_table: str, settings: Settings) -> Path | None:
    stat = live_db.stat()
    monthly, meta = _read_outgoing(live_db, monthly_table, settings)
    old_hash = dict(zip(meta["key"].to_pylist(), meta["value"].to_pylist(), strict=True)).get(
        "content_hash"
    )
    version = version_of(old_hash)
    if version is None or old_hash == new_hash:
        return None
    target = release_path(live_db, version)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{version}.next.duckdb")
    published_at = datetime.fromtimestamp(stat.st_mtime_ns / 1e9, UTC).isoformat()
    try:
        for stale in (temp, temp.with_name(temp.name + ".wal")):
            stale.unlink(missing_ok=True)
        _write_release(temp, {monthly_table: monthly, ETL_META: meta}, published_at, settings)
        os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        os.replace(temp, target)
    finally:
        for stale in (temp, temp.with_name(temp.name + ".wal")):
            stale.unlink(missing_ok=True)
    return target


def archive_outgoing(
    live_db: Path, new_hash: str | None, *, monthly_table: str, settings: Settings
) -> Path | None:
    """Keep the outgoing release before ``live_db`` is replaced (ADR-0021, decision C).

    Copies the monthly table and ``etl_meta`` of the live file, plus ``release_meta`` with
    ``published_at`` (its modification time, UTC), to ``<version>.duckdb`` in the releases
    directory of ``live_db``. The rows travel as Arrow, so no path enters SQL. The connection to
    the live file is closed on return:
    on Windows it must be, or the replace in :func:`publish` fails.

    Returns:
        The archive, or ``None`` without a live file, without a hash, or when the outgoing
        content is the incoming one. Any failure is logged as a warning and publishing goes on.
    """
    if not new_hash or not live_db.is_file():
        return None
    try:
        return _archive(live_db, new_hash, monthly_table, settings)
    except Exception:
        LOG.warning("could not archive the outgoing release", exc_info=True)
        return None
