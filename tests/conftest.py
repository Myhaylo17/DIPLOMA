"""Shared fixtures: settings confined to a directory and one tier-T run per session."""

from __future__ import annotations

import pytest

from _support import make_settings
from kpitree.common.settings import Settings
from kpitree.etl.paths import RunPaths, resolve_run
from kpitree.generator.run import generate


@pytest.fixture(scope="session")
def tier_t(tmp_path_factory: pytest.TempPathFactory) -> tuple[RunPaths, Settings]:
    """Tier T, seed 1, generated once per session (read-only for tests)."""
    root = tmp_path_factory.mktemp("etl_data")
    result = generate("T", 1, out=root)
    settings = make_settings(root)
    return resolve_run(root, settings.analytic_db, run_id=result.run_id), settings
