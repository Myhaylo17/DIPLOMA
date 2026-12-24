"""The Explain drawer names the unit the page shows (audit H1).

The expected unit comes from the place of a number in the response, not from its explain key, so
the test does not repeat the rule it checks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API

Path = tuple[str, ...]
Unit = str | None


def _nums(node: Any, path: Path = ()) -> Iterator[tuple[Path, str]]:
    """``(path without list positions, explain key)`` of every number of a response."""
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            yield path, node["explain_key"]
            return
        for k, v in node.items():
            yield from _nums(v, (*path, k))
    elif isinstance(node, list):
        for v in node:
            yield from _nums(v, path)


def _check(client: TestClient, body: Any, expected: Callable[[Path], Unit]) -> None:
    first: dict[Path, str] = {}
    for path, key in _nums(body):
        first.setdefault(path, key)
    assert first
    wrong = {}
    for path, key in first.items():
        e = client.get(f"{API}/lineage/explain/{key}").json()
        if e["unit"] != expected(path):
            wrong[".".join(path)] = (e["unit"], expected(path))
    assert wrong == {}


def _get(client: TestClient, path: str, **params: Any) -> Any:
    r = client.get(f"{API}{path}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_pit_days_are_not_money(client: TestClient) -> None:
    units = {
        "quantity": "days",
        "unmatched_quantity": "days",
        "bookings": "count",
        "relative": "share",
    }
    _check(client, _get(client, "/audit/pit"), lambda p: units.get(p[-1], "money"))


def test_quality_units(client: TestClient) -> None:
    shares = {"health_score", "score", "sla", "share_of_batch"}

    def unit(p: Path) -> Unit:
        if p[0] == "materiality" and p[-1] == "value":
            return "money"
        return "share" if p[-1] in shares else "count"

    body = _get(client, "/quality/summary")
    assert body["materiality"]["total"]["value"]
    _check(client, body, unit)


@pytest.mark.parametrize("metric", ["revenue", "profit"])
def test_decomposition_and_method_units(client: TestClient, metric: str) -> None:
    shares = {"change_pct", "share_of_change", "share_of_parent", "share"}
    plain = {"relative_residual", "order_spread"}

    def unit(p: Path) -> Unit:
        return "share" if p[-1] in shares else None if p[-1] in plain else "money"

    _check(client, _get(client, "/decomposition", metric_id=metric), unit)
    _check(client, _get(client, "/decomposition/compare"), unit)


def test_overview_units(client: TestClient) -> None:
    body = _get(client, "/overview", metric_id="profit")
    unit_of = {k["id"]: k["unit"] for k in body["kpis"]}
    assert set(unit_of.values()) == {"money", "share"}
    for kpi in body["kpis"]:
        # A share changes by percentage points, as its card says.
        change = "points" if kpi["unit"] == "share" else kpi["unit"]
        units = {"change": change, "change_pct": "share"}

        def unit(p: Path, units: dict[str, str] = units, own: str = kpi["unit"]) -> Unit:
            return units.get(p[-1], own)

        _check(client, kpi, unit)
    m = body["matrix"]
    axes = {
        "x": unit_of[m["x_kpi"]],
        "y": unit_of[m["y_kpi"]],
        "x_threshold": unit_of[m["x_kpi"]],
        "y_threshold": unit_of[m["y_kpi"]],
        "size": unit_of[m["size_kpi"]],
        "size_share": "share",
    }
    _check(client, m, lambda p: axes[p[-1]])
    _check(client, body["weekly"], lambda p: "money")
    _check(client, body["headline"], lambda p: "share" if p[-1] == "change_pct" else "money")


def test_whatif_units(client: TestClient) -> None:
    r = client.post(
        f"{API}/whatif/simulate", json={"levers": {"price": {"SUV": 0.18, "ECON": 0.05}}}
    )
    body = r.json()
    assert body["extrapolation"] and body["elasticity"]

    assert body["robustness"]

    def unit(p: Path) -> Unit:
        if p[0] == "robustness" and p[-1] != "effect":
            return {"price_change": "share", "break_even": "elasticity"}.get(p[-1])
        if p[0] in ("elasticity",):
            return "elasticity"
        if p[0] in ("extrapolation", "u_cap") or p[-1] == "probability_positive":
            return "share"
        return "money"

    _check(client, body, unit)


def test_stored_results_keep_the_unit_of_their_file(client: TestClient) -> None:
    first: dict[str, str] = {}
    for e in _get(client, "/benchmarks")["experiments"]:
        for run in e["runs"]:
            for h in run["headlines"]:
                first.setdefault(h["unit"], h["value"]["explain_key"])
    assert "share" in first
    for unit, key in first.items():
        assert client.get(f"{API}/lineage/explain/{key}").json()["unit"] == unit
