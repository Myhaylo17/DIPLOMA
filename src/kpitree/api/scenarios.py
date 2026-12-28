"""Saved What-If scenarios in ``app_state.sqlite`` (KB §3.9 ``scenarios``, ADR-0008, ADR-0017).

Writable state lives here and never in the analytic DuckDB file. One short-lived connection per
call, WAL mode, values bound as parameters. The schema version is kept in ``PRAGMA user_version``.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from kpitree.common.sqlite import use_wal

SCHEMA_VERSION = 1
DDL = """
CREATE TABLE IF NOT EXISTS scenarios (
  scenario_id     TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  profile         TEXT NOT NULL,
  data_version    TEXT NOT NULL,
  levers_json     TEXT NOT NULL,
  use_elasticity  INTEGER NOT NULL CHECK (use_elasticity IN (0, 1)),
  filters_json    TEXT NOT NULL,
  results_json    TEXT NOT NULL,
  created_at      TEXT NOT NULL,
  UNIQUE (profile, name)
);
CREATE INDEX IF NOT EXISTS scenarios_profile ON scenarios (profile, created_at);
"""
_SELECT = (
    "SELECT scenario_id, name, profile, data_version, levers_json, use_elasticity, "
    "filters_json, results_json, created_at FROM scenarios "
)


class DuplicateScenarioError(Exception):
    """A scenario with this name already exists in the profile."""


class TooManyScenariosError(Exception):
    """The profile has as many scenarios as it may have."""


class SchemaVersionError(RuntimeError):
    """The state file was written by a newer version of the application."""


@dataclass(frozen=True)
class StoredScenario:
    """A row of ``scenarios``."""

    scenario_id: str
    name: str
    profile: str
    data_version: str
    levers_json: str
    use_elasticity: bool
    filters_json: str
    results_json: str
    created_at: datetime


class ScenarioStore:
    """Scenarios of every profile in one SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=10)
        version = int(con.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            con.close()
            raise SchemaVersionError(f"state schema {version} is newer than {SCHEMA_VERSION}")
        use_wal(con)
        con.executescript(DDL)
        if version < SCHEMA_VERSION:
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return con

    def list(self, profile: str) -> list[StoredScenario]:
        """Scenarios of a profile, oldest first."""
        with closing(self._connect()) as con:
            rows = con.execute(
                _SELECT + "WHERE profile = ? ORDER BY rowid",
                (profile,),
            ).fetchall()
        return [_row(r) for r in rows]

    def count(self, profile: str) -> int:
        """How many scenarios the profile has."""
        with closing(self._connect()) as con:
            return _count(con, profile)

    def exists(self, profile: str, name: str) -> bool:
        """Whether the profile has a scenario with this name."""
        with closing(self._connect()) as con:
            row = con.execute(
                "SELECT 1 FROM scenarios WHERE profile = ? AND name = ?", (profile, name)
            ).fetchone()
        return row is not None

    def add(
        self,
        *,
        name: str,
        profile: str,
        data_version: str,
        levers_json: str,
        use_elasticity: bool,
        filters_json: str,
        results_json: str,
        most: int,
    ) -> StoredScenario:
        """Insert a scenario.

        Raises:
            DuplicateScenarioError: if the profile already has a scenario with this name.
            TooManyScenariosError: if it already has ``most`` scenarios.
        """
        scenario_id = uuid.uuid4().hex
        created = datetime.now(UTC).replace(microsecond=0)
        with closing(self._connect()) as con:
            try:
                with con:
                    con.execute(
                        "INSERT INTO scenarios (scenario_id, name, profile, data_version, "
                        "levers_json, use_elasticity, filters_json, results_json, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            scenario_id,
                            name,
                            profile,
                            data_version,
                            levers_json,
                            int(use_elasticity),
                            filters_json,
                            results_json,
                            created.isoformat(),
                        ),
                    )
                    if _count(con, profile) > most:  # the insert is undone
                        raise TooManyScenariosError
            except sqlite3.IntegrityError as exc:
                raise DuplicateScenarioError(name) from exc
        return StoredScenario(
            scenario_id,
            name,
            profile,
            data_version,
            levers_json,
            use_elasticity,
            filters_json,
            results_json,
            created,
        )

    def rename(self, profile: str, scenario_id: str, name: str) -> StoredScenario | None:
        """Give a scenario another name; nothing else in the row changes.

        Returns:
            The renamed scenario, or ``None`` if the profile has no scenario with this id.

        Raises:
            DuplicateScenarioError: if another scenario of the profile has this name.
        """
        key = (profile, scenario_id)
        with closing(self._connect()) as con:
            try:
                with con:  # the update takes the write lock, so the row read is the row written
                    con.execute(
                        "UPDATE scenarios SET name = ? WHERE profile = ? AND scenario_id = ?",
                        (name, *key),
                    )
                    row = con.execute(
                        _SELECT + "WHERE profile = ? AND scenario_id = ?", key
                    ).fetchone()
            except sqlite3.IntegrityError as exc:
                raise DuplicateScenarioError(name) from exc
        return None if row is None else _row(row)

    def delete(self, profile: str, scenario_id: str) -> bool:
        """Remove a scenario; ``False`` if the profile has no scenario with this id."""
        with closing(self._connect()) as con, con:
            cursor = con.execute(
                "DELETE FROM scenarios WHERE profile = ? AND scenario_id = ?",
                (profile, scenario_id),
            )
        return cursor.rowcount > 0


def _count(con: sqlite3.Connection, profile: str) -> int:
    row = con.execute("SELECT count(*) FROM scenarios WHERE profile = ?", (profile,)).fetchone()
    return int(row[0])


def _row(r: tuple[object, ...]) -> StoredScenario:
    return StoredScenario(
        scenario_id=str(r[0]),
        name=str(r[1]),
        profile=str(r[2]),
        data_version=str(r[3]),
        levers_json=str(r[4]),
        use_elasticity=bool(r[5]),
        filters_json=str(r[6]),
        results_json=str(r[7]),
        created_at=datetime.fromisoformat(str(r[8])),
    )
