"""DuckDB connection factory (master prompt, ADR-0008).

This is the only place that opens a DuckDB connection: ``tests/test_db_connections.py`` fails
on any other ``duckdb.connect`` (or module-level ``duckdb.sql`` and friends) under
``src/kpitree``. Every connection gets ``memory_limit``, ``threads`` and ``temp_directory``
from settings and runs with ``TimeZone = 'UTC'``, so casting a timestamp to text, ``_row_hash``
and JSON payloads never depend on the machine's local zone. Business days are always computed
explicitly with ``timezone('Europe/Kyiv', ...)``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import duckdb

from kpitree.common.settings import Settings
from kpitree.common.sql import ident

BUSINESS_TZ = "Europe/Kyiv"


def connect(
    path: Path | None = None,
    *,
    read_only: bool = False,
    settings: Settings | None = None,
    memory_limit: str | None = None,
    keep_order: bool = True,
) -> duckdb.DuckDBPyConnection:
    """Open a configured DuckDB connection.

    Args:
        path: Database file, or ``None`` for an in-memory database (spills to the temp dir).
        read_only: Open the file read-only (the API always does).
        settings: Settings to read limits from; defaults to the environment.
        memory_limit: Override of ``settings.duckdb_memory_limit`` (e.g. a CLI flag).
        keep_order: ``False`` lets a statement without ``ORDER BY`` return and store its rows in
            any order, which needs less memory (DuckDB: ``preserve_insertion_order``).

    Returns:
        A connection; the caller owns it and must close it.
    """
    cfg = settings or Settings()
    cfg.duckdb_temp_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(
        str(path) if path is not None else ":memory:",
        read_only=read_only,
        config={
            "memory_limit": memory_limit or cfg.duckdb_memory_limit,
            "threads": cfg.duckdb_threads,
            "temp_directory": str(cfg.duckdb_temp_dir),
            "preserve_insertion_order": keep_order,
        },
    )
    con.execute("SET TimeZone = 'UTC'")
    return con


def attach(con: duckdb.DuckDBPyConnection, path: Path, name: str) -> None:
    """Open the database file ``path`` next to the one of ``con`` under ``name``.

    ``ATTACH`` takes no bound parameter, so the path becomes a quoted literal. It is built by the
    server; no request can name one.
    """
    literal = path.as_posix().replace("'", "''")
    con.execute(f"ATTACH '{literal}' AS {ident(name)}")


def fetch_one(
    con: duckdb.DuckDBPyConnection, sql: str, params: Mapping[str, object] | None = None
) -> tuple[Any, ...] | None:
    """First row of a query, draining the result (DuckDB 2 refuses new work on a connection
    whose last result was not fully fetched)."""
    rows = con.execute(sql, dict(params) if params else None).fetchall()
    return rows[0] if rows else None


def scalar(
    con: duckdb.DuckDBPyConnection, sql: str, params: Mapping[str, object] | None = None
) -> Any:
    """First column of the first row, or ``None``."""
    row = fetch_one(con, sql, params)
    return None if row is None else row[0]
