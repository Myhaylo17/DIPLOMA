"""Batch history in ``app_state.sqlite`` (KB §3.9 ``batches``; ADR-0008: writable state lives
only in SQLite). One row per ETL run; rows are only ever inserted or closed, never rewritten,
except that a full rebuild marks the earlier rows of its run ``superseded``."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

DDL = """
CREATE TABLE IF NOT EXISTS batches (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id           TEXT NOT NULL,
  batch_id         TEXT,
  source_file      TEXT NOT NULL,
  mode             TEXT NOT NULL CHECK (mode IN ('incremental', 'full')),
  status           TEXT NOT NULL
                   CHECK (status IN ('running', 'succeeded', 'noop', 'failed', 'superseded')),
  cutoff           TEXT,
  started_at       TEXT NOT NULL,
  finished_at      TEXT,
  rows_in          INTEGER,
  rows_ok          INTEGER,
  rows_warned      INTEGER,
  rows_quarantined INTEGER,
  health_score     REAL,
  content_hash     TEXT,
  error            TEXT
);
CREATE INDEX IF NOT EXISTS batches_run ON batches (run_id, id);
"""


@dataclass(frozen=True)
class BatchOutcome:
    """Numbers recorded when a run finishes (bookings of the run's own batch)."""

    batch_id: str | None
    rows_in: int
    rows_ok: int
    rows_warned: int
    rows_quarantined: int
    health_score: float | None
    content_hash: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(DDL)
    return con


def start(path: Path, *, run_id: str, mode: str, cutoff: str | None, source_file: str) -> int:
    """Insert a ``running`` row and return its id."""
    with closing(_connect(path)) as con, con:
        cur = con.execute(
            "INSERT INTO batches (run_id, source_file, mode, status, cutoff, started_at) "
            "VALUES (?, ?, ?, 'running', ?, ?)",
            (run_id, source_file, mode, cutoff, _now()),
        )
        if mode == "full":
            con.execute(
                "UPDATE batches SET status = 'superseded' "
                "WHERE run_id = ? AND id < ? AND status IN ('succeeded', 'noop')",
                (run_id, cur.lastrowid),
            )
        return int(cur.lastrowid or 0)


def finish(path: Path, row_id: int, outcome: BatchOutcome) -> None:
    """Close a run as ``succeeded`` (new batch) or ``noop`` (nothing new)."""
    status = "succeeded" if outcome.batch_id is not None else "noop"
    with closing(_connect(path)) as con, con:
        con.execute(
            "UPDATE batches SET status = ?, finished_at = ?, batch_id = ?, rows_in = ?, "
            "rows_ok = ?, rows_warned = ?, rows_quarantined = ?, health_score = ?, "
            "content_hash = ? WHERE id = ?",
            (
                status,
                _now(),
                outcome.batch_id,
                outcome.rows_in,
                outcome.rows_ok,
                outcome.rows_warned,
                outcome.rows_quarantined,
                outcome.health_score,
                outcome.content_hash,
                row_id,
            ),
        )


def fail(path: Path, row_id: int, error: str) -> None:
    """Close a run as ``failed`` with the error text."""
    with closing(_connect(path)) as con, con:
        con.execute(
            "UPDATE batches SET status = 'failed', finished_at = ?, error = ? WHERE id = ?",
            (_now(), error[:4000], row_id),
        )


def history(path: Path, run_id: str) -> list[dict[str, object]]:
    """All rows of a run, oldest first."""
    with closing(_connect(path)) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM batches WHERE run_id = ? ORDER BY id", (run_id,))
        return [dict(r) for r in rows]
