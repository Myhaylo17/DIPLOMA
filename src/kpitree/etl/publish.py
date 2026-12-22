"""Atomic publication of ``analytic.duckdb`` (ADR-0008, ADR-0014).

The ETL builds ``analytic.next.duckdb``, checks it, then replaces the live file with
``os.replace``. On Windows the replace fails with ``PermissionError`` while any process still
has the live file open (measured: ``WinError 5``), so the replace is retried for a bounded time;
readers open one short-lived connection per request and release the file quickly.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from kpitree.common import db
from kpitree.common.db import fetch_one
from kpitree.common.errors import KpiTreeError


class PublishError(KpiTreeError):
    """The new database could not be validated or put in place."""


def validate(path: Path, expected_rows: dict[str, int]) -> None:
    """Open the built database read-only and compare table row counts.

    Raises:
        PublishError: if a table is missing or has a different row count.
    """
    con = db.connect(path, read_only=True)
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
