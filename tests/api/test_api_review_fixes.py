"""Regressions of the Phase 5 review: each test fails on the code the reviewer examined."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api import context
from kpitree.api.app import create_app
from kpitree.api.routes.overview import _headline_text
from kpitree.common.settings import Settings
from kpitree.metrics.models import Catalog
from kpitree.metrics.overview import TopDrop


def _results(tmp: Path) -> Path:
    tmp.mkdir(exist_ok=True)
    (tmp / "e3_methods.json").write_text(
        json.dumps(
            {
                "methods": {
                    m: {
                        "relative_residual": {"max": 1e-15 * (i + 1)},
                        "microseconds_per_call": {"median": 10.0 * (i + 1)},
                    }
                    for i, m in enumerate(("lmdi", "shapley"))
                }
            }
        ),
        encoding="utf-8",
    )
    for name, est in (("whatif_S-1-x", -0.8), ("whatif_S-2-x", -1.3)):
        (tmp / f"{name}.json").write_text(
            json.dumps({"covered": 4, "elasticity": [{"class": "SUV", "estimate": est}]}),
            encoding="utf-8",
        )
    # malformed files are skipped, not fatal
    (tmp / "e1_events_bad.json").write_text(
        json.dumps({"events": [{"event": "G1"}]}), encoding="utf-8"
    )
    (tmp / "whatif_bad name.json").write_text("{}", encoding="utf-8")
    return tmp


def test_benchmark_explain_returns_the_value_of_its_own_run(
    api_cfg: Settings, tmp_path: Path
) -> None:
    cfg = api_cfg.model_copy(update={"results_dir": _results(tmp_path / "r")})
    with TestClient(create_app(cfg)) as c:
        body = c.get(f"{API}/benchmarks").json()
        checked = 0
        for exp in body["experiments"]:
            for run in exp["runs"]:
                for h in run["headlines"]:
                    e = c.get(f"{API}/lineage/explain/{h['value']['explain_key']}").json()
                    assert e["value"] == h["value"]["value"], h["value"]["explain_key"]
                    checked += 1
        assert checked == 4 + 2 * 2  # E3: 2 methods x 2 headlines; two What-If files x 2
        r = c.get(f"{API}/lineage/explain/bench:e=whatif:r=whatif_S-1-x:n=h.9")
        assert r.status_code == 404 and r.json()["code"] == "unknown_node"
        e1 = next(e for e in body["experiments"] if e["id"] == "e1")
        assert all(run["headlines"] == [] for run in e1["runs"])  # the malformed file is skipped


def test_compare_timing_is_not_a_num_and_everything_else_roundtrips(client: TestClient) -> None:
    body = client.get(f"{API}/decomposition/compare", params={"metric_id": "profit"}).json()
    assert all(isinstance(m["elapsed_us"], float) for m in body["methods"])
    for m in body["methods"]:
        for num in (m["residual"], m["order_spread"], m["entry_exit"], *m["effects"].values()):
            e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
            assert e["value"] == pytest.approx(num["value"], abs=1e-9)


def test_oversized_filters_and_offsets_are_422_not_500(client: TestClient) -> None:
    big = json.dumps({"class": ["x" * 3000]})
    for path in ("decomposition", "decomposition/compare", "overview", "audit/pit"):
        r = client.get(f"{API}/{path}", params={"filters": big})
        assert r.status_code == 422 and r.json()["code"] == "invalid_request", path
    r = client.get(f"{API}/quality/quarantine", params={"offset": 99999999999999999999})
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    r = client.get(f"{API}/quality/quarantine", params={"batch_id": "B9999"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


def test_a_500_still_carries_the_cors_headers_and_the_trace_id(api_cfg: Settings) -> None:
    app: FastAPI = create_app(api_cfg)

    @app.get("/boom")
    def boom() -> None:
        raise ValueError("secret detail /tmp/x.sql")

    origin = api_cfg.cors_origin_list[0]
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/boom", headers={"Origin": origin})
        assert r.status_code == 500 and r.json()["code"] == "internal_error"
        assert r.headers["access-control-allow-origin"] == origin
        assert r.headers["x-trace-id"] == r.json()["trace_id"]
        assert "secret" not in r.text and ".sql" not in r.text
        other = c.get("/boom", headers={"Origin": "http://evil.example"})
        assert "access-control-allow-origin" not in other.headers


def test_headline_text_when_the_base_is_zero_or_a_segment_left(catalog: Catalog) -> None:
    up = SimpleNamespace(
        metric="profit",
        headline_pct=None,
        headline_change=5.0,
        top_drop=None,
        dimensions=("class", "branch"),
    )
    text = _headline_text(catalog, up, "up")  # type: ignore[arg-type]
    assert "did not change" not in text and "rose" in text
    left = SimpleNamespace(
        metric="profit",
        headline_pct=-0.1,
        headline_change=-9.0,
        dimensions=("class", "branch"),
        top_drop=TopDrop(("SUV", "BR01"), -9.0, "entry_exit", -9.0),
    )
    text = _headline_text(catalog, left, "down")  # type: ignore[arg-type]
    assert "mostly Entry/Exit (-9)" in text


def test_the_seed_is_a_string_so_a_browser_does_not_round_it(client: TestClient) -> None:
    out: Any = client.post(f"{API}/whatif/simulate", json={"levers": {"price": {"*": 0.02}}}).json()
    assert isinstance(out["seed"], str) and int(out["seed"]) > 0


def test_the_version_is_read_before_the_file_is_opened_and_checked_after(
    api_cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = context.file_version
    calls: list[str] = []

    def flaky(path: Path) -> str:
        v = real(path)
        calls.append(v)
        return v + ("-changed" if len(calls) == 3 else "")  # changed during the first open

    opened: list[int] = []
    real_open = context.open_readonly
    monkeypatch.setattr(context, "file_version", flaky)
    monkeypatch.setattr(
        context,
        "open_readonly",
        lambda s, p: (opened.append(1), real_open(s, p))[1],
    )
    state = create_app(api_cfg).state.kpitree
    with context.open_ctx(state, None, None) as ctx:
        assert ctx.file_version == real(api_cfg.analytic_db)
    assert len(opened) == 2  # reopened once after the version changed
