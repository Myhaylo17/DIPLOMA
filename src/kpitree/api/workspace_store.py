"""Workspaces and ingest jobs in ``app_state.sqlite`` (ADR-0026).

Like the scenarios: one short connection per call, WAL, values bound as parameters. The tables are
made when the first job starts. Reading never makes them, so an API that is not used for uploads
leaves the state file as it is.

Every workspace and job has an owner (ADR-0028). A row from the time before accounts has none and
belongs to nobody.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from kpitree.common.sqlite import write_transaction
from kpitree.contracts.worker import GateCounts, StageId

WorkspaceStatus = Literal["building", "ready", "deleting"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]
JOBS_KEPT = 200  # finished jobs whose status can still be asked for
# The scenarios own PRAGMA user_version; these tables only appear next to them.
DDL = """
CREATE TABLE IF NOT EXISTS workspaces (
  workspace_id     TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  name_key         TEXT NOT NULL,
  status           TEXT NOT NULL CHECK (status IN ('building', 'ready', 'deleting')),
  source_file      TEXT NOT NULL,
  run_id           TEXT,
  rows_passed      INTEGER,
  rows_quarantined INTEGER,
  created_at       TEXT NOT NULL,
  owner_id         TEXT
);
CREATE TABLE IF NOT EXISTS ingest_jobs (
  job_id           TEXT PRIMARY KEY,
  workspace_id     TEXT NOT NULL,
  workspace_name   TEXT NOT NULL,
  status           TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
  stage            TEXT,
  rows_in          INTEGER,
  rows_passed      INTEGER,
  rows_quarantined INTEGER,
  rows_warned      INTEGER,
  by_rule_json     TEXT NOT NULL DEFAULT '[]',
  notes_json       TEXT NOT NULL DEFAULT '[]',
  error_code       TEXT,
  error_message    TEXT,
  created_at       TEXT NOT NULL,
  finished_at      TEXT,
  owner_id         TEXT
)
"""
_JOB = (
    "SELECT job_id, workspace_id, workspace_name, status, stage, rows_in, rows_passed, "
    "rows_quarantined, rows_warned, by_rule_json, notes_json, error_code, error_message, "
    "created_at, finished_at, owner_id FROM ingest_jobs "
)
_WORKSPACE = (
    "SELECT workspace_id, name, status, source_file, run_id, rows_passed, rows_quarantined, "
    "created_at, owner_id FROM workspaces "
)


class DuplicateNameError(Exception):
    """A live workspace of this owner has the name."""


class TooManyWorkspacesError(Exception):
    """The limit of workspaces is reached: of the owner, or of the ``server``."""

    def __init__(self, server: bool) -> None:
        super().__init__()
        self.server = server


class TooManyJobsError(Exception):
    """The queue is full."""


@dataclass(frozen=True)
class RuleRows:
    """Rows that one rule quarantined."""

    code: str
    title: str
    rows: int


@dataclass(frozen=True)
class StoredWorkspace:
    """A row of ``workspaces``."""

    workspace_id: str
    name: str
    status: WorkspaceStatus
    source_file: str
    run_id: str | None
    rows_passed: int | None
    rows_quarantined: int | None
    created_at: datetime
    owner_id: str | None


@dataclass(frozen=True)
class StoredJob:
    """A row of ``ingest_jobs``."""

    job_id: str
    workspace_id: str
    workspace_name: str
    status: JobStatus
    stage: StageId | None
    rows_in: int | None
    rows_passed: int | None
    rows_quarantined: int | None
    rows_warned: int | None
    created_at: datetime
    finished_at: datetime | None
    owner_id: str | None
    error: tuple[str, str] | None = None
    by_rule: list[RuleRows] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def name_key(name: str) -> str:
    """What two names are compared by: no difference of case, width or spaces."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class WorkspaceStore:
    """Workspaces and jobs in one SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One write transaction; the lock is taken first, so what is read in it stays true."""
        with write_transaction(self.path, DDL) as con:
            _add_owners(con)
            yield con

    def _read(self, sql: str, params: Sequence[object] = ()) -> list[tuple[object, ...]]:
        """Rows of a query; none when nothing was ever uploaded."""
        if not self.path.is_file():
            return []
        with closing(sqlite3.connect(self.path, timeout=10)) as con:
            if not _has_tables(con):
                return []
            if not _has_owners(con):  # a file from before the accounts, not started yet
                sql = sql.replace("owner_id", "NULL")
            return con.execute(sql, tuple(params)).fetchall()

    def exists(self) -> bool:
        """Whether the tables are there."""
        if not self.path.is_file():
            return False
        with closing(sqlite3.connect(self.path, timeout=10)) as con:
            return _has_tables(con)

    def migrate(self) -> None:
        """Add the owners to tables of an earlier version, if there are such tables."""
        if self.exists():
            with closing(sqlite3.connect(self.path, timeout=10)) as con:
                done = _has_owners(con)
            if not done:
                with self._write():
                    pass

    # ---- workspaces ----

    def workspaces(self) -> list[StoredWorkspace]:
        """Every row, newest first."""
        rows = self._read(_WORKSPACE + "ORDER BY created_at DESC, rowid DESC")
        return [_workspace(r) for r in rows]

    def workspace(self, workspace_id: str) -> StoredWorkspace | None:
        """One workspace, whatever its status."""
        rows = self._read(_WORKSPACE + "WHERE workspace_id = ?", (workspace_id,))
        return _workspace(rows[0]) if rows else None

    def name_taken(self, name: str, owner_id: str) -> bool:
        """Whether a live workspace of the owner has this name."""
        sql = (
            "SELECT 1 FROM workspaces WHERE name_key = ? AND owner_id = ? AND status <> 'deleting'"
        )
        return bool(self._read(sql, (name_key(name), owner_id)))

    def reserve(
        self,
        *,
        job_id: str,
        workspace_id: str,
        owner_id: str,
        name: str,
        source_file: str,
        max_workspaces: int,
        max_total: int,
        max_waiting: int,
        max_waiting_total: int,
    ) -> None:
        """Add a workspace that is being built and its queued job.

        Raises:
            DuplicateNameError: a live workspace of the owner has the name.
            TooManyWorkspacesError: no room for another workspace.
            TooManyJobsError: no room in the queue. Nothing is added in any of these cases.
        """
        with self._write() as con:
            now = _now()
            try:
                con.execute(
                    "INSERT INTO workspaces (workspace_id, name, name_key, status, source_file, "
                    "created_at, owner_id) VALUES (?, ?, ?, 'building', ?, ?, ?)",
                    (workspace_id, name, name_key(name), source_file, now, owner_id),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateNameError(name) from exc
            live = "SELECT count(*) FROM workspaces WHERE status <> 'deleting'"
            own = int(con.execute(live + " AND owner_id = ?", (owner_id,)).fetchone()[0])
            if own > max_workspaces:
                raise TooManyWorkspacesError(server=False)
            if int(con.execute(live).fetchone()[0]) > max_total:
                raise TooManyWorkspacesError(server=True)
            waiting = "SELECT count(*) FROM ingest_jobs WHERE status = 'queued'"
            own = int(con.execute(waiting + " AND owner_id = ?", (owner_id,)).fetchone()[0])
            if own >= max_waiting or con.execute(waiting).fetchone()[0] >= max_waiting_total:
                raise TooManyJobsError
            con.execute(
                "INSERT INTO ingest_jobs (job_id, workspace_id, workspace_name, status, "
                "created_at, owner_id) VALUES (?, ?, ?, 'queued', ?, ?)",
                (job_id, workspace_id, name, now, owner_id),
            )
            con.execute(
                "DELETE FROM ingest_jobs WHERE status IN ('succeeded', 'failed') AND job_id NOT IN "
                "(SELECT job_id FROM ingest_jobs ORDER BY rowid DESC LIMIT ?)",
                (JOBS_KEPT,),
            )

    def mark_deleting(self, workspace_id: str, owner_id: str) -> bool:
        """Hide a ready workspace; ``False`` if the owner has none with this id."""
        if not self.exists():
            return False
        with self._write() as con:
            cursor = con.execute(
                "UPDATE workspaces SET status = 'deleting' WHERE workspace_id = ? "
                "AND owner_id = ? AND status = 'ready'",
                (workspace_id, owner_id),
            )
            return cursor.rowcount > 0

    def forget(self, workspace_id: str) -> None:
        """Remove the row of a workspace whose files are gone."""
        with self._write() as con:
            con.execute("DELETE FROM workspaces WHERE workspace_id = ?", (workspace_id,))

    def remove_traces(self, workspace_id: str) -> None:
        """Remove the saved scenarios and the batch history of a workspace."""
        with self._write() as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master").fetchall()}
            if "scenarios" in tables:
                con.execute("DELETE FROM scenarios WHERE profile = ?", (workspace_id,))
            if "batches" in tables:  # run ids are `<profile>-<hash>`
                prefix = f"{workspace_id}-"
                con.execute(
                    "DELETE FROM batches WHERE substr(run_id, 1, ?) = ?", (len(prefix), prefix)
                )

    # ---- jobs ----

    def job(self, job_id: str) -> StoredJob | None:
        """One job."""
        rows = self._read(_JOB + "WHERE job_id = ?", (job_id,))
        return _job(rows[0]) if rows else None

    def unfinished_jobs(self) -> list[StoredJob]:
        """Jobs that wait or run."""
        rows = self._read(_JOB + "WHERE status IN ('queued', 'running') ORDER BY rowid")
        return [_job(r) for r in rows]

    def start(self, job_id: str) -> None:
        """The job runs now."""
        with self._write() as con:
            con.execute(
                "UPDATE ingest_jobs SET status = 'running', stage = 'raw' WHERE job_id = ?",
                (job_id,),
            )

    def stage(
        self, job_id: str, stage: StageId, gate: GateCounts | None, by_rule: Sequence[RuleRows]
    ) -> None:
        """The stage that runs now; with ``gate`` the counts of the finished DQ gate."""
        with self._write() as con:
            con.execute("UPDATE ingest_jobs SET stage = ? WHERE job_id = ?", (stage, job_id))
            if gate is not None:
                con.execute(
                    "UPDATE ingest_jobs SET rows_in = ?, rows_passed = ?, rows_quarantined = ?, "
                    "rows_warned = ?, by_rule_json = ? WHERE job_id = ?",
                    (
                        gate.rows_in,
                        gate.rows_passed,
                        gate.rows_quarantined,
                        gate.rows_warned,
                        json.dumps([[r.code, r.title, r.rows] for r in by_rule]),
                        job_id,
                    ),
                )

    def succeed(self, job_id: str, workspace_id: str, run_id: str, notes: Sequence[str]) -> None:
        """The database is published: the workspace is ready and the job done, in one step."""
        with self._write() as con:
            con.execute(
                "UPDATE workspaces SET status = 'ready', run_id = ?, "
                "(rows_passed, rows_quarantined) = (SELECT rows_passed, rows_quarantined "
                "FROM ingest_jobs WHERE job_id = ?) WHERE workspace_id = ?",
                (run_id, job_id, workspace_id),
            )
            con.execute(
                "UPDATE ingest_jobs SET status = 'succeeded', stage = 'publish', notes_json = ?, "
                "finished_at = ? WHERE job_id = ?",
                (json.dumps(list(notes)), _now(), job_id),
            )

    def fail(self, job_id: str, workspace_id: str, code: str, message: str) -> None:
        """The job failed: the name is free again and the files are to be removed."""
        with self._write() as con:
            con.execute(
                "UPDATE workspaces SET status = 'deleting' WHERE workspace_id = ? "
                "AND status = 'building'",
                (workspace_id,),
            )
            con.execute(
                "UPDATE ingest_jobs SET status = 'failed', error_code = ?, error_message = ?, "
                "finished_at = ? WHERE job_id = ?",
                (code, message, _now(), job_id),
            )


def _has_tables(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'table' "
        "AND name IN ('workspaces', 'ingest_jobs')"
    ).fetchone()
    return int(row[0]) == 2


def _has_owners(con: sqlite3.Connection) -> bool:
    return "owner_id" in {r[1] for r in con.execute("PRAGMA table_info(workspaces)").fetchall()}


def _add_owners(con: sqlite3.Connection) -> None:
    """Two people may use the same name, so a name is unique for its owner only."""
    if not _has_owners(con):
        con.execute("DROP INDEX IF EXISTS workspaces_name")
        for table in ("workspaces", "ingest_jobs"):
            con.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS workspaces_owner_name ON workspaces "
        "(owner_id, name_key) WHERE status <> 'deleting'"
    )


