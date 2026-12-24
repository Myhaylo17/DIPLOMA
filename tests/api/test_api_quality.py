"""``/quality/summary`` and ``/quality/quarantine`` on tier-T data."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

HOTEL = {"profile": "hotel_bookings"}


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


# ---- value carried by rejected rows (ADR-0021, Decision A) ----------------------------------


def _mat_nums(m: dict[str, Any]) -> dict[str, dict[str, Any]]:
    nums: dict[str, dict[str, Any]] = {}
    for scope in (m["total"], *m["rules"]):
        for name in ("value", "rows_valued", "rows_other_currency", "rows_no_amount"):
            if scope[name] is not None:
                nums[scope[name]["explain_key"].rsplit("n=", 1)[1]] = scope[name]
    return nums


def _all_quarantine(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        page = client.get(
            f"{API}/quality/quarantine", params={**params, "limit": 500, "offset": len(items)}
        ).json()
        items += page["items"]
        if len(items) >= page["total"]:
            return items


def _by_hand(items: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, list[Any]] = {}
    for row in items:
        p = row["raw_payload"]
        amount = p.get("price_total")
        if p.get("currency") != "UAH":
            kind = "other"
        elif isinstance(amount, int | float) and amount >= 0:
            kind = "valued"
        else:
            kind = "none"
        out.setdefault(row["rule_code"], []).append((kind, amount))
    return out


def test_materiality_counts_add_up_to_the_rejected_rows(client: TestClient) -> None:
    s = _summary(client)
    m = s["materiality"]
    rejected = {r["code"]: r["rows"]["value"] for r in s["rules"] if r["severity"] == "error"}
    assert [r["rule_code"] for r in m["rules"]] == [c for c, n in rejected.items() if n > 0]
    for r in m["rules"]:
        counts = (r["rows_valued"], r["rows_other_currency"], r["rows_no_amount"])
        assert sum(c["value"] for c in counts) == rejected[r["rule_code"]]
        assert (r["value"] is None) == (r["rows_valued"]["value"] == 0)
    total = m["total"]
    assert (
        sum(total[k]["value"] for k in ("rows_valued", "rows_other_currency", "rows_no_amount"))
        == (s["selected"]["rows_quarantined"]["value"])
    )
    assert total["rows_valued"]["value"] == sum(r["rows_valued"]["value"] for r in m["rules"])
    assert total["value"]["value"] == pytest.approx(
        sum(r["value"]["value"] for r in m["rules"] if r["value"]), abs=0.01
    )
    assert "not lost revenue" in m["note"]


def test_materiality_equals_the_payloads_read_by_hand(client: TestClient) -> None:
    m = _summary(client)["materiality"]
    by_hand = _by_hand(_all_quarantine(client))
    assert {r["rule_code"] for r in m["rules"]} == set(by_hand)
    for r in m["rules"]:
        rows = by_hand[r["rule_code"]]
        assert r["rows_valued"]["value"] == sum(k == "valued" for k, _ in rows)
        assert r["rows_other_currency"]["value"] == sum(k == "other" for k, _ in rows)
        assert r["rows_no_amount"]["value"] == sum(k == "none" for k, _ in rows)
        valued = [a for k, a in rows if k == "valued"]
        assert (r["value"]["value"] if r["value"] else None) == (
            pytest.approx(sum(valued), abs=0.01) if valued else None
        )


def test_materiality_follows_the_batch(client: TestClient) -> None:
    first = _summary(client)["batches"][0]["batch_id"]
    one = _summary(client, batch_id=first)
    items = _all_quarantine(client, batch_id=first)
    assert (
        sum(
            one["materiality"]["total"][k]["value"]
            for k in ("rows_valued", "rows_other_currency", "rows_no_amount")
        )
        == len(items)
        == one["selected"]["rows_quarantined"]["value"]
    )


def _explains_itself(client: TestClient, m: dict[str, Any], **params: Any) -> None:
    nums = _mat_nums(m)
    assert nums
    for node, num in nums.items():
        r = client.get(f"{API}/lineage/explain/{num['explain_key']}", params=params)
        assert r.status_code == 200, (node, r.text)
        e = r.json()
        assert e["value"] == pytest.approx(num["value"]), node
        assert e["unit"] == ("money" if node.endswith(".value") else "count"), node
        assert e["queries"][0]["name"] == "quarantine_value", node
        assert "quarantine_records" in {x["id"] for x in e["lineage"]}
        assert "not lost revenue" in " ".join(e["notes"])


def test_every_materiality_key_explains_to_its_own_value_and_unit(client: TestClient) -> None:
    m = _summary(client)["materiality"]
    _explains_itself(client, m)
    e = client.get(f"{API}/lineage/explain/{m['total']['value']['explain_key']}").json()
    assert "price_total" in e["formula"] and "UAH" in e["formula"]
    assert e["queries"][0]["parameters"]["amount_path"] == "$.price_total"
    assert e["queries"][0]["parameters"]["currency"] == "UAH"
    assert "price_total" not in e["queries"][0]["sql"]


def test_a_materiality_key_of_nothing_is_not_found(client: TestClient) -> None:
    r = client.get(f"{API}/lineage/explain/dq:p=car_rental:n=mat.R99.value")
    assert r.status_code == 404 and r.json()["code"] == "unknown_node"


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    settings, _ = two_profiles
    cfg = settings.model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        yield c


def test_hotel_materiality_is_the_rate_times_the_nights_by_hand(hotel: TestClient) -> None:
    body = hotel.get(f"{API}/quality/summary", params=HOTEL).json()
    m = body["materiality"]
    got = {
        r["rule_code"]: (
            r["value"]["value"] if r["value"] else None,
            r["rows_valued"]["value"],
            r["rows_other_currency"]["value"],
            r["rows_no_amount"]["value"],
        )
        for r in m["rules"]
    }
    # H01: 100 x 1; H02: 100 x 1; H03: rate -5; H04: 5400 x 1; H05: 100 x 0 nights.
    assert got == {
        "H01": (100.0, 1, 0, 0),
        "H02": (100.0, 1, 0, 0),
        "H03": (None, 0, 0, 1),
        "H04": (5400.0, 1, 0, 0),
        "H05": (0.0, 1, 0, 0),
    }
    assert m["total"]["value"]["value"] == 5600.0
    assert m["total"]["rows_other_currency"]["value"] == 0
    _explains_itself(hotel, m, **HOTEL)
    e = hotel.get(
        f"{API}/lineage/explain/{m['total']['value']['explain_key']}", params=HOTEL
    ).json()
    assert "adr x (stays_in_weekend_nights + stays_in_week_nights)" in e["formula"]
    assert "EUR" in e["formula"]


def test_hostile_text_does_not_turn_the_summary_into_a_500(
    two_profiles: tuple[Settings, FlatResult], tmp_path: Path
) -> None:
    settings, _ = two_profiles
    cfg = settings.model_copy(
        update={"analytic_db": tmp_path / "analytic.duckdb", "app_state_db": tmp_path / "s.sqlite"}
    )
    shutil.copyfile(settings.analytic_db, cfg.analytic_db)
    hotel_db = cfg.analytic_path("hotel_bookings")
    shutil.copyfile(settings.analytic_path("hotel_bookings"), hotel_db)
    hostile = {
        "adr": "9999999999999999.99",
        "stays_in_weekend_nights": "2147483647",
        "stays_in_week_nights": "2147483647",
    }
    payloads = [hostile, {**hostile, "adr": "1e400"}, {**hostile, "stays_in_week_nights": "9" * 30}]
    with duckdb.connect(str(hotel_db)) as con:
        con.execute("CREATE TEMP TABLE one AS SELECT * FROM quarantine_records LIMIT 1")
        for payload in payloads:
            con.execute(
                "INSERT INTO quarantine_records "
                "SELECT * REPLACE ('H04' AS rule_code, ? AS raw_payload) FROM one",
                [json.dumps(payload)],
            )
    with TestClient(create_app(cfg)) as c:
        r = c.get(f"{API}/quality/summary", params=HOTEL)
        assert r.status_code == 200, r.text
        h04 = next(x for x in r.json()["materiality"]["rules"] if x["rule_code"] == "H04")
        assert h04["rows_valued"]["value"] == 2 and h04["rows_no_amount"]["value"] == 2
        assert h04["value"]["value"] == pytest.approx(5400 + 9999999999999999.99 * 4294967294)
        key = h04["value"]["explain_key"]
        assert c.get(f"{API}/lineage/explain/{key}", params=HOTEL).status_code == 200


def test_a_profile_without_the_block_has_no_materiality(api_cfg: Settings, tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    for source in api_cfg.profiles_dir.glob("*.yaml"):
        text = source.read_text(encoding="utf-8")
        (profiles / source.name).write_text(
            "".join(ln for ln in text.splitlines(keepends=True) if not ln.startswith("quality:")),
            encoding="utf-8",
        )
    cfg = api_cfg.model_copy(
        update={"profiles_dir": profiles, "app_state_db": tmp_path / "s.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        body = _summary(c)
        assert body["materiality"] is None
        key = "dq:p=car_rental:n=mat.total.value"
        assert c.get(f"{API}/lineage/explain/{key}").status_code == 404
