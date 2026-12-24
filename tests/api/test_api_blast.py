"""``GET /lineage/blast-radius`` (ADR-0022 F1) on tier T and on the flat profile."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

URL = f"{API}/lineage/blast-radius"
HOTEL = {"profile": "hotel_bookings"}
DOMAIN_WORDS = (
    "revenue",
    "vehicle",
    "fleet",
    "rental",
    "booking",
    "hotel",
    "room",
    "price",
    "tariff",
    "cancel",
    "uah",
    "eur",
)


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    settings, _ = two_profiles
    cfg = settings.model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        yield c


def _get(client: TestClient, rules: list[str] | None = None, **params: str) -> dict[str, Any]:
    r = client.get(URL, params={**params, **({"rules": rules} if rules else {})})
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _value(num: dict[str, Any] | None) -> float | None:
    return None if num is None else float(num["value"])


def _all_rules(body: dict[str, Any]) -> list[str]:
    return [r["code"] for r in body["rules"]]


def test_the_catalogue_lists_every_error_rule_without_a_selection(client: TestClient) -> None:
    body = _get(client)
    summary = client.get(f"{API}/quality/summary").json()
    assert body["selected"] == [] and body["blast"] is None and body["notices"] == []
    assert body["measure"] == "revenue" and body["measure_label"] == "Revenue"
    errors = {r["code"]: r for r in summary["rules"] if r["severity"] == "error"}
    assert set(_all_rules(body)) == set(errors)
    assert [r["title"] for r in body["rules"]] == [errors[c]["title"] for c in _all_rules(body)]
    assert [_value(r["rows"]) for r in body["rules"]] == [
        _value(errors[c]["rows"]) for c in _all_rules(body)
    ]
    keys = [n["explain_key"] for r in body["rules"] for n in r.values() if isinstance(n, dict)]
    assert keys and all(":r=" not in k for k in keys)


def test_the_order_of_the_rules_is_the_order_the_gate_applies_them(client: TestClient) -> None:
    from kpitree.contracts.pipeline import ERROR_RULE_ORDER

    assert tuple(_all_rules(_get(client))) == ERROR_RULE_ORDER


def test_carried_is_the_materiality_of_data_quality(client: TestClient) -> None:
    body = _get(client)
    material = {
        r["rule_code"]: r
        for r in client.get(f"{API}/quality/summary").json()["materiality"]["rules"]
    }
    assert sum(_value(r["rows"]) or 0 for r in body["rules"]) > 0
    for rule in body["rules"]:
        entry = material.get(rule["code"])
        if entry is None:
            assert _value(rule["rows"]) == 0 and rule["carried"] is None
            continue
        assert _value(rule["carried"]) == _value(entry["value"])
        counts = [
            entry[k]["value"] for k in ("rows_valued", "rows_other_currency", "rows_no_amount")
        ]
        assert sum(counts) == _value(rule["rows"])


def test_a_rule_counts_cancelled_rows_in_rows_but_not_in_the_phantom_amount(
    client: TestClient,
) -> None:
    for rule in _get(client)["rules"]:
        rows, counted, valued, unvalued = (
            _value(rule[k]) for k in ("rows", "rows_counted", "rows_valued", "rows_unvalued")
        )
        assert rows is not None and counted is not None and valued is not None
        assert counted <= rows and valued <= counted and unvalued == counted - valued
        if counted == 0:
            assert _value(rule["phantom"]) == 0
        if counted > 0 and valued == 0:
            assert rule["phantom"] is None
        if rule["carried"] is not None and rule["phantom"] is not None:
            assert _value(rule["phantom"]) <= _value(rule["carried"]) + 1e-6


def test_the_selection_is_checked_deduplicated_and_put_in_rule_order(client: TestClient) -> None:
    order = _all_rules(_get(client))
    asked = [order[2], order[0], order[2], " ", ""]
    body = _get(client, asked)
    assert body["selected"] == [order[0], order[2]]
    assert body["blast"]["totals"]["rows"]["explain_key"].split(":r=")[1].split(":")[0] == (
        f"{order[0]},{order[2]}"
    )
    assert _get(client, [order[2], order[0]]) == _get(client, [order[0], order[2], order[0]])
    only_blanks = _get(client, ["", " "])
    assert only_blanks["selected"] == [] and only_blanks["blast"] is None


@pytest.mark.parametrize("bad", [["R99"], ["R08"], ["R09"], ["R01", "nope"], ["r01"]])
def test_codes_that_are_not_error_rules_are_rejected(client: TestClient, bad: list[str]) -> None:
    r = client.get(URL, params={"rules": bad})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "unknown_rule" and body["trace_id"]
    assert set(body["details"]["rules"]) == set(bad) - {"R01"}


INJECTIONS = ["R01'; DROP TABLE quarantine_records; --", 'R01" OR 1=1', "$.x"]


@pytest.mark.parametrize("text", INJECTIONS)
def test_a_request_value_never_reaches_the_sql_text(client: TestClient, text: str) -> None:
    before = _get(client, ["R01"])
    queries = {
        q["name"]: q["sql"]
        for q in client.get(
            f"{API}/lineage/explain/{before['blast']['totals']['rows']['explain_key']}"
        ).json()["queries"]
    }
    r = client.get(URL, params={"rules": [text]})
    assert r.status_code == 422 and r.json()["code"] == "unknown_rule"
    key = before["blast"]["totals"]["rows"]["explain_key"].replace("r=R01", f"r={text}")
    r = client.get(f"{API}/lineage/explain/{key}")
    assert r.status_code in (404, 422), r.text
    assert _get(client, ["R01"]) == before  # the quarantine is still there and unchanged
    other = _get(client, ["R03"])["blast"]["totals"]["rows"]["explain_key"]
    again = client.get(f"{API}/lineage/explain/{other}").json()["queries"]
    assert {q["name"]: q["sql"] for q in again}["blast_by_rule"] == queries["blast_by_rule"]


def test_nodes_and_edges_are_those_of_the_lineage_graph(client: TestClient) -> None:
    graph = client.get(f"{API}/lineage").json()
    blast = _get(client, _all_rules(_get(client)))["blast"]
    assert [n["id"] for n in blast["nodes"]] == [n["id"] for n in graph["nodes"]]
    assert [(n["label"], n["layer"]) for n in blast["nodes"]] == [
        (n["label"], n["layer"]) for n in graph["nodes"]
    ]
    assert [(e["source"], e["target"]) for e in blast["edges"]] == [
        (e["source"], e["target"]) for e in graph["edges"]
    ]
    assert [m["id"] for m in blast["metrics"]] == [
        n["id"].removeprefix("metric.") for n in graph["nodes"] if n["layer"] == "metric"
    ]


def test_totals_health_and_metrics_of_a_selection(client: TestClient) -> None:
    body = _get(client)
    codes = _all_rules(body)
    summary = client.get(f"{API}/quality/summary").json()
    blast = _get(client, codes)["blast"]
    rules = body["rules"]
    for field in ("rows", "rows_counted", "rows_valued", "rows_unvalued"):
        assert _value(blast["totals"][field]) == sum(_value(r[field]) or 0 for r in rules)
    quarantined = _value(summary["selected"]["rows_quarantined"])
    rows_in = _value(summary["selected"]["rows_in"])
    assert quarantined is not None and rows_in is not None
    health = blast["health"]
    assert _value(health["now"]) == pytest.approx(_value(summary["health"]["score"]))
    assert _value(health["open"]) == pytest.approx(
        1 - (quarantined - _value(blast["totals"]["rows"])) / rows_in  # type: ignore[operator]
    )
    assert _value(health["change"]) == pytest.approx(_value(health["open"]) - _value(health["now"]))  # type: ignore[operator]
    assert _value(health["change"]) > 0 and _value(health["sla"]) == 0.98  # type: ignore[operator]
    metrics = {m["id"]: m for m in blast["metrics"]}
    assert {k: m["effect"] for k, m in metrics.items()} == {
        "revenue": "direct",
        "variable_costs": "reached",
        "fixed_costs": "unaffected",
        "profit": "partial",
    }
    phantom = _value(blast["totals"]["phantom"])
    assert phantom and _value(metrics["revenue"]["value"]) == phantom
    assert _value(metrics["profit"]["value"]) == phantom
    assert metrics["fixed_costs"]["value"] is None and metrics["variable_costs"]["value"] is None
    assert _value(metrics["revenue"]["share"]) == pytest.approx(
        phantom / abs(_value(metrics["revenue"]["base"]))  # type: ignore[arg-type]
    )
    nodes = {n["id"]: n for n in blast["nodes"]}
    assert nodes["metric.profit"]["partial"] is True and nodes["metric.revenue"]["partial"] is False
    assert nodes["metric.fixed_costs"]["status"] == "unaffected"
    assert _value(nodes["silver_bookings"]["rows"]) == _value(blast["totals"]["rows"])
    assert _value(nodes["quarantine_records"]["rows"]) == -_value(blast["totals"]["rows"])  # type: ignore[operator]
    assert nodes["dq_gate"]["status"] == "origin" and nodes["fact_bookings"]["status"] == "reached"
    assert {n["status"] for n in nodes.values() if n["layer"] in ("raw", "bronze")} == {
        "unaffected"
    }


def test_notices_of_a_selection(client: TestClient) -> None:
    codes = _all_rules(_get(client))
    assert [n["code"] for n in _get(client, codes)["notices"]][:5] == [
        "first_rule_only",
        "gate_only",
        "not_prorated",
        "duplicates_as_written",
        "score_looks_better",
    ]


def test_the_same_request_gives_the_same_bytes(client: TestClient) -> None:
    codes = _all_rules(_get(client))[:3]
    first = client.get(URL, params={"rules": codes}).content
    assert client.get(URL, params={"rules": codes}).content == first


def _nums(
    node: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            yield path, node
            return
        for k, v in node.items():
            yield from _nums(v, (*path, k))
    elif isinstance(node, list):
        for v in node:
            yield from _nums(v, path)


def _expected_unit(path: tuple[str, ...], metric_unit: str | None) -> str:
    field = path[-1]
    if field in ("carried", "phantom"):
        return "money"
    if "health" in path:
        return "points" if field == "change" else "share"
    if "metrics" in path:
        return {"base": metric_unit or "", "value": "money", "share": "share"}[field]
    return "money" if field == "value" else "count"


def _keys_of(body: Any) -> set[str]:
    """Every explain key of the answer, found by a walk that knows nothing of its layout."""
    return {num["explain_key"] for _, num in _nums(body)}


def _every_number_explains_itself(client: TestClient, body: dict[str, Any]) -> set[str]:
    seen: dict[str, tuple[float, str]] = {}
    for path, num in _nums({"rules": body["rules"]}):
        seen[num["explain_key"]] = (num["value"], _expected_unit(path, None))
    blast = body["blast"]
    if blast is not None:
        for path, num in _nums({k: v for k, v in blast.items() if k != "metrics"}):
            seen[num["explain_key"]] = (num["value"], _expected_unit(path, None))
        for metric in blast["metrics"]:
            for path, num in _nums(metric):
                seen[num["explain_key"]] = (
                    num["value"],
                    _expected_unit(("metrics", *path), metric["unit"]),
                )
    assert seen
    wrong = {}
    for key, (value, unit) in seen.items():
        e = client.get(f"{API}/lineage/explain/{key}").json()
        if (e["value"], e["unit"], e["key"]) != (pytest.approx(value), unit, key):
            wrong[key] = (e.get("value"), e.get("unit"), value, unit)
        assert e["formula"] and e["queries"] and e["lineage"]
    assert wrong == {}
    assert set(seen) == _keys_of(body), "a number of the answer was not visited"
    return set(seen)


def test_every_number_explains_to_its_own_value_and_unit(client: TestClient) -> None:
    catalogue = _get(client)
    assert _every_number_explains_itself(client, catalogue) == _keys_of(catalogue)
    selection = _get(client, _all_rules(catalogue))
    checked = _every_number_explains_itself(client, selection)
    assert checked == _keys_of(selection)
    # every field of every kind of record contributes: rules, totals, health, nodes, edges, metrics
    blast = selection["blast"]
    expected = {n["explain_key"] for r in selection["rules"] for _, n in _nums(r)}
    for part in ("totals", "health", "nodes", "edges", "metrics"):
        expected |= {n["explain_key"] for _, n in _nums(blast[part])}
    assert checked == expected


def test_a_number_of_the_selection_is_not_in_the_catalogue(client: TestClient) -> None:
    codes = _all_rules(_get(client))
    key = _get(client, codes)["blast"]["totals"]["rows"]["explain_key"]
    assert client.get(f"{API}/lineage/explain/{key}").status_code == 200
    bare = key.replace(f":r={','.join(codes)}", "")
    assert ":r=" not in bare
    r = client.get(f"{API}/lineage/explain/{bare}")
    assert r.status_code == 404 and r.json()["code"] == "unknown_node"
    bad = key.replace(f"r={','.join(codes)}", "r=R99")
    r = client.get(f"{API}/lineage/explain/{bad}")
    assert r.status_code == 422 and r.json()["code"] == "invalid_explain_key"
    r = client.get(f"{API}/lineage/explain/blast:p=car_rental:n=rule.R99.rows")
    assert r.status_code == 404


def test_the_phantom_explanation_names_the_fields_of_the_profile(client: TestClient) -> None:
    key = _get(client, ["R01"])["blast"]["totals"]["phantom"]["explain_key"]
    e = client.get(f"{API}/lineage/explain/{key}").json()
    assert "price_total" in e["formula"] and "status in completed" in e["formula"]
    assert "UAH" in e["formula"] and [q["name"] for q in e["queries"]][-1] == "blast_by_rule"
    assert "quarantine_records" in [s["id"] for s in e["lineage"]]


def test_the_texts_are_plain_sentences_without_the_domain(client: TestClient) -> None:
    body = _get(client, _all_rules(_get(client)))
    texts = [n["reason"] for n in body["blast"]["nodes"]] + [
        m["reason"] for m in body["blast"]["metrics"]
    ]
    texts += [n["message"] for n in body["notices"] if n["code"] != "unvalued_rows"]
    assert texts
    for text in texts:
        assert text.endswith(".") and text[0].isupper()
        assert not [w for w in DOMAIN_WORDS if w in text.lower()], text


# ---- flat profile ---------------------------------------------------------------------------


def test_the_flat_profile_has_hand_made_amounts(hotel: TestClient) -> None:
    body = _get(hotel, **HOTEL)
    by_code = {r["code"]: r for r in body["rules"]}
    assert body["measure"] == "revenue" and set(by_code) >= {"H01", "H02", "H03", "H04", "H05"}
    # H01 100 x 1 night, H02 100 x 1, H03 rate -5, H04 5400 x 1, H05 100 x 0 nights; all count.
    got = {
        c: (_value(r["rows"]), _value(r["rows_valued"]), _value(r["carried"]), _value(r["phantom"]))
        for c, r in by_code.items()
        if c in {"H01", "H02", "H03", "H04", "H05"}
    }
    assert got == {
        "H01": (1, 1, 100.0, 100.0),
        "H02": (1, 1, 100.0, 100.0),
        "H03": (1, 0, None, None),
        "H04": (1, 1, 5400.0, 5400.0),
        "H05": (1, 1, 0.0, 0.0),
    }
    assert _value(by_code["H03"]["rows_unvalued"]) == 1
    blast = _get(hotel, ["H01", "H04"], **HOTEL)
    assert _value(blast["blast"]["totals"]["phantom"]) == 5500.0
    assert [m["effect"] for m in blast["blast"]["metrics"]] == ["direct"]
    unvalued = _get(hotel, ["H03"], **HOTEL)
    assert unvalued["blast"]["totals"]["phantom"] is None
    assert [m["effect"] for m in unvalued["blast"]["metrics"]] == ["reached"]
    notice = next(n for n in unvalued["notices"] if n["code"] == "unvalued_rows")
    assert notice["context"] == {"rows": 1, "currency": "EUR"} and "in EUR: 1." in notice["message"]


def test_the_flat_profile_numbers_explain_themselves(hotel: TestClient) -> None:
    _every_number_explains_itself(hotel, _get(hotel, **HOTEL))
    codes = _all_rules(_get(hotel, **HOTEL))
    _every_number_explains_itself(hotel, _get(hotel, codes, **HOTEL))


def test_the_flat_profile_has_its_own_graph_and_neutral_texts(hotel: TestClient) -> None:
    codes = _all_rules(_get(hotel, **HOTEL))
    body = _get(hotel, codes, **HOTEL)
    graph = hotel.get(f"{API}/lineage", params=HOTEL).json()
    assert [n["id"] for n in body["blast"]["nodes"]] == [n["id"] for n in graph["nodes"]]
    assert [(e["source"], e["target"]) for e in body["blast"]["edges"]] == [
        (e["source"], e["target"]) for e in graph["edges"]
    ]
    texts = [n["reason"] for n in body["blast"]["nodes"]] + [
        n["message"] for n in body["notices"] if n["code"] != "unvalued_rows"
    ]
    for text in texts:
        assert not [w for w in DOMAIN_WORDS if w in text.lower()], text
    assert hotel.get(URL, params={**HOTEL, "rules": ["R01"]}).json()["code"] == "unknown_rule"


# ---- profiles without the blocks -----------------------------------------------------------


def _client_without(
    api_cfg: Settings, tmp_path: Path, drop: tuple[str, ...]
) -> Iterator[TestClient]:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    for source in api_cfg.profiles_dir.glob("*.yaml"):
        profile = yaml.safe_load(source.read_text(encoding="utf-8"))
        block = profile
        for key in drop[:-1]:
            block = block[key]
        block.pop(drop[-1], None)
        (profiles / source.name).write_text(yaml.safe_dump(profile), encoding="utf-8")
    cfg = api_cfg.model_copy(
        update={"profiles_dir": profiles, "app_state_db": tmp_path / "s.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        yield c


def test_a_profile_without_an_impact_block_still_counts_rows(
    api_cfg: Settings, tmp_path: Path
) -> None:
    (c,) = _client_without(api_cfg, tmp_path, ("quality", "impact"))
    catalogue = _get(c)
    assert catalogue["measure"] is None and catalogue["measure_label"] is None
    codes = _all_rules(catalogue)
    for rule in catalogue["rules"]:
        assert rule["rows_counted"] is None and rule["phantom"] is None
        assert rule["rows_valued"] is None and rule["rows_unvalued"] is None
    assert any(r["carried"] is not None for r in catalogue["rules"])
    body = _get(c, codes)
    totals = body["blast"]["totals"]
    assert (
        _value(totals["rows"]) > 0 and totals["phantom"] is None and totals["rows_counted"] is None
    )
    assert totals["carried"] is not None
    assert {m["effect"] for m in body["blast"]["metrics"]} == {"reached"}
    assert all(m["value"] is None and m["share"] is None for m in body["blast"]["metrics"])
    downstream = {
        n["id"]: n["status"] for n in body["blast"]["nodes"] if n["layer"] in ("gold", "metric")
    }
    assert "quantified" not in downstream.values()
    assert "no_impact_block" in [n["code"] for n in body["notices"]]
    assert _value(body["blast"]["health"]["change"]) > 0
    _every_number_explains_itself(c, body)


def test_a_profile_without_a_quality_block_has_rows_and_health_only(
    api_cfg: Settings, tmp_path: Path
) -> None:
    (c,) = _client_without(api_cfg, tmp_path, ("quality",))
    catalogue = _get(c)
    assert catalogue["measure"] is None
    assert all(r["carried"] is None and r["phantom"] is None for r in catalogue["rules"])
    body = _get(c, _all_rules(catalogue))
    assert body["blast"]["totals"]["carried"] is None
    assert _value(body["blast"]["totals"]["rows"]) == sum(
        _value(r["rows"]) or 0 for r in catalogue["rules"]
    )
    assert {m["effect"] for m in body["blast"]["metrics"]} == {"reached"}
    assert "no_impact_block" in [n["code"] for n in body["notices"]]
    assert "first_rule_only" not in [n["code"] for n in body["notices"]]
    _every_number_explains_itself(c, body)


def test_the_document_has_the_operation() -> None:
    spec = json.loads(
        (Path(__file__).resolve().parents[2] / "docs" / "openapi.json").read_text("utf-8")
    )
    op = spec["paths"]["/api/v1/lineage/blast-radius"]["get"]
    assert op["operationId"] == "lineage_blast_radius" and op["tags"] == ["lineage"]
