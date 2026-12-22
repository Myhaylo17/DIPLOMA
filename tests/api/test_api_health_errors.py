"""Skeleton of the API: health, error model, trace id, profiles, missing data."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api.conftest import API, api_settings
from kpitree.api.app import create_app
from kpitree.common.settings import Settings


def test_health_reports_data_version_and_meta(client: TestClient) -> None:
    r = client.get(f"{API}/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["profile"] == "car_rental"
    assert body["data_label"] == "Synthetic (calibrated)"
    assert body["data_version"] and body["data"]["run_id"].startswith("T-1-")
    assert "X-Trace-Id" in r.headers


def test_unknown_route_uses_the_error_model(client: TestClient) -> None:
    r = client.get(f"{API}/nope")
    body = r.json()
    assert r.status_code == 404 and body["code"] == "not_found"
    assert body["trace_id"] == r.headers["X-Trace-Id"]


def test_unknown_profile_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/health", params={"profile": "nope"})
    assert r.status_code == 404 and r.json()["code"] == "unknown_profile"


def test_health_without_published_data(api_cfg: Settings, tmp_path: Path) -> None:
    cfg = api_settings(api_cfg).model_copy(update={"analytic_db": tmp_path / "missing.duckdb"})
    with TestClient(create_app(cfg)) as c:
        body = c.get(f"{API}/health").json()
    assert body["status"] == "no_data" and body["data_version"] is None


def test_meta_schema_describes_the_profile(client: TestClient) -> None:
    body = client.get(f"{API}/meta/schema").json()
    assert body["profile"]["id"] == "car_rental" and body["segment_by"] == ["class", "branch"]
    dims = {d["id"]: d for d in body["dimensions"]}
    assert "SUV" in dims["class"]["values"] and dims["class"]["label"] == "Class"
    nodes = {n["id"]: n for n in body["tree"]}
    assert nodes["profit"]["parent"] is None
    assert nodes["revenue"]["parent"] == "profit" and nodes["fixed_costs"]["sign"] == -1
    assert nodes["revenue.price"]["parent"] == "revenue"
    assert {k["id"] for k in body["kpis"]} == {"revenue", "profit", "utilization", "margin"}
    assert body["whatif"]["levers"][0]["id"] == "price" and body["capabilities"]["whatif"]
    assert body["data_span"]["first_month"] <= body["data_span"]["last_month"]
    assert [z["id"] for z in body["zero_modes"]] == ["entry_exit", "delta"]
