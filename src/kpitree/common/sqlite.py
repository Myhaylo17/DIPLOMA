"""How every store writes to ``app_state.sqlite`` (ADR-0008)."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

_WAIT_SECONDS = 10.0
_FIRST = threading.Lock()


def use_wal(con: sqlite3.Connection) -> None:
    """Put the file into WAL mode, once.

    The first switch of a new file fails at once with "database is locked" while another connection
    is there; SQLite does not apply its timeout to it. So only one thread of the process tries, and
    it tries again when another process was first.

    Raises:
        sqlite3.OperationalError: if the file stays locked.
    """
    if _is_wal(con):
        return
    with _FIRST:
        end = time.monotonic() + _WAIT_SECONDS
        while not _is_wal(con):
            try:
                con.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.01)


@contextmanager
def write_transaction(path: Path, ddl: str) -> Iterator[sqlite3.Connection]:
    """One write transaction on a connection of its own; ``ddl`` makes missing tables first.

    The lock is taken at the beginning, so what is read inside stays true until the end.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as con:
        use_wal(con)
        con.execute("BEGIN IMMEDIATE")
        try:
            for statement in ddl.split(";"):
                con.execute(statement)
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")


def _is_wal(con: sqlite3.Connection) -> bool:
    return str(con.execute("PRAGMA journal_mode").fetchone()[0]) == "wal"
