import json
import logging

import pytest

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
