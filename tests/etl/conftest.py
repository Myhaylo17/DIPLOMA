"""Fixtures for ETL tests: an isolated data directory with one tier-T run."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from _support import make_settings
from kpitree.common.settings import Settings
from kpitree.etl.paths import RunPaths, resolve_run


@pytest.fixture
def fresh(tier_t: tuple[RunPaths, Settings], tmp_path: Path) -> tuple[RunPaths, Settings]:
    """A private data dir with a copy of the generated raw and truth files."""
    import shutil

    paths, _ = tier_t
    for part in ("raw", "ground_truth"):
        shutil.copytree(paths.data_dir / part / paths.run_id, tmp_path / part / paths.run_id)
    settings = make_settings(tmp_path)
    return resolve_run(tmp_path, settings.analytic_db, run_id=paths.run_id), settings


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    """In-memory connection with the pipeline's time zone."""
    c = duckdb.connect()
    c.execute("SET TimeZone = 'UTC'")
    return c
