"""``GET /decomposition/concentration``: both profiles, keys, units, errors (ADR-0022 F3)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.api.keys import parse_key
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult
from kpitree.metrics.models import Catalog

URL = f"{API}/decomposition/concentration"
HOTEL_PERIODS = {
    "base_from": "2016-05-01",
    "base_to": "2016-06-01",
    "period_from": "2016-06-01",
    "period_to": "2016-07-01",
}


@pytest.fixture
def both(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    cfg = two_profiles[0].model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as client:
        yield client


def _get(client: TestClient, **params: Any) -> Any:
    r = client.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _error(client: TestClient, status: int, **params: Any) -> dict[str, Any]:
    r = client.get(URL, params=params)
    assert r.status_code == status, r.text
    err: dict[str, Any] = r.json()
    assert set(err) >= {"code", "message", "trace_id", "details"}, err
    return err


def _window(client: TestClient, profile: str) -> dict[str, str]:
    if profile == "hotel_bookings":
        return HOTEL_PERIODS
    return {}


def _explain(client: TestClient, key: str) -> Any:
    r = client.get(f"{API}/lineage/explain/{key}")
    assert r.status_code == 200, (key, r.text)
    return r.json()


def _nums(
    node: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """``(path without list positions, number)`` of every number of a response."""
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            yield path, node
            return
        for k, v in node.items():
            yield from _nums(v, (*path, k))
    elif isinstance(node, list):
        for v in node:
            yield from _nums(v, path)


def expected_unit(path: tuple[str, ...], unit: str) -> str | None:
    """The unit of a number from its place in the response (not from its key)."""
    name = path[-1]
    if name in ("share", "top_share", "top_size_share", "size_share", "delta_pct"):
        return "share"
    if path[0] == "shared_factor_breakdown":
        return "days"  # the measures of the shared factors of both profiles
    if name in ("segments", "not_drawn", "top_count"):
        return "count"
    if name in ("hhi", "hhi_floor", "effective"):
        return None
    return "points" if name == "excess" else unit


def _shared(client: TestClient, profile: str) -> set[str]:
    """Factors with one value for the whole selection, as the schema names them."""
    meta = client.get(f"{API}/meta/schema", params={"profile": profile}).json()
    return {f["id"] for f in meta["factors"] if f["shared"]}


def test_a_shared_factor_is_not_located_until_a_filter_does(client: TestClient) -> None:
    """The planted case of audit H-1: a fleet change of one branch (A-053)."""
    whole = _get(client)
    scope = next(s for s in whole["scopes"] if s["id"] == "capacity")
    assert scope["verdict"] == "shared_factor" and scope["gross"]["value"] > 0
    assert scope["hhi"] is None and scope["top_share"] is None and scope["top"] == []
    (note,) = [n for n in whole["notices"] if n["code"] == "shared_factors"]
    assert scope["label"] in note["message"] and "Filter by a value" in note["message"]
    branch = whole["scopes"][0]["top"][0]["key"]["branch"]
    part = _get(client, filters=json.dumps({"branch": [branch]}))
    alone = next(s for s in part["scopes"] if s["id"] == "capacity")
    assert alone["effect"]["value"] != pytest.approx(scope["effect"]["value"])


@pytest.mark.parametrize("profile", ["car_rental", "hotel_bookings"])
def test_shape_scopes_and_hierarchy(both: TestClient, profile: str) -> None:
    body = _get(both, profile=profile, **_window(both, profile))
    assert body["profile"] == profile and body["dims"]
    assert body["residual"]["value"] == pytest.approx(0.0, abs=1e-6)
    factors = [s["id"] for s in body["scopes"]][1:]
    assert body["scopes"][0]["id"] == "total" and len(factors) >= 3
    nodes = {n["id"]: n for n in body["nodes"]}
    assert len(nodes) == len(body["nodes"])
    seen: set[str] = set()
    for n in body["nodes"]:
        assert n["parent"] is None or n["parent"] in seen  # parents first
        seen.add(n["id"])
    leaves = [n for n in body["nodes"] if len(n["path"]) == len(body["dims"])]
    branches = [n for n in body["nodes"] if n["parent"] == "total"]
    shared = _shared(both, profile)
    split = [n for n in branches if n["factor"] not in shared]
    assert len(split) < len(branches)  # each profile has a factor with one value for all segments
    assert len(leaves) == len(split) * int(body["segments"]["value"])
    assert not [n for n in leaves if n["factor"] in shared]
    total = nodes["total"]
    assert total["effect"]["value"] == pytest.approx(body["change"]["value"])
    assert total["share"]["value"] == pytest.approx(1.0)
    first = [n for n in body["nodes"] if n["parent"] == "total"]
    assert [n["factor"] for n in first][: len(factors)] == factors
    assert sum(n["effect"]["value"] for n in first) == pytest.approx(total["effect"]["value"])
    # a profile's own dimension ids and display names come from its YAML
    dims = _get(both, profile=profile, **_window(both, profile))["dims"]
    assert dims == body["dims"]
    for s in body["scopes"]:
        assert s["verdict"] in ("localized", "systemic", "no_change", "shared_factor")
        assert len(s["top"]) == s["top_count"]["value"]
        assert (s["verdict"] in ("no_change", "shared_factor")) == (not s["top"])
        assert s["id"] not in shared or s["verdict"] in ("no_change", "shared_factor")
        assert s["id"] in shared or s["verdict"] != "shared_factor"
        assert all(set(t["key"]) == set(body["dims"]) for t in s["top"])


@pytest.mark.parametrize("profile", ["car_rental", "hotel_bookings"])
def test_values_agree_with_the_decomposition(both: TestClient, profile: str) -> None:
    window = _window(both, profile)
    body = _get(both, profile=profile, **window)
    base = both.get(f"{API}/decomposition", params={"profile": profile, **window}).json()
    assert body["change"]["value"] == base["change"]["value"]
    assert body["residual"]["value"] == base["residual"]["value"]
    steps = {s["id"]: s["value"]["value"] for s in base["steps"]}
    for s in body["scopes"][1:]:
        assert s["effect"]["value"] == pytest.approx(steps[s["id"]])
    assert body["scopes"][0]["effect"]["value"] == pytest.approx(base["change"]["value"])


def _values(node: Any) -> Any:
    """A response with every number reduced to its value (the keys name the order of levels)."""
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            return node["value"]
        return {k: _values(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_values(v) for v in node]
    return node


@pytest.mark.parametrize("profile", ["car_rental", "hotel_bookings"])
def test_order_of_dimensions_changes_the_levels_and_no_scope(
    both: TestClient, profile: str
) -> None:
    window = _window(both, profile)
    first = _get(both, profile=profile, **window)
    reverse = list(reversed(first["dims"]))
    second = _get(both, profile=profile, dims=reverse, **window)
    assert second["dims"] == reverse != first["dims"]
    assert _values(first["scopes"]) == _values(second["scopes"])
    assert {n["id"]: n for n in first["nodes"] if n["parent"] == "total"} != {}
    for a, b in zip(first["nodes"][:2], second["nodes"][:2], strict=True):
        assert _values(a) == _values(b)  # the total and the first factor do not depend on it
    shared = _shared(both, profile)
    fx = next(n["id"] for n in first["nodes"][1:] if n["factor"] not in shared)
    level_one = {n["dimension"] for n in second["nodes"] if n["parent"] == fx}
    assert level_one == {reverse[0]}
    assert {n["dimension"] for n in first["nodes"] if n["parent"] == fx} == {first["dims"][0]}


@pytest.mark.parametrize(
    ("profile", "metric", "dimension", "expected"),
    [
        (
            "car_rental",
            "revenue",
            "branch",
            [
                ("available_days", ["capacity", "utilization"]),
                ("rented_days", ["utilization"]),
            ],
        ),
        ("car_rental", "fixed_costs", "branch", [("available_days", ["capacity"])]),
        ("hotel_bookings", "revenue", "hotel", [("rented_days", ["volume"])]),
    ],
)
def test_breakdown_of_shared_factors(
    both: TestClient,
    profile: str,
    metric: str,
    dimension: str,
    expected: list[tuple[str, list[str]]],
) -> None:
    body = _get(both, profile=profile, metric_id=metric, **_window(both, profile))
    catalog: Catalog = both.app.state.kpitree.catalogs[profile]  # type: ignore[attr-defined]
    found = body["shared_factor_breakdown"]
    assert [(b["measure"], b["factors"]) for b in found] == expected
    for b in found:
        measure = catalog.registry.measures[b["measure"]]
        assert (b["measure_label"], b["unit"]) == (measure.label, measure.unit)
        assert b["dimension"] == dimension and b["dimension_label"] == dimension.capitalize()
        assert len(b["rows"]) >= 2 and len({r["value"] for r in b["rows"]}) == len(b["rows"])
        assert b["rows"] == sorted(b["rows"], key=lambda r: (-abs(r["delta"]["value"]), r["value"]))
        for name in ("p0", "p1", "delta"):
            assert sum(r[name]["value"] for r in b["rows"]) == pytest.approx(
                b["total"][name]["value"], rel=1e-12, abs=1e-9
            )
        for r in (*b["rows"], b["total"]):
            assert r["delta"]["value"] == pytest.approx(r["p1"]["value"] - r["p0"]["value"])
            assert r["delta_pct"]["value"] == pytest.approx(r["delta"]["value"] / r["p0"]["value"])
    if profile == "car_rental":
        row = next(r for r in found[0]["rows"] if r["value"] == "BR01")
        assert row["label"] == "Kyiv"
        key = row["p0"]["explain_key"]
        assert _explain(both, key)["title"].endswith("Branch Kyiv (BR01): value in P0")


def test_breakdown_follows_the_filter_and_is_empty_for_one_segment(client: TestClient) -> None:
    whole = _get(client)
    key = whole["scopes"][0]["top"][0]["key"]
    part = _get(client, filters=json.dumps({"branch": [key["branch"]]}))
    of_branch = {
        b["measure"]: next(r for r in b["rows"] if r["value"] == key["branch"])
        for b in whole["shared_factor_breakdown"]
    }
    assert len(part["shared_factor_breakdown"]) == len(of_branch) == 2
    for b in part["shared_factor_breakdown"]:
        assert [r["value"] for r in b["rows"]] == [key["branch"]]
        for name in ("p0", "p1", "delta", "delta_pct"):
            want = of_branch[b["measure"]][name]["value"]
            assert b["total"][name]["value"] == b["rows"][0][name]["value"] == want
    one = _get(client, filters=json.dumps({k: [v] for k, v in key.items()}))
    assert one["segments"]["value"] == 1 and one["shared_factor_breakdown"] == []
    assert "shared_factor" not in {s["verdict"] for s in one["scopes"]}
    nothing = _get(client, filters=json.dumps({"class": ["nope"]}))
    assert nothing["shared_factor_breakdown"] == []


def test_explain_of_a_breakdown_names_the_measure_and_no_split(client: TestClient) -> None:
    body = _get(client)
    b = body["shared_factor_breakdown"][0]
    head = body["change"]["explain_key"].rsplit(":n=", 1)[0]
    assert b["total"]["delta"]["explain_key"] == f"{head}:n=shared.available_days.total.delta"
    assert b["rows"][0]["p0"]["explain_key"] == f"{head}:n=shared.available_days.0.p0"
    e = _explain(client, b["total"]["delta"]["explain_key"])
    assert "Σ available_days(P1) - Σ available_days(P0)" in e["formula"]
    inputs = {i["label"]: i["value"] for i in e["inputs"]}
    assert inputs["Value in P1"] - inputs["Value in P0"] == pytest.approx(e["value"])
    assert "Change" not in inputs and any("not a split" in n for n in e["notes"])
    assert "available_days" in e["queries"][-1]["sql"]
    for node in ("shared.available_days.99.p0", "shared.nope.0.p0", "shared.available_days.0"):
        r = client.get(f"{API}/lineage/explain/{head}:n={node}")
        assert (r.status_code, r.json()["code"]) == (404, "unknown_node")


def test_same_request_same_bytes(client: TestClient) -> None:
    a = client.get(URL, params={"metric_id": "profit"})
    b = client.get(URL, params={"metric_id": "profit"})
    assert a.status_code == 200 and a.content == b.content


@pytest.mark.parametrize("mode", ["entry_exit", "delta"])
def test_zero_modes_and_filters(client: TestClient, mode: str) -> None:
    whole = _get(client, zero_mode=mode)
    assert whole["zero_mode"] == mode
    cls = whole["scopes"][0]["top"][0]["key"]["class"]
    part = _get(client, zero_mode=mode, filters=json.dumps({"class": [cls]}))
    assert 0 < part["segments"]["value"] < whole["segments"]["value"]
    assert part["residual"]["value"] == pytest.approx(0.0, abs=1e-6)


def test_every_number_explains_to_its_own_value_and_unit(
    client: TestClient, api_cfg: Settings
) -> None:
    whole = _get(client, metric_id="revenue")
    classes = sorted({t["key"]["class"] for s in whole["scopes"] for t in s["top"]})[:2]
    body = _get(
        client, metric_id="profit", filters=json.dumps({"class": classes}), dims=["branch", "class"]
    )
    numbers = list(_nums(body))
    assert len(numbers) > 150
    wrong = {}
    for path, num in numbers:
        e = _explain(client, num["explain_key"])
        want = expected_unit(path, body["unit"])
        if e["value"] != pytest.approx(num["value"], rel=1e-12, abs=1e-12) or e["unit"] != want:
            wrong[num["explain_key"]] = (e["value"], num["value"], e["unit"], want)
        parsed = parse_key(num["explain_key"])
        assert parsed.kind == "conc" and parsed.params["d"] == "branch,class"
    assert wrong == {}


@pytest.mark.parametrize("profile", ["car_rental", "hotel_bookings"])
def test_explain_of_each_kind_of_number_on_both_profiles(both: TestClient, profile: str) -> None:
    body = _get(both, profile=profile, **_window(both, profile))
    first: dict[tuple[str, ...], dict[str, Any]] = {}
    for path, num in _nums(body):
        first.setdefault(path, num)
    assert len(first) > 15
    for path, num in first.items():
        r = both.get(f"{API}/lineage/explain/{num['explain_key']}", params={"profile": profile})
        assert r.status_code == 200, (path, r.text)
        e = r.json()
        assert e["value"] == pytest.approx(num["value"], rel=1e-12, abs=1e-12)
        assert e["unit"] == expected_unit(path, body["unit"])
        assert e["formula"] and e["title"] and e["queries"]


def test_every_number_of_the_second_profile_explains_to_its_own_value_and_unit(
    both: TestClient,
) -> None:
    profile = "hotel_bookings"
    body = _get(both, profile=profile, **HOTEL_PERIODS)
    numbers = list(_nums(body))
    assert len(numbers) > 40
    wrong = {}
    for path, num in numbers:
        r = both.get(f"{API}/lineage/explain/{num['explain_key']}", params={"profile": profile})
        assert r.status_code == 200, (path, r.text)
        e = r.json()
        want = expected_unit(path, body["unit"])
        if e["value"] != pytest.approx(num["value"], rel=1e-12, abs=1e-12) or e["unit"] != want:
            wrong[num["explain_key"]] = (e["value"], num["value"], e["unit"], want)
    assert wrong == {}


def test_explain_errors(client: TestClient) -> None:
    body = _get(client)
    key = body["change"]["explain_key"]
    head = key.rsplit(":n=", 1)[0]
    unknown = client.get(f"{API}/lineage/explain/{head}:n=node.fx.nope.base")
    assert unknown.status_code == 404 and unknown.json()["code"] == "unknown_node"
    without = head.replace(f":d={body['dims'][0]},{body['dims'][1]}", "")
    assert without != head
    assert client.get(f"{API}/lineage/explain/{without}:n=change").status_code == 422
    bad = head.replace(f":d={body['dims'][0]},{body['dims'][1]}", f":d={body['dims'][0]}")
    r = client.get(f"{API}/lineage/explain/{bad}:n=change")
    assert r.status_code == 422 and r.json()["code"] == "invalid_explain_key"


@pytest.mark.parametrize(
    "dims",
    [["class"], ["class", "class"], ["class", "branch", "branch"], ["class", "nope"]],
)
def test_dims_must_be_a_permutation_of_segment_by(client: TestClient, dims: list[str]) -> None:
    err = _error(client, 422, dims=dims)
    assert err["code"] == "invalid_dims"
    assert err["details"]["expected"] == ["class", "branch"]


def test_request_errors_are_those_of_the_decomposition(client: TestClient) -> None:
    assert _error(client, 422, metric_id="nope")["code"] == "unknown_metric"
    assert _error(client, 422, base_from="2025-01-01")["code"] == "invalid_period"
    assert _error(client, 422, filters="[1]")["code"] == "invalid_filters"
    assert _error(client, 422, zero_mode="nope")["code"] == "validation_error"


def test_a_hostile_filter_value_returns_an_empty_selection(client: TestClient) -> None:
    body = _get(client, filters=json.dumps({"class": ["x') OR 1=1 --"]}))
    assert body["segments"]["value"] == 0
    assert {s["verdict"] for s in body["scopes"]} == {"too_few_segments"}
    assert body["nodes"][0]["id"] == "total"
    assert "no_data" in {n["code"] for n in body["notices"]}


def test_a_factor_that_moves_by_cents_only_has_no_verdict(client: TestClient) -> None:
    """A flat rate still gets a few cents of effect from the rounding of stored amounts."""
    scopes = _get(client, metric_id="profit")["scopes"]
    cents = [s for s in scopes if 0 < abs(s["effect"]["value"]) < 1.0]
    assert cents, "tier T has a factor that only moves by rounding"
    for s in cents:
        assert s["verdict"] == "no_change" and s["top"] == [] and s["gross"]["value"] == 0.0
        assert s["hhi"] is None and s["top_share"] is None and s["excess"] is None
    assert any(s["verdict"] != "no_change" for s in scopes)


def test_notices_carry_the_conventions(client: TestClient) -> None:
    codes = {n["code"]: n["message"] for n in _get(client)["notices"]}
    assert (
        codes["accounting_split"] == "An accounting split of the change, not evidence of a cause."
    )
    assert codes["conventions"].startswith("Localized means: the top fifth")


@pytest.mark.parametrize("maker", ["conc", "decomp", "compare", "overview"])
def test_an_explain_key_without_a_metric_means_the_default_one(
    client: TestClient, maker: str
) -> None:
    key = _get(client)["change"]["explain_key"]
    params = [p for p in key.split(":")[1:] if not p.startswith(("m=", "n="))]
    if maker != "conc":
        params = [p for p in params if not p.startswith("d=")]
    if maker in ("compare", "overview"):
        params = [p for p in params if not p.startswith("zm=")]
    r = client.get(
        f"{API}/lineage/explain/{':'.join([maker, *sorted([*params, 'm=']), 'n=nothing.here'])}"
    )
    assert (r.status_code, r.json()["code"]) == (404, "unknown_node"), r.text


@pytest.mark.parametrize("text", ["[" * 10_000 + "]" * 10_000, '{"a":' * 3_000 + "1" + "}" * 3_000])
@pytest.mark.parametrize(
    "path", ["/decomposition/concentration", "/whatif/backtest", "/decomposition", "/overview"]
)
def test_filters_nested_too_deeply_are_invalid_filters(
    client: TestClient, path: str, text: str
) -> None:
    r = client.get(f"{API}{path}", params={"filters": text})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_filters")
