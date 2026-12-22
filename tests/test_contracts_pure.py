"""ADR-0010: contracts describe schemas and do no file or network I/O."""

from __future__ import annotations

import ast
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parents[1] / "src" / "kpitree" / "contracts"
FORBIDDEN_CALLS = {"open", "read_parquet", "write_table", "read_table", "write_text", "read_text"}
FORBIDDEN_IMPORTS = {"duckdb", "polars", "pandas", "requests", "httpx", "sqlite3", "socket"}


def test_contracts_modules_do_no_io() -> None:
    offences: list[str] = []
    for path in CONTRACTS.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                offences += [
                    f"{path.name}: import {a.name}"
                    for a in node.names
                    if a.name.split(".")[0] in FORBIDDEN_IMPORTS
                ]
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
                FORBIDDEN_IMPORTS
            ):
                offences.append(f"{path.name}: from {node.module}")
            elif isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                if name in FORBIDDEN_CALLS:
                    offences.append(f"{path.name}: call {name}")
    assert not offences, offences
