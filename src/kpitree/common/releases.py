"""Names and places of archived releases (ADR-0021, decision C).

A release is the version of the data that one publication made live. Before a new publication
replaces ``analytic.duckdb``, the ETL keeps the monthly table and ``etl_meta`` of the outgoing file
as ``<dir>/releases/<live file stem>/<version>.duckdb``. The version is the first
:data:`VERSION_LENGTH` hex digits of the content hash. A version is looked up in the directory
listing and never turned into a path from a request, so a request value cannot name a file.
"""

from __future__ import annotations

import re
from pathlib import Path

VERSION_LENGTH = 16  # hex digits of the content hash that name a data version
KEEP_RELEASES = 12  # archives kept per database file

_HASH = re.compile(rf"[0-9a-f]{{{VERSION_LENGTH},}}")
_VERSION = re.compile(rf"[0-9a-f]{{{VERSION_LENGTH}}}")
_FILE = re.compile(rf"([0-9a-f]{{{VERSION_LENGTH}}})\.duckdb")


def version_of(content_hash: str | None) -> str | None:
    """Version named by a content hash; ``None`` unless the hash is lower-case hex."""
    if content_hash is None or not _HASH.fullmatch(content_hash):
        return None
    return content_hash[:VERSION_LENGTH]


def releases_dir(live_db: Path) -> Path:
    """Directory of the archives of ``live_db``: ``<dir>/releases/<stem>``."""
    return live_db.parent / "releases" / live_db.stem


def release_path(live_db: Path, version: str) -> Path:
    """Archive file of ``version``.

    Raises:
        ValueError: if ``version`` is not :data:`VERSION_LENGTH` lower-case hex digits.
    """
    if not _VERSION.fullmatch(version):
        raise ValueError(f"not a release version: {version!r}")
    return releases_dir(live_db) / f"{version}.duckdb"


def archived_versions(live_db: Path) -> dict[str, Path]:
    """Archives found in the directory, ``version -> file``; other files are ignored."""
    directory = releases_dir(live_db)
    if not directory.is_dir():
        return {}
    found = {}
    for entry in directory.iterdir():
        match = _FILE.fullmatch(entry.name)
        if match and entry.is_file():
            found[match.group(1)] = entry
    return dict(sorted(found.items()))
