"""What the API computes once per data version (ADR-0024): fits and the slow query of the blast
radius are counted per request and per Explain; answers do not depend on what is stored."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import kpitree.api.routes.blast as blast_route
import kpitree.metrics.whatif as whatif
from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common import db
from kpitree.common.settings import Settings

BACKTEST = f"{API}/whatif/backtest"
BLAST = f"{API}/lineage/blast-radius"
OTHER = {"horizon_from": "2023-04-01", "horizon_to": "2023-05-01"}  # ends before the data do


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Number of fits and of blast queries so far."""
    counts = {"fit": 0, "blast": 0}
    fit, impacts = whatif.fit_model, blast_route.rule_impacts

    def counted_fit(*args: Any, **kwargs: Any) -> Any:
        counts["fit"] += 1
        return fit(*args, **kwargs)

    def counted_impacts(*args: Any, **kwargs: Any) -> Any:
        counts["blast"] += 1
        return impacts(*args, **kwargs)

    monkeypatch.setattr(whatif, "fit_model", counted_fit)
    monkeypatch.setattr(blast_route, "rule_impacts", counted_impacts)
    return counts


def _get(client: TestClient, url: str, **params: Any) -> Any:
    r = client.get(url, params=params)
    assert r.status_code == 200, r.text
    return r


def _explain(client: TestClient, key: str) -> None:
    r = client.get(f"{API}/lineage/explain/{key}")
    assert r.status_code == 200, r.text


def test_a_backtest_fits_two_models_once(client: TestClient, work: dict[str, int]) -> None:
    first = _get(client, BACKTEST)
    assert work["fit"] == 2
    assert _get(client, BACKTEST).text == first.text
    _get(client, BACKTEST, filters='{"class": ["ECON"]}')  # the fits ignore the filters
    _explain(client, first.json()["result"]["revenue"]["predicted"]["explain_key"])
    assert work["fit"] == 2
    # the hindsight fit of a horizon that ends with the data is the model of the simulator
    assert client.post(f"{API}/whatif/simulate", json={}).status_code == 200
    assert work["fit"] == 2


def test_another_horizon_needs_its_own_fits(client: TestClient, work: dict[str, int]) -> None:
    _get(client, BACKTEST)
    _get(client, BACKTEST, **OTHER)
    # its hindsight ends where the training of the default horizon ends: only one fit is new
    assert work["fit"] == 3
    _get(client, BACKTEST, **OTHER)
    assert work["fit"] == 3


def test_the_blast_query_runs_once_for_every_selection(
    client: TestClient, work: dict[str, int]
) -> None:
    first = _get(client, BLAST, rules=["R01", "R03"])
    assert _get(client, BLAST, rules=["R01", "R03"]).text == first.text
    _get(client, BLAST)
    _get(client, BLAST, rules=["R05"])
    _explain(client, first.json()["blast"]["totals"]["rows"]["explain_key"])
    assert work["blast"] == 1


def test_parallel_requests_give_the_answer_of_a_single_one(
    client: TestClient, api_cfg: Settings, tmp_path: Path, work: dict[str, int]
) -> None:
    alone = create_app(api_cfg.model_copy(update={"app_state_db": tmp_path / "alone.sqlite"}))
    with TestClient(alone) as single:
        expected = [_get(single, BACKTEST).text, _get(single, BLAST, rules=["R01"]).text]
    work.update(fit=0, blast=0)

    def ask(i: int) -> bool:
        url, params = [(BACKTEST, {}), (BLAST, {"rules": ["R01"]})][i % 2]
        return bool(_get(client, url, **params).text == expected[i % 2])

    with ThreadPoolExecutor(6) as pool:
        assert all(pool.map(ask, range(12)))
    assert work == {"fit": 2, "blast": 1}


@pytest.fixture
def republished(api_cfg: Settings, tmp_path: Path) -> Iterator[tuple[TestClient, Settings]]:
    """A client on its own copy of the database, which the test may replace."""
    live = tmp_path / "analytic.duckdb"
    shutil.copyfile(api_cfg.analytic_db, live)
    cfg = api_cfg.model_copy(
        update={"analytic_db": live, "app_state_db": tmp_path / "state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        yield c, cfg


def test_new_data_are_computed_again(
    republished: tuple[TestClient, Settings], work: dict[str, int]
) -> None:
    client, cfg = republished
    before = _get(client, BACKTEST).json(), _get(client, BLAST, rules=["R01"]).json()
    con = db.connect(cfg.analytic_db, settings=cfg)
    try:
        con.execute("UPDATE gold_kpi_agg SET revenue = revenue * 2")
        con.execute(
            "DELETE FROM quarantine_records WHERE rule_code = 'R01' AND extract_seq = "
            "(SELECT min(extract_seq) FROM quarantine_records WHERE rule_code = 'R01')"
        )
        con.execute("UPDATE etl_meta SET value = repeat('a', 64) WHERE key = 'content_hash'")
    finally:
        con.close()
    after = _get(client, BACKTEST).json(), _get(client, BLAST, rules=["R01"]).json()
    assert work == {"fit": 4, "blast": 2}
    assert after[0]["data_version"] != before[0]["data_version"]
    revenue = [b["result"]["revenue"]["actual"]["value"] for b in (before[0], after[0])]
    assert revenue[1] == pytest.approx(2 * revenue[0])
    rows = [b["blast"]["totals"]["rows"]["value"] for b in (before[1], after[1])]
    assert rows[1] < rows[0]
