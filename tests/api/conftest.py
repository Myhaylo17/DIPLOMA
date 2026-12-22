"""API fixtures: the application on the published tier-T database."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from _support import PROFILES, REGISTRY
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.paths import RunPaths

API = "/api/v1"


def api_settings(base: Settings) -> Settings:
    """Settings of a test database with the repository's profiles and registry."""
    return base.model_copy(update={"profiles_dir": PROFILES, "registry_path": REGISTRY})


@pytest.fixture(scope="session")
def api_cfg(gold_t: tuple[RunPaths, Settings]) -> Settings:
    """Settings of the tier-T database."""
    return api_settings(gold_t[1])


@pytest.fixture
def client(api_cfg: Settings, tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """Client with its own scenario store; the analytic file is shared and read-only."""
    cfg = api_cfg.model_copy(
        update={"app_state_db": tmp_path_factory.mktemp("state") / "app_state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        yield c
