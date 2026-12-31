"""Shared fixtures: settings confined to a directory, one tier-T run per session, its published
gold database and the repository catalog."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

import _no_dotenv  # noqa: F401  (before kpitree)
from _releases import World, query
from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.releases import version_of
from kpitree.common.settings import Settings
from kpitree.etl.config import EtlConfig
from kpitree.etl.flat import FlatResult, run_flat
from kpitree.etl.paths import RunPaths, resolve_run
from kpitree.etl.pipeline import run_etl
from kpitree.generator.run import generate
from kpitree.metrics.models import Catalog


@pytest.fixture(scope="session")
def tier_t(tmp_path_factory: pytest.TempPathFactory) -> tuple[RunPaths, Settings]:
    """Tier T, seed 1, generated once per session (read-only for tests)."""
    root = tmp_path_factory.mktemp("etl_data")
    result = generate("T", 1, out=root)
    settings = make_settings(root)
    return resolve_run(root, settings.analytic_db, run_id=result.run_id), settings


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    """The car-rental catalog as shipped."""
    return Catalog.load(REGISTRY, PROFILES / "car_rental.yaml")


@pytest.fixture(scope="session")
def gold_t(
    tier_t: tuple[RunPaths, Settings], tmp_path_factory: pytest.TempPathFactory
) -> tuple[RunPaths, Settings]:
    """Tier T run through the ETL once; the analytic database is read-only for tests."""
    src, _ = tier_t
    root = tmp_path_factory.mktemp("metrics_data")
    for part in ("raw", "ground_truth"):
        shutil.copytree(src.data_dir / part / src.run_id, root / part / src.run_id)
    settings = make_settings(root)
    paths = resolve_run(root, settings.analytic_db, run_id=src.run_id)
    run_etl(paths, EtlConfig(), mode="full", settings=settings)
    return paths, settings


@pytest.fixture(scope="session")
def two_profiles(
    gold_t: tuple[RunPaths, Settings], tmp_path_factory: pytest.TempPathFactory
) -> tuple[Settings, FlatResult]:
    """A copy of the tier-T database with the flat profile published next to it."""
    _, source = gold_t
    root = tmp_path_factory.mktemp("two_profiles")
    settings = make_settings(root).model_copy(
        update={"profiles_dir": PROFILES, "registry_path": REGISTRY}
    )
    settings.analytic_db.parent.mkdir(parents=True)
    shutil.copyfile(source.analytic_db, settings.analytic_db)
    return settings, run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)


@pytest.fixture
def gold(gold_t: tuple[RunPaths, Settings]) -> Iterator[duckdb.DuckDBPyConnection]:
    """Read-only connection to the tier-T analytic database, as the API opens it."""
    paths, settings = gold_t
    con = db.connect(paths.analytic_db, read_only=True, settings=settings)
    try:
        yield con
    finally:
        con.close()


@pytest.fixture
def world(gold_t: tuple[RunPaths, Settings], tmp_path: Path) -> World:
    settings = make_settings(tmp_path)
    settings.analytic_db.parent.mkdir(parents=True)
    pristine = tmp_path / "pristine.duckdb"
    shutil.copyfile(gold_t[1].analytic_db, pristine)
    shutil.copyfile(pristine, settings.analytic_db)
    months = [
        r[0]
        for r in query(pristine, settings, "SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1")
    ]
    segments = [
        (r[0], r[1])
        for r in query(
            pristine,
            settings,
            f"SELECT class_id, branch_id FROM gold_kpi_agg WHERE period = DATE '{months[1]}' "
            "AND revenue > 0 ORDER BY 1, 2",
        )
    ]
    assert len(months) >= 6 and len(segments) >= 5
    digest = query(pristine, settings, "SELECT value FROM etl_meta WHERE key = 'content_hash'")[0][
        0
    ]
    return World(settings, pristine, version_of(digest) or "", months, segments)
