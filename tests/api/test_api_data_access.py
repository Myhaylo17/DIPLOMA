"""The API never writes the analytic file and never holds it between requests (ADR-0008/0014)."""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.api.context import file_version, open_readonly
from kpitree.common.db import connect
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
    assert c.get(f"{API}/lineage/blast-radius", params={"rules": ["R03"]}).status_code == 200
    assert c.get(f"{API}/decomposition/concentration").status_code == 200
    assert c.get(f"{API}/whatif/backtest").status_code == 200
    axes = {"x": {"lever": "price", "key": "ECON"}, "y": {"lever": "demand", "key": "ECON"}}
    assert c.post(f"{API}/whatif/surface", json=axes).status_code == 200
    sim = c.post(f"{API}/whatif/simulate", json={"levers": {"price": {"*": 0.05}}})
    assert sim.status_code == 200
    saved = c.post(f"{API}/whatif/scenarios", json={"name": "x", "levers": {}})
    assert saved.status_code == 201
    one = f"{API}/whatif/scenarios/{saved.json()['id']}"
    assert c.patch(one, json={"name": "y"}).status_code == 200
    assert c.delete(one).status_code == 204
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
        before = c.get(f"{API}/health").json()
        _all_endpoints(c)
        assert c.get(f"{API}/decomposition", params={"metric_id": "nope"}).status_code == 422
        assert c.get(f"{API}/lineage/explain/garbage").status_code == 422
        os.replace(nxt, live)  # fails with PermissionError on Windows if a reader holds the file
        h = c.get(f"{API}/health").json()
        # The same content under a new file time is the same version (ADR-0017, amended).
        assert h["status"] == "ok" and h["data_version"] == before["data_version"]


def _publish(source: Path, live: Path, *, content: str | None = None) -> None:
    """Replace ``live`` like the ETL does; ``content`` stands for other data."""
    nxt = live.with_name("analytic.next.duckdb")
    shutil.copy(source, nxt)
    if content is not None:
        con = connect(nxt)
        con.execute("UPDATE etl_meta SET value = $v WHERE key = 'content_hash'", {"v": content})
        con.close()
    os.utime(nxt, ns=(1, 1_700_000_000_000_000_000 + len(content or "")))
    os.replace(nxt, live)


def test_only_new_content_changes_the_version_and_marks_scenarios_stale(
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
        _publish(api_cfg.analytic_db, live)
        listed = c.get(f"{API}/whatif/scenarios").json()["scenarios"]
        assert listed[0]["stale"] is False
        again = c.post(f"{API}/whatif/simulate", json={"levers": body["levers"]}).json()
        # identical data, identical numbers under an identical version
        assert again["data_version"] == first["data_version"]
        assert again["seed"] == first["result"]["seed"]

        _publish(api_cfg.analytic_db, live, content="f" * 64)
        listed = c.get(f"{API}/whatif/scenarios").json()["scenarios"]
        assert listed[0]["stale"] is True and listed[0]["data_version"] == first["data_version"]
        other = c.post(f"{API}/whatif/simulate", json={"levers": body["levers"]}).json()
        assert other["data_version"] == "f" * 16
        assert other["seed"] != first["result"]["seed"]


def test_a_scenario_saved_under_the_file_version_stays_current_until_the_file_changes(
    api_cfg: Settings, tmp_path: Path
) -> None:
    """Before the amendment of ADR-0017 scenarios stored the time and size of the file."""
    live = tmp_path / "gold" / "analytic.duckdb"
    live.parent.mkdir()
    shutil.copy(api_cfg.analytic_db, live)
    cfg = api_cfg.model_copy(
        update={"analytic_db": live, "app_state_db": tmp_path / "state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        c.post(f"{API}/whatif/scenarios", json={"name": "A", "levers": {}})
        with closing(sqlite3.connect(cfg.app_state_db)) as con, con:
            con.execute("UPDATE scenarios SET data_version = ?", (file_version(live),))
        assert c.get(f"{API}/whatif/scenarios").json()["scenarios"][0]["stale"] is False
        _publish(api_cfg.analytic_db, live, content="f" * 64)
        assert c.get(f"{API}/whatif/scenarios").json()["scenarios"][0]["stale"] is True


def test_a_database_without_a_content_hash_falls_back_to_the_file_version(
    api_cfg: Settings, tmp_path: Path
) -> None:
    live = tmp_path / "analytic.duckdb"
    shutil.copy(api_cfg.analytic_db, live)
    con = connect(live)
    con.execute("DELETE FROM etl_meta WHERE key = 'content_hash'")
    con.close()
    cfg = api_cfg.model_copy(update={"analytic_db": live, "app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as c:
        assert c.get(f"{API}/health").json()["data_version"] == file_version(live)
        assert c.get(f"{API}/decomposition").json()["data_version"] == file_version(live)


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


def test_an_unusable_work_directory_is_a_503_and_not_a_500(
    api_cfg: Settings, tmp_path: Path
) -> None:
    """Audit A7-02: the directory is made on every connection, also on a read-only disk."""
    blocker = tmp_path / "a_file"
    blocker.write_text("not a directory", encoding="utf-8")
    broken = api_cfg.model_copy(update={"duckdb_temp_dir": blocker / "tmp"})
    with TestClient(create_app(broken)) as c:
        r = c.get(f"{API}/overview")
        assert r.status_code == 503 and r.json()["code"] == "data_unavailable"
        assert "KPITREE_DUCKDB_TEMP_DIR" in r.json()["message"]
        health = c.get(f"{API}/health")
        assert health.status_code == 200 and health.json()["status"] == "no_data"
