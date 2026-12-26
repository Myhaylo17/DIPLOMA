"""``POST /whatif/goal-seek``: statuses, errors, keys, units and the way back to the simulator.

The fit of tier T is replaced by one with stated elasticities, so that a price can be solved; SUV
is left unmeasured (ADR-0024).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import kpitree.metrics.whatif as service
from api.conftest import API
from kpitree.api.app import create_app
from kpitree.api.keys import decode_json, encode_json, parse_key
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult
from metrics.test_goal_seek_service import with_estimates

URL = f"{API}/whatif/goal-seek"
SOLVED: dict[str, Any] = {"lever": "price", "key": "ECON", "target_delta_pct": 0.004}
UNREACHABLE: dict[str, Any] = {"lever": "demand", "key": "*", "target_delta_pct": 0.9}
REFUSED: dict[str, Any] = {"lever": "price", "key": "SUV", "target_delta": 1000.0}
UNITS = {"cells": "count", "cells_capped": "count"} | dict.fromkeys(
    ("target", "baseline", "achieved", "achieved_on_step", "reachable_low", "reachable_high"),
    "money",
)


@pytest.fixture(autouse=True)
def _stated_elasticities(monkeypatch: pytest.MonkeyPatch) -> None:
    original = service.fit_model
    monkeypatch.setattr(
        service, "fit_model", lambda *a, **k: with_estimates(original(*a, **k), SUV=-0.1)
    )


def _post(client: TestClient, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = client.post(URL, json=body)
    assert r.status_code == status, r.text
    out: dict[str, Any] = r.json()
    return out


def _nums(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        k: v for k, v in body.items() if isinstance(v, dict) and set(v) == {"value", "explain_key"}
    }


def _path(key: str) -> str:
    """Encoded twice: the TestClient decodes one time more than uvicorn (see the surface tests)."""
    return quote(quote(key, safe=""), safe="")


# ---- statuses ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        SOLVED,
        {"lever": "price", "key": "ECON", "target_delta_pct": 0.004, "levers": {"price": {"*": 0}}},
        {"lever": "demand", "key": "*", "target_delta_pct": 0.05, "levers": {"costs": {"*": 0.1}}},
        {
            "lever": "fleet",
            "key": "*",
            "target_delta_pct": 0.05,
            "levers": {"demand": {"*": 0.3}, "fleet": {"*": -0.2}},
            "filters": {"class": ["ECON", "COMP"]},
        },
        {**SOLVED, "use_elasticity": False},
    ],
)
def test_the_levers_of_the_answer_simulate_to_the_achieved_change(
    client: TestClient, body: dict[str, Any]
) -> None:
    out = _post(client, body)
    assert out["status"] == "solved" and out["reason"] is None and out["message"]
    assert out["achieved"]["value"] == pytest.approx(out["target"]["value"], rel=1e-9)
    for levers, change in (
        (out["levers"], out["achieved"]),
        (out["levers_on_step"], out["achieved_on_step"]),
    ):
        scenario = {k: v for k, v in body.items() if k in ("use_elasticity", "filters")}
        sim = client.post(f"{API}/whatif/simulate", json={**scenario, "levers": levers}).json()
        assert sim["revenue"]["point"]["value"] == change["value"]
        assert sim["revenue"]["baseline"]["value"] == out["baseline"]["value"]
    assert out["levers"][body["lever"]][body["key"]] == out["value"]["value"]
    assert out["range_low"]["value"] <= out["value"]["value"] <= out["range_high"]["value"]
    assert out["capped"] == (out["cells_capped"]["value"] > 0)
    assert out["reachable_low"] is None and out["reachable_high_at"] is None


def test_an_unreachable_target_gives_the_range(client: TestClient) -> None:
    out = _post(client, UNREACHABLE)
    assert out["status"] == "unreachable" and out["reason"] is None
    for name in ("value", "achieved", "levers", "value_on_step", "levers_on_step", "cells"):
        assert out[name] is None, name
    assert out["reachable_low"]["value"] < out["reachable_high"]["value"] < out["target"]["value"]
    assert out["reachable_low_at"]["value"] == out["range_low"]["value"] == -0.3
    assert not out["capped"] and not out["extrapolation"]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (REFUSED, "reaction_not_measured"),
        ({**REFUSED, "use_elasticity": False}, "reaction_not_measured"),
        ({**REFUSED, "key": "*"}, "reaction_not_measured"),
        ({**SOLVED, "metric": "profit"}, "metric_unsupported"),
        ({"lever": "costs", "key": "*", "target_delta": 1.0}, "lever_no_effect"),
        ({**SOLVED, "filters": {"class": ["VAN"]}}, "lever_no_effect"),
    ],
)
def test_refusals_have_a_reason_and_a_sentence(
    client: TestClient, body: dict[str, Any], reason: str
) -> None:
    out = _post(client, body)
    assert (out["status"], out["reason"]) == ("refused", reason)
    assert out["message"].endswith(".") and out["value"] is None and out["levers"] is None
    if reason == "metric_unsupported":
        assert out["target"] is None and out["baseline"] is None  # both would be amounts of revenue
        return
    assert out["target"]["value"] == pytest.approx(
        body.get("target_delta", out["baseline"]["value"] * 0.004)
    )


def test_the_same_request_gives_the_same_answer(client: TestClient) -> None:
    assert _post(client, SOLVED) == _post(client, SOLVED)


# ---- keys ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [SOLVED, UNREACHABLE, REFUSED, {**SOLVED, "levers": {"price": {"ECON": 0.2, "VAN": 0.1}}}],
)
def test_every_number_explains_itself(client: TestClient, body: dict[str, Any]) -> None:
    out = _post(client, body)
    nums = _nums(out)
    assert {"target", "baseline", "range_low", "range_high", "u_cap"} <= set(nums)
    for name, num in nums.items():
        r = client.get(f"{API}/lineage/explain/{_path(num['explain_key'])}")
        assert r.status_code == 200, (name, r.text)
        e = r.json()
        assert e["value"] == num["value"] and e["key"] == num["explain_key"], name
        assert e["unit"] == UNITS.get(name, "share"), name
        assert e["formula"] and e["queries"] and e["lineage"], name


def test_the_key_leaves_out_the_replaced_value(client: TestClient) -> None:
    out = _post(client, {**SOLVED, "levers": {"price": {"ECON": 0.2}, "demand": {"*": 0.1}}})
    parsed = parse_key(out["target"]["explain_key"])
    assert parsed.kind == "goal" and parsed.params["x"] == "price@ECON"
    assert decode_json(parsed.params["q"])["l"] == {"demand": {"*": 0.1}}


def test_bad_keys(client: TestClient) -> None:
    key = _post(client, SOLVED)["value"]["explain_key"]
    head = key.rsplit(":n=", 1)[0]
    r = client.get(f"{API}/lineage/explain/{_path(f'{head}:n=nope')}")
    assert r.status_code == 404 and r.json()["code"] == "unknown_node"
    parts = dict(p.partition("=")[::2] for p in key.split(":")[1:])
    for name, value in (
        ("t", "delta@x"),
        ("t", "delta@nan"),
        ("t", "sum@5"),
        ("t", "5"),
        ("q", "AAAA"),
        ("q", encode_json({"l": 1, "e": True, "f": {}})),
        ("q", None),
        ("m", None),
        ("x", None),
    ):
        changed = {k: v for k, v in {**parts, name: value}.items() if v is not None}
        bad = "goal" + "".join(f":{k}={v}" for k, v in changed.items())
        r = client.get(f"{API}/lineage/explain/{_path(bad)}")
        assert r.status_code == 422 and r.json()["code"] == "invalid_explain_key", (name, value)


# ---- errors --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"target_delta_pct": None}, "validation_error"),
        ({"target_delta": 5.0}, "validation_error"),
        ({"target_delta_pct": 1e308}, "invalid_request"),
        ({"target_delta_pct": "x"}, "validation_error"),
        ({"lever": "nope"}, "invalid_request"),
        ({"key": "nope"}, "invalid_request"),
        ({"metric": "nope"}, "unknown_metric"),
        ({"levers": {"nope": {"*": 0.1}}}, "invalid_request"),
        ({"levers": {"demand": {"*": 5.0}}}, "invalid_request"),
        ({"filters": {"nope": ["x"]}}, "invalid_request"),
    ],
)
def test_invalid_requests_are_422(client: TestClient, change: dict[str, Any], code: str) -> None:
    err = _post(client, {**SOLVED, **change}, 422)
    assert err["code"] == code and set(err) == {"code", "message", "trace_id", "details"}


@pytest.mark.parametrize(
    "part",
    [
        '"key": "\\ud800"',
        '"key": "ECON", "levers": {"price": {"\\ud800": 0.1}}',
        '"key": "ECON", "filters": {"class": ["\\ud800"]}',
    ],
)
@pytest.mark.parametrize("path", ["goal-seek", "simulate", "surface", "scenarios"])
def test_text_that_is_not_unicode_is_422(client: TestClient, path: str, part: str) -> None:
    axes = '"x": {"lever": "price", "key": "ECON"}, "y": {"lever": "fleet", "key": "*"}'
    text = f'{{"name": "n", "lever": "price", "target_delta": 1, {axes}, {part}}}'
    r = client.post(
        f"{API}/whatif/{path}", content=text, headers={"Content-Type": "application/json"}
    )
    unread = path != "goal-seek" and '"levers"' not in part and '"filters"' not in part
    assert r.status_code == (201 if path == "scenarios" else 200) if unread else 422, r.text
    if not unread:
        assert r.json()["code"] == "validation_error"


def test_filters_of_a_query_that_are_not_unicode_are_422(client: TestClient) -> None:
    r = client.get(f"{API}/overview", params={"filters": '{"class": ["\\ud800"]}'})
    assert r.status_code == 422 and r.json()["code"] == "invalid_filters", r.text


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
@pytest.mark.parametrize("name", ["target_delta", "target_delta_pct"])
def test_a_target_must_be_finite(client: TestClient, name: str, number: str) -> None:
    text = f'{{"lever": "price", "key": "ECON", "{name}": {number}}}'
    r = client.post(URL, content=text, headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["code"] == "validation_error", r.text


def test_a_scenario_too_large_for_a_key_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {**SOLVED, "levers": {"demand": {"*": 0.1}}}
    monkeypatch.setattr("kpitree.api.routes.goal_seek.MAX_REQUEST_JSON", len(json.dumps(body)) // 4)
    assert _post(client, body, 422)["code"] == "request_too_large"


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    cfg = two_profiles[0].model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        yield c


def test_a_profile_without_what_if(hotel: TestClient) -> None:
    r = hotel.post(URL, params={"profile": "hotel_bookings"}, json=SOLVED)
    assert r.status_code == 422 and r.json()["code"] == "capability_disabled"
