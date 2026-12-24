"""``/decomposition``, ``/decomposition/compare`` and Explain on tier-T data."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API


# Tier T covers 6 months; take the last two complete ones.
def _periods(client: TestClient) -> dict[str, str]:
    span = client.get(f"{API}/meta/schema").json()["data_span"]
    last = span["last_month"]
    y, m = int(last[:4]), int(last[5:7])
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    return {
        "base_from": f"{py:04d}-{pm:02d}-01",
        "base_to": last,
        "period_from": last,
        "period_to": span["months_end"],
    }


def _get(client: TestClient, path: str, **params: Any) -> Any:
    r = client.get(f"{API}{path}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("metric", ["revenue", "profit", "variable_costs", "fixed_costs"])
def test_waterfall_adds_up_with_zero_residual(client: TestClient, metric: str) -> None:
    body = _get(client, "/decomposition", metric_id=metric, **_periods(client))
    steps = sum(s["value"]["value"] for s in body["steps"])
    assert steps == pytest.approx(body["change"]["value"], abs=1e-6)
    assert abs(body["residual"]["value"]) < 1e-6
    assert body["change"]["value"] == pytest.approx(
        body["comparison_value"]["value"] - body["base_value"]["value"]
    )
    assert body["steps"][-1]["id"] == "entry_exit"


def test_defaults_to_the_last_complete_month_and_the_default_metric(client: TestClient) -> None:
    body = _get(client, "/decomposition")
    span = client.get(f"{API}/meta/schema").json()["data_span"]
    assert body["metric_id"] == "revenue" and body["comparison"]["start"] == span["last_month"]
    assert body["base"]["end"] == span["last_month"]


def test_segments_and_dimensions_add_up_to_the_totals(client: TestClient) -> None:
    body = _get(client, "/decomposition", metric_id="profit", **_periods(client))
    total = body["change"]["value"]
    assert sum(s["change"]["value"] for s in body["segments"]) == pytest.approx(total)
    for dim in body["by_dimension"]:
        assert sum(r["change"]["value"] for r in dim["rows"]) == pytest.approx(total)
    price = next(s for s in body["steps"] if s["id"] == "price")
    assert sum(
        r["effects"]["price"]["value"] for r in body["by_dimension"][0]["rows"]
    ) == pytest.approx(price["value"]["value"])


def test_tree_nodes_of_profit(client: TestClient) -> None:
    body = _get(client, "/decomposition", metric_id="profit", **_periods(client))
    nodes = {n["id"]: n for n in body["tree"]}
    assert nodes["profit"]["parent"] is None and nodes["profit"]["share_of_parent"] is None
    parts = sum(
        nodes[c]["contribution"]["value"] for c in ("revenue", "variable_costs", "fixed_costs")
    )
    assert parts == pytest.approx(nodes["profit"]["change"]["value"])
    assert nodes["variable_costs"]["contribution"]["value"] == pytest.approx(
        -nodes["variable_costs"]["change"]["value"]
    )
    assert nodes["revenue.price"]["base"] is None


def test_filters_and_zero_mode(client: TestClient) -> None:
    flt = json.dumps({"class": ["SUV"]})
    a = _get(client, "/decomposition", filters=flt, **_periods(client))
    assert {s["key"]["class"] for s in a["segments"]} == {"SUV"}
    b = _get(client, "/decomposition", zero_mode="delta", filters=flt, **_periods(client))
    assert b["zero_mode"] == "delta"
    assert abs(b["residual"]["value"]) < 1e-6


def test_request_errors_use_the_error_model(client: TestClient) -> None:
    p = _periods(client)
    for params, code in [
        ({"metric_id": "nope"}, "unknown_metric"),
        ({"filters": "[1]"}, "invalid_filters"),
        ({"filters": json.dumps({"colour": ["red"]})}, "invalid_request"),
        (
            {
                "base_from": "2020-01-01",
                "base_to": "2020-02-01",
                "period_from": p["period_from"],
                "period_to": p["period_to"],
            },
            "invalid_request",
        ),
        ({"base_from": "2025-01-01"}, "invalid_period"),
        ({"zero_mode": "x"}, "validation_error"),
    ]:
        r = client.get(f"{API}/decomposition", params=params)
        assert r.status_code == 422 and r.json()["code"] == code, (params, r.text)
        assert r.json()["trace_id"] == r.headers["X-Trace-Id"]


def test_compare_lists_every_method_with_its_residual(client: TestClient) -> None:
    body = _get(client, "/decomposition/compare", metric_id="revenue", **_periods(client))
    by = {m["method"]: m for m in body["methods"]}
    assert set(by) == {"lmdi", "lmdi_delta", "laspeyres", "paasche", "shapley", "sequential"}
    assert by["lmdi"]["relative_residual"]["value"] < 1e-12
    assert by["shapley"]["relative_residual"]["value"] < 1e-12
    assert by["laspeyres"]["permutations"] == 24
    assert by["sequential"]["order_spread"]["value"] > by["shapley"]["order_spread"]["value"]
    assert [f["id"] for f in body["factors"]] == ["capacity", "utilization", "demand_mix", "price"]
    lmdi = _get(client, "/decomposition", metric_id="revenue", **_periods(client))
    for step in lmdi["steps"][:-1]:
        assert by["lmdi"]["effects"][step["id"]]["value"] == pytest.approx(step["value"]["value"])


def test_explain_recomputes_the_number_it_is_given(client: TestClient) -> None:
    body = _get(client, "/decomposition", metric_id="profit", **_periods(client))
    keys = [
        body["change"]["explain_key"],
        body["steps"][0]["value"]["explain_key"],
        body["steps"][0]["share_of_change"]["explain_key"],
        body["tree"][1]["contribution"]["explain_key"],
        body["segments"][0]["effects"]["price"]["explain_key"],
        body["by_dimension"][0]["rows"][0]["base"]["explain_key"],
        body["residual"]["explain_key"],
    ]
    expected = [
        body["change"]["value"],
        body["steps"][0]["value"]["value"],
        body["steps"][0]["share_of_change"]["value"],
        body["tree"][1]["contribution"]["value"],
        body["segments"][0]["effects"]["price"]["value"],
        body["by_dimension"][0]["rows"][0]["base"]["value"],
        body["residual"]["value"],
    ]
    for key, want in zip(keys, expected, strict=True):
        e = _get(client, f"/lineage/explain/{key}")
        assert e["value"] == pytest.approx(want, abs=1e-9), key
        assert e["formula"] and e["queries"][1]["sql"].startswith("SELECT")
        assert "gold_kpi_agg" in {s["id"] for s in e["lineage"]} or "gold_kpi_daily" in {
            s["id"] for s in e["lineage"]
        }
        assert e["lineage"][0]["layer"] == "raw"


def test_explain_compare_and_bad_keys(client: TestClient) -> None:
    body = _get(client, "/decomposition/compare", metric_id="revenue", **_periods(client))
    num = body["methods"][4]["effects"]["price"]
    e = _get(client, f"/lineage/explain/{num['explain_key']}")
    assert e["value"] == pytest.approx(num["value"]) and "Shapley" in e["title"]
    for bad, status, code in [
        ("garbage", 422, "invalid_explain_key"),
        ("decomp:p=car_rental:n=x", 422, "invalid_explain_key"),
        ("nokind:p=car_rental:n=x", 404, "unknown_kind"),
        (
            num["explain_key"].replace("n=m.shapley.fx.price", "n=m.shapley.fx.nope"),
            404,
            "unknown_node",
        ),
        (
            "decomp:b=2025-01-01..2025-02-01:c=x:m=profit:p=car_rental:n=change",
            422,
            "invalid_explain_key",
        ),
    ]:
        r = client.get(f"{API}/lineage/explain/{bad}")
        assert (r.status_code, r.json()["code"]) == (status, code), bad


@pytest.mark.parametrize("metric", ["revenue", "profit"])
def test_drivers_split_every_factor_without_a_rest(client: TestClient, metric: str) -> None:
    body = _get(client, "/decomposition", metric_id=metric, **_periods(client))
    steps = {s["id"]: s["value"]["value"] for s in body["steps"]}
    sizes = [abs(d["effect"]["value"]) for d in body["drivers"] if d["kind"] == "factor"]
    assert sizes == sorted(sizes, reverse=True) and sizes
    for d in body["drivers"]:
        assert d["effect"]["value"] == pytest.approx(steps[d["id"]])
        # one value for the whole selection: a total, and no ranking of values (A-053)
        assert d["shared"] == (d["id"] in {"capacity", "utilization"})
        assert bool(d["groups"]) != d["shared"]
        for g in d["groups"]:
            listed = sum(v["effect"]["value"] for v in g["values"])
            rest = g["other"]["value"] if g["other"] else 0.0
            assert listed + rest == pytest.approx(d["effect"]["value"], abs=0.005)
            assert g["rises"]["value"] + g["falls"]["value"] == pytest.approx(
                d["effect"]["value"], abs=0.005
            )


def test_every_driver_number_explains_itself(client: TestClient) -> None:
    body = _get(client, "/decomposition", metric_id="profit", **_periods(client))
    nums = []
    for d in body["drivers"]:
        nums.append(d["effect"])
        for g in d["groups"]:
            nums += [g["rises"], g["falls"], *([g["other"]] if g["other"] else [])]
            nums += [n for v in g["values"] for n in (v["effect"], v["share"])]
    assert len(nums) > 20
    for num in nums:
        e = _get(client, f"/lineage/explain/{num['explain_key']}")
        assert e["value"] == pytest.approx(num["value"], abs=1e-9)
        assert e["formula"] and e["title"] and e["queries"]


def test_a_dimension_filtered_to_one_value_is_not_ranked(client: TestClient) -> None:
    flt = json.dumps({"class": ["SUV"]})
    body = _get(client, "/decomposition", filters=flt, **_periods(client))
    assert {g["dimension"] for d in body["drivers"] for g in d["groups"]} == {"branch"}


def test_equal_periods_have_no_drivers(client: TestClient) -> None:
    p = _periods(client)
    same = {**p, "base_from": p["period_from"], "base_to": p["period_to"]}
    assert _get(client, "/decomposition", **same)["drivers"] == []
