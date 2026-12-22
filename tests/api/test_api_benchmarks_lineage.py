"""``/benchmarks`` against a results directory, and ``/lineage``."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings


def _client(cfg: Settings, results: Path) -> TestClient:
    return TestClient(create_app(cfg.model_copy(update={"results_dir": results})))


def test_stored_results_are_read_and_missing_ones_are_not_run(
    api_cfg: Settings, tmp_path: Path
) -> None:
    (tmp_path / "e3_methods.json").write_text(
        json.dumps(
            {
                "experiment": "E3",
                "data": "Synthetic (random scenarios)",
                "run_at": "2026-01-01T00:00:00+00:00",
                "methods": {
                    "lmdi": {
                        "relative_residual": {"max": 1.5e-15},
                        "microseconds_per_call": {"median": 51.2},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    with _client(api_cfg, tmp_path) as c:
        body = c.get(f"{API}/benchmarks").json()
        by = {e["id"]: e for e in body["experiments"]}
        assert by["e3"]["status"] == "available" and by["e1"]["status"] == "not_run"
        assert by["e2"]["status"] == by["e4"]["status"] == "not_run"
        assert [e["id"] for e in body["experiments"]][:3] == ["e1", "e2", "e3"]
        head = by["e3"]["runs"][0]["headlines"]
        assert head[0]["value"]["value"] == 1.5e-15 and head[0]["path"].endswith("max")
        e = c.get(f"{API}/lineage/explain/{head[1]['value']['explain_key']}").json()
        assert e["value"] == 51.2 and "e3_methods.json" in e["formula"] and e["queries"] == []


def test_no_results_directory_means_everything_is_not_run(
    api_cfg: Settings, tmp_path: Path
) -> None:
    with _client(api_cfg, tmp_path / "missing") as c:
        body = c.get(f"{API}/benchmarks").json()
    assert {e["status"] for e in body["experiments"]} == {"not_run"}


def test_the_shipped_results_are_listed(client: TestClient) -> None:
    body = client.get(f"{API}/benchmarks").json()
    by = {e["id"]: e for e in body["experiments"]}
    if by["e3"]["runs"]:  # present in a checkout with experiments/results
        for h in by["e3"]["runs"][0]["headlines"]:
            assert h["value"]["explain_key"].startswith("bench:e=e3:")


def test_lineage_graph_and_impact(client: TestClient) -> None:
    g = client.get(f"{API}/lineage").json()
    ids = {n["id"] for n in g["nodes"]}
    assert {"raw.bookings", "dq_gate", "gold_kpi_agg", "metric.profit"} <= ids
    assert g["layers"][0] == "raw" and g["impacted"] == []
    imp = client.get(f"{API}/lineage", params={"impact": "quarantine_records"}).json()
    assert imp["impacted"] == ["dq_batch_summary"] and "dq_gate" in imp["upstream"]
    r = client.get(f"{API}/lineage", params={"impact": "nope"})
    assert r.status_code == 404 and r.json()["code"] == "unknown_node"


def test_explain_of_a_missing_benchmark_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/lineage/explain/bench:e=e3:r=nothing:n=h.0")
    assert r.status_code == 404
