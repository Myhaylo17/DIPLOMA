"""``/quality/summary`` and ``/quality/quarantine`` on tier-T data."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API


def _summary(client: TestClient, **params: Any) -> Any:
    r = client.get(f"{API}/quality/summary", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_health_score_and_sankey_conserve_rows(client: TestClient) -> None:
    s = _summary(client)
    sel = s["selected"]
    rows_in = sel["rows_in"]["value"]
    assert sel["health_score"]["value"] == pytest.approx(
        1 - sel["rows_quarantined"]["value"] / rows_in
    )
    links = {(link["source"], link["target"]): link for link in s["sankey"]["links"]}
    quarantined = sum(
        v["rows"]["value"] for (src, tgt), v in links.items() if tgt.startswith("quarantine")
    )
    assert links[("bronze", "dq_gate")]["rows"]["value"] == rows_in
    assert links[("dq_gate", "silver")]["rows"]["value"] + quarantined == rows_in
    assert quarantined == sel["rows_quarantined"]["value"]
    assert s["health"]["sla"]["value"] == 0.98
    assert s["health"]["meets_sla"] == (sel["health_score"]["value"] >= 0.98)


def test_batch_selection_and_unknown_batch(client: TestClient) -> None:
    s = _summary(client)
    first = s["batches"][0]["batch_id"]
    one = _summary(client, batch_id=first)
    assert one["selected"]["batch_id"] == first and one["batch_id"] == first
    r = client.get(f"{API}/quality/summary", params={"batch_id": "B9999"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


def test_rule_catalog_and_negative_margin_note(client: TestClient) -> None:
    s = _summary(client)
    rules = {r["code"]: r for r in s["rules"]}
    assert [r["code"] for r in s["rules"]] == [f"R{i:02d}" for i in range(1, 11)]
    assert rules["R09"]["severity"] == "alert"
    assert rules["R09"]["rows"]["value"] == s["alerts"]["negative_margin_cells"]["value"]
    assert "not a data error" in s["alerts"]["note"]
    for r in s["rules"]:
        assert all(r[text] for text in ("title", "checks", "risk", "action")), r["code"]
        # What the reader is told must match what the gate does with the row.
        assert ("quarantined" in r["action"].lower()) == (r["severity"] == "error"), r["code"]


def test_quarantine_pages_filters_and_payload(client: TestClient) -> None:
    total = _summary(client)["selected"]["rows_quarantined"]["value"]
    page = client.get(f"{API}/quality/quarantine", params={"limit": 5}).json()
    assert page["total"] == total and len(page["items"]) == min(5, total)
    row = page["items"][0]
    assert isinstance(row["raw_payload"], dict) and row["raw_payload"] and row["reason"]
    second = client.get(f"{API}/quality/quarantine", params={"limit": 5, "offset": 5}).json()
    assert {i["extract_seq"] for i in page["items"]}.isdisjoint(
        {i["extract_seq"] for i in second["items"]}
    )
    code = row["rule_code"]
    by_rule = client.get(
        f"{API}/quality/quarantine", params={"rule_code": code, "limit": 500}
    ).json()
    assert by_rule["total"] > 0 and {i["rule_code"] for i in by_rule["items"]} == {code}
    for bad in ({"rule_code": "R99"}, {"limit": 501}, {"offset": -1}):
        r = client.get(f"{API}/quality/quarantine", params=bad)
        assert r.status_code == 422, bad


def test_explain_quality_numbers(client: TestClient) -> None:
    s = _summary(client)
    for num in (
        s["health"]["score"],
        s["selected"]["rows_quarantined"],
        s["sankey"]["links"][1]["rows"],
        s["rules"][0]["rows"],
    ):
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]) and e["queries"]
        assert "quarantine_records" in {x["id"] for x in e["lineage"]}