def _count(value: object) -> int | None:
    return None if value is None else int(str(value))


def _workspace(r: tuple[object, ...]) -> StoredWorkspace:
    return StoredWorkspace(
        workspace_id=str(r[0]),
        name=str(r[1]),
        status=r[2],  # type: ignore[arg-type]  # the CHECK of the table
        source_file=str(r[3]),
        run_id=None if r[4] is None else str(r[4]),
        rows_passed=_count(r[5]),
        rows_quarantined=_count(r[6]),
        created_at=datetime.fromisoformat(str(r[7])),
        owner_id=None if r[8] is None else str(r[8]),
    )


def _job(r: tuple[object, ...]) -> StoredJob:
    return StoredJob(
        job_id=str(r[0]),
        workspace_id=str(r[1]),
        workspace_name=str(r[2]),
        status=r[3],  # type: ignore[arg-type]  # the CHECK of the table
        stage=r[4],  # type: ignore[arg-type]  # written by `start` and `stage` only
        rows_in=_count(r[5]),
        rows_passed=_count(r[6]),
        rows_quarantined=_count(r[7]),
        rows_warned=_count(r[8]),
        by_rule=[RuleRows(str(c), str(t), int(n)) for c, t, n in json.loads(str(r[9]))],
        notes=[str(n) for n in json.loads(str(r[10]))],
        error=None if r[11] is None else (str(r[11]), str(r[12])),
        created_at=datetime.fromisoformat(str(r[13])),
        finished_at=None if r[14] is None else datetime.fromisoformat(str(r[14])),
        owner_id=None if r[15] is None else str(r[15]),
    )
