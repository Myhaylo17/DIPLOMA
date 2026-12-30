"""Skeleton of the API: health, error model, trace id, profiles, missing data."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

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
    assert body["data_span"]["left_out_months"] == []
    assert [z["id"] for z in body["zero_modes"]] == ["entry_exit", "delta"]
    assert all(z["description"] for z in body["zero_modes"])


def test_value_labels_name_values_without_replacing_them(client: TestClient) -> None:
    dims = {d["id"]: d for d in client.get(f"{API}/meta/schema").json()["dimensions"]}
    branch = dims["branch"]
    # Only values of the data are named; the ids stay what filters and links use.
    assert set(branch["value_labels"]) == set(branch["values"])
    assert "BR01" in branch["values"] and branch["value_labels"]["BR01"] == "Kyiv"
    assert dims["class"]["value_labels"] == {}
    flt = json.dumps({"branch": ["BR01"]})
    body = client.get(f"{API}/decomposition", params={"filters": flt}).json()
    assert {s["key"]["branch"] for s in body["segments"]} == {"BR01"}
    key = quote(body["segments"][0]["change"]["explain_key"], safe="")
    explained = client.get(f"{API}/lineage/explain/{key}").json()
    assert "Branch Kyiv (BR01)" in explained["title"]
