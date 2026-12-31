"""Which ``.env`` the settings are read from. A variable that is set already always wins over it."""

from __future__ import annotations

import codecs
import os
from pathlib import Path
from typing import Final


def find_env_file() -> Path | None:
    """``.env`` in the root of the repository, whatever directory the process was started in;
    without a repository around the package, the one in the working directory.

    ``KPITREE_ENV_FILE`` names another file; an empty value reads none (the tests do that, so the
    settings of a developer neither change a result nor send real mail).
    """
    named = os.environ.get("KPITREE_ENV_FILE")
    if named is not None:
        return Path(named).resolve() if named.strip() else None
    root = Path(__file__).resolve().parents[3]
    return (root if (root / "pyproject.toml").is_file() else Path.cwd()) / ".env"


def encoding_of(path: Path | None) -> str:
    """UTF-8, or UTF-16 if the file says so: ``>`` of Windows PowerShell writes that."""
    try:
        with open(path or "", "rb") as file:
            start = file.read(2)
    except OSError:
        start = b""
    return "utf-16" if start in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE) else "utf-8-sig"


ENV_FILE: Final = find_env_file()
ENV_ENCODING: Final = encoding_of(ENV_FILE)
