"""Loading of named SQL statements from package ``.sql`` files.

A file holds one or more statements, each introduced by a line ``-- name: <identifier>``.
Values are always bound parameters (``$name``); the text of a statement never changes at run
time, so every query can be printed as-is for the Explain drawer.
"""

from __future__ import annotations

import re
from functools import cache
from importlib import resources

from kpitree.common.errors import ConfigError, ContractError

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NAME = re.compile(r"^--\s*name:\s*([a-z_][a-z0-9_]*)\s*$", re.MULTILINE)


@cache
def load_statements(package: str, filename: str, folder: str = "sql") -> dict[str, str]:
    """All named statements of ``package/<folder>/filename`` (``folder`` defaults to ``sql``).

    Raises:
        ConfigError: if the file is missing, has no statements or repeats a name.
    """
    try:
        text = resources.files(package).joinpath(folder, filename).read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:
        raise ConfigError("SQL file not found", package=package, file=filename) from exc
    marks = list(_NAME.finditer(text))
    if not marks:
        raise ConfigError("SQL file has no '-- name:' statements", file=filename)
    out: dict[str, str] = {}
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        name = mark.group(1)
        if name in out:
            raise ConfigError("duplicate SQL statement name", file=filename, name=name)
        out[name] = text[mark.end() : end].strip().rstrip(";").strip()
    return out


def statement(package: str, filename: str, name: str, folder: str = "sql") -> str:
    """One named statement.

    Raises:
        ConfigError: if the statement does not exist.
    """
    stmts = load_statements(package, filename, folder)
    if name not in stmts:
        raise ConfigError("unknown SQL statement", file=filename, name=name)
    return stmts[name]


def ident(name: str) -> str:
    """Quote an identifier taken from an allow-list (contracts, profile YAML), never from input.

    Raises:
        ContractError: if the name is not a plain identifier.
    """
    if not _IDENT.fullmatch(name):
        raise ContractError("not a plain identifier", name=name)
    return f'"{name}"'
