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
        body["versions"][0]["rate"],
    ):
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]), num["explain_key"]
        assert "valid_from" in e["formula"] and len(e["queries"]) == 2
        assert {"fact_bookings", "dim_tariffs"} <= {s["id"] for s in e["lineage"]}
