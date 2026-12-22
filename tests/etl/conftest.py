"""Fixtures for ETL tests: an isolated data directory with one tier-T run."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from kpitree.common.settings import Settings
from kpitree.etl.paths import RunPaths, resolve_run
from kpitree.generator.run import generate


def make_settings(root: Path) -> Settings:
    """Settings that keep every file of a test under ``root``."""
    return Settings(
        data_dir=root,
        analytic_db=root / "gold" / "analytic.duckdb",
        app_state_db=root / "app_state" / "app_state.sqlite",
        duckdb_temp_dir=root / "tmp",
        duckdb_memory_limit="1GB",
        duckdb_threads=2,
    )


@pytest.fixture(scope="session")
def tier_t(tmp_path_factory: pytest.TempPathFactory) -> tuple[RunPaths, Settings]:
    """Tier T, seed 1, generated once per session (read-only for tests)."""
    root = tmp_path_factory.mktemp("etl_data")
    result = generate("T", 1, out=root)
    settings = make_settings(root)
    return resolve_run(root, settings.analytic_db, run_id=result.run_id), settings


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
