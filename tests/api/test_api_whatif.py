"""What-If simulation, scenarios and their explain keys on tier-T data."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.routes.whatif import WhatIfResponse, whatif_formula
from kpitree.api.scenarios import ScenarioStore
from kpitree.metrics.models import Catalog

BODY = {"levers": {"price": {"*": 0.04}, "costs": {"*": 0.02}}, "use_elasticity": True}


def _post(client: TestClient, body: dict[str, Any] | None = None) -> Any:
    r = client.post(f"{API}/whatif/simulate", json=BODY if body is None else body)
    assert r.status_code == 200, r.text
    return r.json()


def test_simulate_returns_intervals_fan_tornado(client: TestClient) -> None:
    out = _post(client)
    assert out["n_draws"] == 1000 and out["u_cap"]["value"] == pytest.approx(0.92)
    for name in ("revenue", "profit"):
        o = out[name]
        q = {k: v["value"] for k, v in o["quantiles"].items()}
        assert list(q) == sorted(q, key=float)
        assert q["0.025"] <= q["0.25"] <= q["0.5"] <= q["0.75"] <= q["0.975"]
        assert 0.0 <= o["probability_positive"]["value"] <= 1.0
        assert {i["coverage"] for i in o["intervals"]} == {0.5, 0.9, 0.95}
        assert o["median"]["value"] == pytest.approx(q["0.5"])
    assert len(out["fan_revenue"]) == len(out["horizon"]) == 12
    assert out["tornado"][0]["rank"] == 1
    assert {e["group"] for e in out["elasticity"]} >= {"SUV"}
    assert out["profit"] is not None and out["fan_profit"] is not None


def test_same_levers_same_numbers_other_levers_other_seed(client: TestClient) -> None:
    a, b = _post(client), _post(client)
    assert a == b
    c = _post(client, {"levers": {"price": {"*": 0.041}}})
    assert c["seed"] != a["seed"]


def test_zero_levers_change_nothing(client: TestClient) -> None:
    out = _post(client, {"levers": {}})
    assert out["revenue"]["point"]["value"] == pytest.approx(0.0, abs=1e-6)
    assert out["revenue"]["probability_positive"]["value"] == 0.0


def test_a_certain_change_is_marked_as_such(client: TestClient) -> None:
    """Audit PR-1: a larger fleet moves only a fixed cost here, the same in every draw."""
    fleet = _post(client, {"levers": {"fleet": {"*": 0.01}}})
    ends = fleet["profit"]["intervals"][2]
    assert ends["low"]["value"] == pytest.approx(ends["high"]["value"])
    assert fleet["profit"]["probability_positive"]["value"] == 0.0
    assert (fleet["revenue"]["uncertain"], fleet["profit"]["uncertain"]) == (False, False)
    # The cost of a cost lever depends on the simulated volume, the revenue does not.
    costs = _post(client, {"levers": {"costs": {"*": 0.02}}})
    assert (costs["revenue"]["uncertain"], costs["profit"]["uncertain"]) == (False, True)
    price = _post(client)
    assert price["revenue"]["uncertain"] and price["profit"]["uncertain"]
    assert not _post(client, {"levers": {}})["profit"]["uncertain"]


def test_a_result_saved_before_the_mark_gets_it(client: TestClient) -> None:
    for levers, uncertain in (({"fleet": {"*": 0.01}}, False), ({"price": {"*": 0.04}}, True)):
        old = _post(client, {"levers": levers})
        del old["profit"]["uncertain"], old["revenue"]["uncertain"]
        assert WhatIfResponse.model_validate(old).model_dump()["profit"]["uncertain"] == uncertain


def test_bad_levers_are_422(client: TestClient) -> None:
    for body, code in [
        ({"levers": {"nope": {"*": 0.1}}}, "invalid_request"),
        ({"levers": {"price": {"*": 5.0}}}, "invalid_request"),
        ({"levers": {"price": {"*": "x"}}}, "validation_error"),
        ({"levers": {"price": {"*": 0.1}}, "filters": {"class": []}}, "invalid_request"),
    ]:
        r = client.post(f"{API}/whatif/simulate", json=body)
        assert r.status_code == 422 and r.json()["code"] == code, (body, r.text)


def test_explain_whatif_numbers(client: TestClient) -> None:
    out = _post(client)
    for num in (
        out["revenue"]["median"],
        out["profit"]["probability_positive"],
        out["fan_revenue"][3]["change"]["0.5"],
        out["tornado"][0]["revenue_high"],
        out["elasticity"][0]["estimate"],
    ):
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]), num["explain_key"]
        assert "SHA-256" in e["formula"] and e["queries"]
        assert e["lineage"][0]["layer"] == "raw"


def test_the_explained_formula_is_the_one_computed(client: TestClient, catalog: Catalog) -> None:
    # Audit M7: the text said "max(u_cap * A, history)", which ignores the fleet lever.
    w = catalog.profile.whatif
    assert w is not None
    out = _post(client, {"levers": {"fleet": {"*": -0.3}}})
    key = out["revenue"]["point"]["explain_key"]
    formula = client.get(f"{API}/lineage/explain/{key}").json()["formula"]
    assert "min(demand, max(u_cap, rented0 / A0) · A)" in formula
    assert "A = A0 · (1 + capacity lever)" in formula
    assert f"{w.n_draws:,} draws" in formula
    fewer = whatif_formula(w.model_copy(update={"n_draws": 250}), capped=False)
    assert "250 draws" in fewer and "u_cap" not in fewer and "rented = demand" in fewer


def test_scenarios_save_list_and_duplicate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.get(f"{API}/whatif/scenarios").json() == {"scenarios": []}
    r = client.post(f"{API}/whatif/scenarios", json={**BODY, "name": "  Price +4 %  "})
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["name"] == "Price +4 %" and saved["stale"] is False
    assert (
        saved["result"]["revenue"]["median"]["value"] == _post(client)["revenue"]["median"]["value"]
    )
    dup = client.post(f"{API}/whatif/scenarios", json={**BODY, "name": "Price +4 %"})
    assert dup.status_code == 409 and dup.json()["code"] == "scenario_name_exists"
    with monkeypatch.context() as patch:  # a taken name costs no simulation
        patch.setattr("kpitree.api.routes.scenarios.run_whatif", None)
        again = client.post(f"{API}/whatif/scenarios", json={**BODY, "name": "Price +4 %"})
        assert again.status_code == 409
    with monkeypatch.context() as patch:  # two at once: the unique key decides
        patch.setattr(ScenarioStore, "exists", lambda *_: False)
        race = client.post(f"{API}/whatif/scenarios", json={**BODY, "name": "Price +4 %"})
        assert race.status_code == 409 and race.json()["code"] == "scenario_name_exists"
    client.post(f"{API}/whatif/scenarios", json={"levers": {}, "name": "Baseline"})
    names = [s["name"] for s in client.get(f"{API}/whatif/scenarios").json()["scenarios"]]
    assert names == ["Price +4 %", "Baseline"]
    assert client.post(f"{API}/whatif/scenarios", json={**BODY, "name": " "}).status_code == 422


def test_scenarios_survive_a_restart_and_go_stale_with_new_data(
    client: TestClient, api_cfg: Any, tmp_path: Any
) -> None:
    from kpitree.api.app import create_app

    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as first:
        first.post(f"{API}/whatif/scenarios", json={**BODY, "name": "A"})
    with TestClient(create_app(cfg)) as second:
        listed = second.get(f"{API}/whatif/scenarios").json()["scenarios"]
        assert [s["name"] for s in listed] == ["A"] and listed[0]["stale"] is False
        assert json.loads(json.dumps(listed[0]["levers"])) == BODY["levers"]
    import sqlite3

    with sqlite3.connect(cfg.app_state_db) as con:
        con.execute("UPDATE scenarios SET data_version = 'old'")
    with TestClient(create_app(cfg)) as third:
        assert third.get(f"{API}/whatif/scenarios").json()["scenarios"][0]["stale"] is True


def test_robustness_gives_no_amount_where_the_reaction_is_not_measured(client: TestClient) -> None:
    body = _post(client, {"levers": {"price": {"*": 0.1}}})
    intervals = {e["group"]: e for e in body["elasticity"]}
    assert {r["group"] for r in body["robustness"]} == set(intervals)
    for r in body["robustness"]:
        e = intervals[r["group"]]
        has_zero = e["ci95_low"]["value"] <= 0 <= e["ci95_high"]["value"]
        assert (r["verdict"] == "unmeasured") == has_zero == (r["effect"] is None)
        assert not has_zero or r["margin_se"] is None
        assert r["output"] == "profit"
    assert "unmeasured" in {r["verdict"] for r in body["robustness"]}
    note = client.get(
        f"{API}/lineage/explain/{body['robustness'][0]['break_even'][0]['explain_key']}"
    ).json()
    assert "ln(1 + p)" in note["formula"] and any("not bias" in n for n in note["notes"])


def test_a_result_saved_before_robustness_is_still_readable(api_cfg: Any, tmp_path: Any) -> None:
    import sqlite3
    from contextlib import closing

    from kpitree.api.app import create_app

    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as c:
        c.post(f"{API}/whatif/scenarios", json={**BODY, "name": "A"})
        with closing(sqlite3.connect(cfg.app_state_db)) as con, con:
            old = json.loads(con.execute("SELECT results_json FROM scenarios").fetchone()[0])
            del old["robustness"]
            con.execute("UPDATE scenarios SET results_json = ?", (json.dumps(old),))
        saved = c.get(f"{API}/whatif/scenarios").json()["scenarios"][0]
        assert saved["result"] is not None and saved["result"]["robustness"] == []


def test_unmeasured_names_the_groups_without_a_measured_reaction(client: TestClient) -> None:
    body = _post(client, {"levers": {"price": {"*": 0.1}}})
    silent = [r["group"] for r in body["robustness"] if r["verdict"] == "unmeasured"]
    assert silent and body["unmeasured"]["groups"] == silent
    assert isinstance(body["unmeasured"]["leading"], bool)
    for body in (
        _post(client, {"levers": {"price": {"*": 0.1}}, "use_elasticity": False}),
        _post(client, {"levers": {"fleet": {"*": 0.1}}}),
        _post(client, {"levers": {}}),
    ):
        assert body["unmeasured"] is None


def test_a_result_saved_before_unmeasured_is_still_readable_and_listed(
    api_cfg: Any, tmp_path: Any
) -> None:
    import sqlite3
    from contextlib import closing

    from kpitree.api.app import create_app

    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as c:
        c.post(f"{API}/whatif/scenarios", json={**BODY, "name": "A"})
        with closing(sqlite3.connect(cfg.app_state_db)) as con, con:
            old = json.loads(con.execute("SELECT results_json FROM scenarios").fetchone()[0])
            assert old["unmeasured"] is not None
            del old["unmeasured"]
            con.execute("UPDATE scenarios SET results_json = ?", (json.dumps(old),))
        listed = c.get(f"{API}/whatif/scenarios").json()["scenarios"]
        assert [s["name"] for s in listed] == ["A"]
        assert listed[0]["result"] is not None and listed[0]["result"]["unmeasured"] is None
        assert listed[0]["result"]["robustness"] != []


def test_the_tornado_marks_price_bars_without_a_measured_reaction(client: TestClient) -> None:
    body = _post(client, {"levers": {}})
    silent = {
        e["group"]
        for e in body["elasticity"]
        if e["ci95_low"]["value"] <= 0 <= e["ci95_high"]["value"]
    }
    assert silent
    for bar in body["tornado"]:  # both fields are in every answer
        assert bar["unmeasured"] is (bar["lever"] == "price" and bar["key"] in silent)
        assert (bar["notice"] is not None) == bar["unmeasured"]
        assert not bar["unmeasured"] or bar["key"] in bar["notice"]
    off = _post(client, {"levers": {}, "use_elasticity": False})
    assert {(b["unmeasured"], b["notice"]) for b in off["tornado"]} == {(False, None)}


def test_a_result_saved_before_the_tornado_marks_is_still_readable(
    api_cfg: Any, tmp_path: Any
) -> None:
    import sqlite3
    from contextlib import closing

    from kpitree.api.app import create_app

    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    with TestClient(create_app(cfg)) as c:
        new = c.post(f"{API}/whatif/scenarios", json={**BODY, "name": "A"}).json()["result"]
        assert any(b["unmeasured"] for b in new["tornado"])
        with closing(sqlite3.connect(cfg.app_state_db)) as con, con:
            old = json.loads(con.execute("SELECT results_json FROM scenarios").fetchone()[0])
            for bar in old["tornado"]:
                del bar["unmeasured"], bar["notice"]
            con.execute("UPDATE scenarios SET results_json = ?", (json.dumps(old),))
        saved = c.get(f"{API}/whatif/scenarios").json()["scenarios"][0]["result"]
    assert saved is not None
    assert {(b["unmeasured"], b["notice"]) for b in saved["tornado"]} == {(False, None)}
    marks = {"unmeasured": False, "notice": None}
    assert saved["tornado"] == [b | marks for b in new["tornado"]]


def _codes(client: TestClient, levers: dict[str, Any]) -> set[str]:
    return {n["code"] for n in _post(client, {"levers": levers})["notices"]}


def test_levers_that_nothing_checks_are_named(client: TestClient) -> None:
    """Audit A1-03: a smaller fleet looked like free profit without a word."""
    assert {"no_observed_range", "capacity_keeps_demand"} <= _codes(client, {"fleet": {"*": -0.3}})
    demand = _codes(client, {"demand": {"*": 0.1}})
    assert "no_observed_range" in demand and "capacity_keeps_demand" not in demand
    for quiet in ({}, {"price": {"SUV": 0.05}}, {"fleet": {"*": 0.0}}):
        assert not {"no_observed_range", "capacity_keeps_demand"} & _codes(client, quiet)
