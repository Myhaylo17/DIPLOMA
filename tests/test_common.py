import json
import logging
import os
from pathlib import Path

import pytest

from kpitree.auth.settings import AuthSettings
from kpitree.common.errors import ConfigError, KpiTreeError
from kpitree.common.logging import configure_logging
from kpitree.common.settings import Settings


def test_error_carries_context() -> None:
    err = ConfigError("bad profile", file="car_rental.yaml", rule="R01")
    assert isinstance(err, KpiTreeError)
    assert "file='car_rental.yaml'" in str(err)
    assert err.context["rule"] == "R01"


def test_settings_defaults_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KPITREE_API_PORT", "9000")
    monkeypatch.setenv("KPITREE_CORS_ORIGINS", "http://localhost:1, http://127.0.0.1:2")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.api_port == 9000
    assert s.cors_origin_list == ["http://localhost:1", "http://127.0.0.1:2"]


def test_json_logging(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    configure_logging("INFO")  # idempotent: still one handler
    logging.getLogger("kpitree.test").info("hello", extra={"batch_id": "b1"})
    line = capsys.readouterr().err.strip().splitlines()[-1]
    data = json.loads(line)
    assert data["message"] == "hello"
    assert data["batch_id"] == "b1"


def test_a_host_sets_the_limits_of_an_upload_by_their_short_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in {
        "INGEST_MAX_MB": "100",
        "INGEST_MAX_ROWS": "2000",
        "DUCKDB_MEMORY_LIMIT": "512MB",
        "DUCKDB_THREADS": "1",
        "INGEST_TIMEOUT_SEC": "90",
    }.items():
        monkeypatch.setenv(name, value)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.ingest_max_bytes, s.ingest_max_rows) == (100 * 2**20, 2000)
    assert (s.ingest_memory_limit, s.ingest_threads) == ("512MB", 1)
    assert s.ingest_job_timeout_seconds == 90
    assert (s.duckdb_memory_limit, s.duckdb_threads) == ("4GB", 4)  # the API has its own
    monkeypatch.setenv("KPITREE_INGEST_MAX_ROWS", "3000")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.ingest_max_rows == 3000  # how the worker process gets it


def test_the_example_of_the_environment_states_the_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copy of .env.example changes nothing."""
    for name in list(os.environ):
        known = name.lower() in AuthSettings.model_fields
        if known or name.startswith(("KPITREE_", "INGEST_", "DUCKDB_")):
            monkeypatch.delenv(name)
    example = Path(__file__).resolve().parents[1] / ".env.example"
    assert Settings(_env_file=example) == Settings(_env_file=None)  # type: ignore[call-arg]
    assert AuthSettings(_env_file=example) == AuthSettings(_env_file=None)  # type: ignore[call-arg]
    text = example.read_text(encoding="utf-8")
    assert [n for n in AuthSettings.model_fields if f"\n{n.upper()}=" not in text] == []
