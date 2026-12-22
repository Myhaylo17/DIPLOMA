"""Every DuckDB connection under ``src/kpitree`` is opened by ``kpitree.common.db.connect``.

That factory sets ``TimeZone = 'UTC'`` and the memory, thread and spill limits (ADR-0008,
ADR-0014). A direct ``duckdb.connect`` or a module-level ``duckdb.sql`` (which runs on DuckDB's
default connection) would silently use the machine's zone; this test fails on both, so it also
covers the Phase 3 engine and the API as soon as they exist.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "kpitree"
FACTORY = SRC / "common" / "db.py"
# Module-level functions that open or use a connection outside the factory.
FORBIDDEN = {
    "connect",
    "default_connection",
    "sql",
    "query",
    "execute",
    "from_arrow",
    "from_df",
    "from_parquet",
    "read_parquet",
    "read_csv",
    "read_csv_auto",
    "read_json",
    "table",
    "values",
}


def offenders(source: str, filename: str) -> list[str]:
    """Calls or imports in ``source`` that bypass the factory, as ``file:line name``."""
    tree = ast.parse(source, filename)
    aliases = {"duckdb"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases |= {a.asname or a.name for a in node.names if a.name == "duckdb"}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "duckdb":
            found += [
                f"{filename}:{node.lineno} from duckdb import {a.name}"
                for a in node.names
                if a.name in FORBIDDEN
            ]
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
            and node.attr in FORBIDDEN
        ):
            found.append(f"{filename}:{node.lineno} {node.value.id}.{node.attr}")
    return found


def test_only_the_factory_opens_duckdb_connections() -> None:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if path != FACTORY:
            found += offenders(path.read_text(encoding="utf-8"), str(path.relative_to(SRC)))
    assert found == []


@pytest.mark.parametrize(
    "source",
    [
        "import duckdb\ncon = duckdb.connect()",
        "import duckdb as d\nd.sql('SELECT 1')",
        "from duckdb import connect",
        "import duckdb\nf = duckdb.read_parquet",
    ],
)
def test_the_check_catches_bypasses(source: str) -> None:
    assert offenders(source, "x.py")


def test_the_check_allows_types_and_the_factory() -> None:
    source = (
        "import duckdb\nfrom kpitree.common import db\n"
        "def f(con: duckdb.DuckDBPyConnection) -> None:\n"
        "    c = db.connect()\n    c.sql('SELECT 1')\n    raise duckdb.Error\n"
    )
    assert offenders(source, "x.py") == []
