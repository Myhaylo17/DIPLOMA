"""The one setting every connection to ``app_state.sqlite`` shares (ADR-0008)."""

from __future__ import annotations

import sqlite3
import threading
import time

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


def _is_wal(con: sqlite3.Connection) -> bool:
    return str(con.execute("PRAGMA journal_mode").fetchone()[0]) == "wal"
