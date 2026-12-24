"""A second profile served by the same API: flat bookings, revenue only, no What-If, no audit."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

API = "/api/v1"
P = {"profile": "hotel_bookings"}
MAY_JUNE = {
    "base_from": "2016-05-01",
    "base_to": "2016-06-01",
    "period_from": "2016-06-01",
    "period_to": "2016-07-01",
}


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    settings, _ = two_profiles
    cfg = settings.model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as client:
        yield client


def _get(client: TestClient, path: str, **params: str) -> dict[str, object]:
    response = client.get(f"{API}{path}", params={**P, **params})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_schema_names_the_domain_from_the_profile(hotel: TestClient) -> None:
    meta = _get(hotel, "/meta/schema")
    assert meta["currency"] == {"code": "EUR", "symbol": "€"}
    assert [p["id"] for p in meta["profiles"]] == ["car_rental", "hotel_bookings"]
    assert [f["label"] for f in meta["factors"]] == ["Room nights", "Room mix", "ADR"]
    assert meta["whatif"] is None and meta["audits"] == []
    assert meta["capabilities"]["whatif"] is False
    assert "rate rises together with demand" in meta["capabilities"]["whatif_note"]
    assert meta["matrix_axes"]["y_axis"] == {"step": None, "digits": 0}
    # The switcher lists every published profile; the rest of the schema is this profile only.
    text = json.dumps({**meta, "profiles": []}, ensure_ascii=False).lower()
    for word in ("rental", "rented", "branch", "vehicle", "fleet", "₴"):
        assert word not in text


def test_overview_shows_the_hand_computed_figures(hotel: TestClient) -> None:
    body = _get(hotel, "/overview", **MAY_JUNE)
    kpis = {k["id"]: k for k in body["kpis"]}
    assert kpis["revenue"]["base"]["value"] == pytest.approx(1473.5)
    assert kpis["revenue"]["comparison"]["value"] == pytest.approx(1685.0)
    assert kpis["room_nights"]["comparison"]["value"] == 16
    assert kpis["adr"]["comparison"]["value"] == pytest.approx(1685 / 16)
    # May: 1 cancelled of 5 bookings; June: 2 of 12.
    assert kpis["cancellation_rate"]["base"]["value"] == pytest.approx(1 / 5)
    assert kpis["cancellation_rate"]["comparison"]["value"] == pytest.approx(2 / 12)


@pytest.mark.parametrize("zero_mode", ["entry_exit", "delta"])
def test_decomposition_leaves_no_residual(hotel: TestClient, zero_mode: str) -> None:
    body = _get(hotel, "/decomposition", zero_mode=zero_mode, **MAY_JUNE)
    assert body["metric_id"] == "revenue"
    assert abs(body["residual"]["value"]) < 1e-6
    steps = {s["id"]: s["value"]["value"] for s in body["steps"]}
    assert sum(steps.values()) == pytest.approx(1685.0 - 1473.5, abs=1e-6)
    # Resort Hotel · E exists only in June.
    if zero_mode == "entry_exit":
        assert steps["entry_exit"] == pytest.approx(200.0)


def test_drivers_use_the_dimensions_of_the_profile(hotel: TestClient) -> None:
    body = _get(hotel, "/decomposition", **MAY_JUNE)
    drivers = {d["id"]: d for d in body["drivers"]}
    assert {g["dimension"] for d in drivers.values() for g in d["groups"]} <= set(
        d["id"] for d in _get(hotel, "/meta/schema")["dimensions"]
    )
    # Resort Hotel · E exists only in June: the whole entry is one line of its own, listed last.
    assert body["drivers"][-1]["id"] == "entry_exit"
    assert drivers["entry_exit"]["effect"]["value"] == pytest.approx(200.0)
    key = drivers["entry_exit"]["groups"][0]["values"][0]["share"]["explain_key"]
    explained = hotel.get(f"{API}/lineage/explain/{key}").json()
    assert explained["unit"] == "share" and explained["value"] == pytest.approx(1.0)


def test_a_hotel_number_explains_itself_with_its_own_pipeline(hotel: TestClient) -> None:
    body = _get(hotel, "/decomposition", **MAY_JUNE)
    key = body["steps"][0]["value"]["explain_key"]
    explained = hotel.get(f"{API}/lineage/explain/{key}").json()
    ids = [s["id"] for s in explained["lineage"]]
    assert ids[0] == "raw.hotel_bookings"
    assert "bronze_bookings" not in ids and "vehicle_days" not in ids


def test_quality_uses_the_rules_of_the_profile(hotel: TestClient) -> None:
    body = _get(hotel, "/quality/summary")
    assert [r["code"] for r in body["rules"]] == [f"H{i:02d}" for i in range(1, 11)]
    assert body["alerts"] is None
    assert body["selected"]["rows_quarantined"]["value"] == 5
    assert body["health"]["meets_sla"] is False
    page = _get(hotel, "/quality/quarantine", rule_code="H03")
    assert page["total"] == 1 and page["items"][0]["source_table"] == "hotel_bookings"
    other = hotel.get(f"{API}/quality/quarantine", params={**P, "rule_code": "R01"})
    assert other.status_code == 422


@pytest.mark.parametrize(
    "request_args",
    [
        ("GET", "/audit/pit", None),
        ("POST", "/whatif/simulate", {"levers": {}, "use_elasticity": True}),
    ],
)
def test_disabled_capabilities_are_refused(
    hotel: TestClient, request_args: tuple[str, str, object]
) -> None:
    method, path, body = request_args
    response = hotel.request(method, f"{API}{path}", params=P, json=body)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "capability_disabled"


def test_experiments_of_another_data_set_are_not_shown(hotel: TestClient) -> None:
    flat = [e["id"] for e in _get(hotel, "/benchmarks")["experiments"]]
    assert flat == ["e3", "e6"]
    rental = [e["id"] for e in hotel.get(f"{API}/benchmarks").json()["experiments"]]
    assert "e1" in rental and "e6" not in rental


def test_lineage_has_typed_columns_and_the_profile_text(hotel: TestClient) -> None:
    body = _get(hotel, "/lineage", impact="quarantine_records")
    nodes = {n["id"]: n for n in body["nodes"]}
    assert body["impacted"] == ["dq_batch_summary"]
    flagged = _get(hotel, "/lineage", impact="dq_warnings")
    assert flagged["impacted"] == ["dq_batch_summary"]
    assert "dim_tariffs" not in nodes
    revenue = next(c for c in nodes["gold_kpi_agg"]["columns"] if c["name"] == "revenue")
    assert revenue["type"] == "decimal128(12, 2)" and revenue["nullable"] is False
    assert nodes["metric.revenue"]["description"] == "revenue = N · S_i · P_i"
    assert "ingest:" in body["profile_yaml"]


def test_formulas_use_the_profiles_name_of_a_measure(hotel: TestClient) -> None:
    meta = _get(hotel, "/meta/schema")
    formulas = {f["id"]: f["formula"] for f in meta["factors"]}
    assert formulas["demand_mix"] == "S_i = room_nights / Σ room_nights"
    overview = _get(hotel, "/overview", **MAY_JUNE)
    adr = next(k for k in overview["kpis"] if k["id"] == "adr")
    explained = hotel.get(f"{API}/lineage/explain/{adr['comparison']['explain_key']}").json()
    assert explained["formula"] == "adr = (Σ revenue) / (Σ room_nights)"


@pytest.mark.parametrize(
    "path", ["/overview", "/decomposition", "/quality/summary", "/quality/quarantine", "/lineage"]
)
def test_no_wording_of_the_other_domain_reaches_the_answers(hotel: TestClient, path: str) -> None:
    params = MAY_JUNE if path in ("/overview", "/decomposition") else {}
    body = _get(hotel, path, **params)
    # The profile file is shown verbatim and names measures by the registry's ids, one of which
    # (rented_days) is worded after the pilot domain; the file is not part of this check.
    body.pop("profile_yaml", None)
    text = json.dumps(body, ensure_ascii=False).lower()
    for word in ("rental", "rented", "vehicle", "fleet", "branch", "tariff", "₴", "uah"):
        assert word not in text, word


@pytest.mark.parametrize("path", ["/overview", "/decomposition"])
def test_the_period_length_notice_names_a_factor_of_the_profile(
    hotel: TestClient, path: str
) -> None:
    # Audit M1: hotels were told about a "capacity effect", which this profile does not have.
    (notice,) = _get(hotel, path, **MAY_JUNE)["notices"]  # type: ignore[misc]
    assert notice["code"] == "period_length_mismatch"
    assert "part of the Room nights effect" in notice["message"]
