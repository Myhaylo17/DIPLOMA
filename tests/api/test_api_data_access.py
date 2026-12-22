"""The API never writes the analytic file and never holds it between requests (ADR-0008/0014)."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.api.context import open_readonly
from kpitree.common.settings import Settings


def _digest(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def _all_endpoints(c: TestClient) -> None:
    span = c.get(f"{API}/meta/schema").json()["data_span"]
    period = {"period_from": span["last_month"], "period_to": span["months_end"]}
    assert c.get(f"{API}/health").status_code == 200
    assert c.get(f"{API}/overview").status_code == 200
    assert c.get(f"{API}/decomposition", params={"metric_id": "profit"}).status_code == 200
    assert c.get(f"{API}/decomposition/compare").status_code == 200
    assert c.get(f"{API}/audit/pit", params=period).status_code == 200
    assert c.get(f"{API}/quality/summary").status_code == 200
    assert c.get(f"{API}/quality/quarantine").status_code == 200
    assert c.get(f"{API}/lineage").status_code == 200
    assert c.get(f"{API}/benchmarks").status_code == 200
    sim = c.post(f"{API}/whatif/simulate", json={"levers": {"price": {"*": 0.05}}})
    assert sim.status_code == 200
    assert c.post(f"{API}/whatif/scenarios", json={"name": "x", "levers": {}}).status_code == 201
    assert c.get(f"{API}/whatif/scenarios").status_code == 200
    key = sim.json()["revenue"]["median"]["explain_key"]
    assert c.get(f"{API}/lineage/explain/{key}").status_code == 200


def test_no_endpoint_changes_the_analytic_file(client: TestClient, api_cfg: Settings) -> None:
    before = _digest(api_cfg.analytic_db)
    _all_endpoints(client)
    assert _digest(api_cfg.analytic_db) == before


def test_scenarios_are_written_to_sqlite_only(client: TestClient, api_cfg: Settings) -> None:
    client.post(f"{API}/whatif/scenarios", json={"name": "keep", "levers": {}})
    state = client.app.state.kpitree.settings.app_state_db  # type: ignore[attr-defined]
    assert state.exists() and state != api_cfg.analytic_db
    with duckdb.connect(str(api_cfg.analytic_db), read_only=True) as con:
        tables = {
            r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()
        }
    assert "scenarios" not in tables


def test_the_connection_of_the_api_is_read_only(api_cfg: Settings) -> None:
    con = open_readonly(api_cfg, api_cfg.analytic_db)
    try:
        for sql in ("CREATE TABLE t (a INT)", "DELETE FROM gold_kpi_agg", "DROP TABLE dim_class"):
            with pytest.raises(duckdb.Error):
                con.execute(sql)
    finally:
        con.close()


def test_no_connection_is_held_between_requests_so_the_etl_can_replace_the_file(
    api_cfg: Settings, tmp_path: Path
) -> None:
    live = tmp_path / "gold" / "analytic.duckdb"
    live.parent.mkdir()
    shutil.copy(api_cfg.analytic_db, live)
    nxt = tmp_path / "gold" / "analytic.next.duckdb"
    shutil.copy(api_cfg.analytic_db, nxt)
    cfg = api_cfg.model_copy(
        update={"analytic_db": live, "app_state_db": tmp_path / "state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        v1 = c.get(f"{API}/health").json()["data_version"]
        _all_endpoints(c)
        assert c.get(f"{API}/decomposition", params={"metric_id": "nope"}).status_code == 422
        assert c.get(f"{API}/lineage/explain/garbage").status_code == 422
        os.replace(nxt, live)  # fails with PermissionError on Windows if a reader holds the file
        h = c.get(f"{API}/health").json()
        assert h["status"] == "ok" and h["data_version"] != v1


def test_a_new_file_changes_the_version_and_marks_scenarios_stale(
    api_cfg: Settings, tmp_path: Path
) -> None:
    live = tmp_path / "gold" / "analytic.duckdb"
    live.parent.mkdir()
    shutil.copy(api_cfg.analytic_db, live)
    cfg = api_cfg.model_copy(
        update={"analytic_db": live, "app_state_db": tmp_path / "state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        body = {"name": "A", "levers": {"price": {"*": 0.03}}}
        first = c.post(f"{API}/whatif/scenarios", json=body).json()
        assert first["stale"] is False
        nxt = tmp_path / "gold" / "analytic.next.duckdb"
        shutil.copy(api_cfg.analytic_db, nxt)
        os.replace(nxt, live)
        listed = c.get(f"{API}/whatif/scenarios").json()["scenarios"]
        assert listed[0]["stale"] is True and listed[0]["data_version"] == first["data_version"]
        again = c.post(f"{API}/whatif/simulate", json={"levers": body["levers"]}).json()
        assert again["data_version"] != first["data_version"]
        # identical data, identical numbers: the seed uses the content hash, not the file time
        assert again["seed"] == first["result"]["seed"]


def test_a_missing_file_is_a_503_that_recovers(api_cfg: Settings, tmp_path: Path) -> None:
    live = tmp_path / "gold" / "analytic.duckdb"
    cfg = api_cfg.model_copy(update={"analytic_db": live, "app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as c:
        r = c.get(f"{API}/decomposition")
        assert r.status_code == 503 and r.json()["code"] == "data_unavailable"
        assert r.headers["Retry-After"]
        live.parent.mkdir()
        shutil.copy(api_cfg.analytic_db, live)
        assert c.get(f"{API}/decomposition").status_code == 200


def test_the_api_package_never_asks_for_a_writable_connection() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "kpitree" / "api"
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.py"))
    assert "read_only=False" not in text and "duckdb.connect" not in text
    assert text.count("read_only=True") >= 1
