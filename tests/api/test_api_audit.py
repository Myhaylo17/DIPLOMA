"""``/audit/pit`` on tier-T data."""

from __future__ import annotations

import itertools
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API


def _get(client: TestClient, **params: Any) -> Any:
    r = client.get(f"{API}/audit/pit", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _months_end(client: TestClient) -> str:
    return str(client.get(f"{API}/meta/schema").json()["data_span"]["months_end"])


def test_totals_months_and_keys_agree(client: TestClient) -> None:
    body = _get(client)
    t = body["totals"]
    assert t["difference"]["value"] == pytest.approx(t["naive"]["value"] - t["pit"]["value"])
    assert sum(m["pit"]["value"] for m in body["monthly"]) == pytest.approx(t["pit"]["value"])
    for dim in body["by_key"]:
        assert sum(r["naive"]["value"] for r in dim["rows"]) == pytest.approx(t["naive"]["value"])
    top = body["top_discrepancies"]
    diffs = [abs(r["difference"]["value"]) for r in top]
    assert diffs == sorted(diffs, reverse=True) and len(top) <= 10
    assert body["audit"] == "tariffs" and body["keys"] == ["class", "branch"]


def test_versions_timeline_is_contiguous_per_key(client: TestClient) -> None:
    body = _get(client)
    by_key: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for v in body["versions"]:
        by_key.setdefault(tuple(v["key"].values()), []).append(v)
    for versions in by_key.values():
        versions.sort(key=lambda v: v["version"])
        for a, b in itertools.pairwise(versions):
            assert a["valid_to"] == b["valid_from"]
        assert versions[-1]["valid_to"] is None and versions[-1]["is_current"]
    priced = sum(v["quantity"]["value"] for v in body["versions"])
    assert priced == pytest.approx(body["totals"]["quantity"]["value"])


def test_filters_period_and_top(client: TestClient) -> None:
    body = _get(client, filters=json.dumps({"class": ["SUV"]}), top=3)
    assert len(body["top_discrepancies"]) == 3
    assert {d["key"]["class"] for d in body["top_discrepancies"]} == {"SUV"}
    assert {v["key"]["class"] for v in body["versions"]} == {"SUV"}
    span = client.get(f"{API}/meta/schema").json()["data_span"]
    one = _get(client, period_from=span["last_month"], period_to=span["months_end"])
    assert [m["month"] for m in one["monthly"]] == [span["last_month"]]


def test_errors(client: TestClient) -> None:
    for params, code in [
        ({"audit_id": "nope"}, "unknown_audit"),
        ({"period_from": "2025-01-01"}, "invalid_period"),
        ({"top": 0}, "validation_error"),
    ]:
        r = client.get(f"{API}/audit/pit", params=params)
        assert r.status_code == 422 and r.json()["code"] == code, params


def test_explain_pit_numbers(client: TestClient) -> None:
    body = _get(client)
    for num in (
        body["totals"]["difference"],
        body["by_key"][0]["rows"][0]["pit"],
        body["monthly"][0]["naive"],
        body["top_discrepancies"][0]["difference"],
        body["versions"][0]["rates"][0]["value"],
    ):
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]), num["explain_key"]
        assert "valid_from" in e["formula"] and len(e["queries"]) == 2
        assert {"fact_bookings", "dim_tariffs"} <= {s["id"] for s in e["lineage"]}


def test_cost_audit_values_profit_and_its_components(client: TestClient) -> None:
    body = _get(client, audit_id="costs", period_from="2023-01-01", period_to=_months_end(client))
    assert (body["kind"], body["value_label"]) == ("versioned_cost", "profit")
    t = body["totals"]
    assert t["difference"]["value"] == pytest.approx(t["naive"]["value"] - t["pit"]["value"])
    assert t["moved"] is None and body["moves"] == []
    parts = {p["id"]: p for p in body["components"]}
    assert set(parts) == {"variable", "fixed"}
    # More cost in the naive view is less profit, to the cent.
    extra = sum(p["difference"]["value"] for p in parts.values())
    assert t["difference"]["value"] == pytest.approx(-extra, abs=0.01)
    assert [r["unit"] for r in body["versions"][0]["rates"]] == ["money", "share", "money"]


def test_fleet_audit_lists_the_vehicles_that_moved(client: TestClient) -> None:
    body = _get(client, audit_id="fleet", period_from="2023-01-01", period_to=_months_end(client))
    assert body["kind"] == "versioned_attribution"
    t = body["totals"]
    assert t["difference"]["value"] == pytest.approx(0, abs=0.01)
    assert t["moved"]["value"] == pytest.approx(sum(m["value"]["value"] for m in body["moves"]))
    assert body["moves"] and body["versions"] == [] and body["components"] == []
    assert all(m["key"] != m["current_key"] for m in body["moves"])
    assert [n["code"] for n in body["notices"]] == ["records_only"]


@pytest.mark.parametrize("audit", ["costs", "fleet"])
def test_explain_new_audit_numbers(client: TestClient, audit: str) -> None:
    body = _get(client, audit_id=audit, period_from="2023-01-01", period_to=_months_end(client))
    nums: list[tuple[Any, str]] = [
        (body["totals"]["naive"], "money"),
        (body["totals"]["quantity"], "days"),
        (body["by_key"][0]["rows"][0]["difference"], "money"),
    ]
    if audit == "costs":
        rates = body["versions"][0]["rates"]
        nums += [(body["components"][0]["naive"], "money"), (rates[1]["value"], "share")]
        nums += [(rates[2]["value"], "money")]
        source = {"gold_kpi_daily", "dim_cost_rules"}
    else:
        move = body["moves"][0]
        nums += [(body["totals"]["moved"], "money"), (move["value"], "money")]
        nums += [(move["quantity"], "days"), (move["bookings"], "count")]
        source = {"fact_bookings", "dim_fleet"}
    for num, unit in nums:
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]), num["explain_key"]
        assert e["unit"] == unit, num["explain_key"]
        assert "current version" in e["formula"] or "latest version" in e["formula"]
        assert len(e["queries"]) == 2
        assert source <= {s["id"] for s in e["lineage"]}


@pytest.mark.parametrize("audit", ["tariffs", "costs", "fleet"])
def test_a_period_outside_the_data_is_refused_like_on_every_page(
    client: TestClient, audit: str
) -> None:
    for period in (("2030-01-01", "2030-02-01"), ("2030-01-05", "2030-01-20")):
        params = {"audit_id": audit, "period_from": period[0], "period_to": period[1]}
        r = client.get(f"{API}/audit/pit", params=params)
        assert r.status_code == 422, r.text
        assert "period is outside the data" in r.json()["message"]


def test_a_filter_that_matches_nothing_says_so(client: TestClient) -> None:
    body = _get(client, filters=json.dumps({"branch": ["nowhere"]}))
    assert body["totals"]["pit"]["value"] == 0
    assert "no_data" in {n["code"] for n in body["notices"]}
    assert "no_data" not in {n["code"] for n in _get(client)["notices"]}
