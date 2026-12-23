"""``/overview`` on tier-T data."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.common.db import connect
from kpitree.common.settings import Settings
from kpitree.metrics.overview import main_cause


def _get(client: TestClient, **params: Any) -> Any:
    r = client.get(f"{API}/overview", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_kpis_match_the_decomposition(client: TestClient) -> None:
    ov = _get(client, metric_id="profit")
    dec = client.get(f"{API}/decomposition", params={"metric_id": "profit"}).json()
    kpis = {k["id"]: k for k in ov["kpis"]}
    assert set(kpis) == {"revenue", "profit", "utilization", "margin"}
    assert kpis["profit"]["comparison"]["value"] == pytest.approx(dec["comparison_value"]["value"])
    assert kpis["profit"]["base"]["value"] == pytest.approx(dec["base_value"]["value"])
    assert kpis["profit"]["change"]["value"] == pytest.approx(dec["change"]["value"])
    margin = kpis["margin"]["comparison"]["value"]
    assert margin == pytest.approx(
        kpis["profit"]["comparison"]["value"] / kpis["revenue"]["comparison"]["value"]
    )
    assert 0 < len(kpis["revenue"]["sparkline"]) <= 31
    assert ov["headline"]["change"]["value"] == pytest.approx(dec["change"]["value"])


def test_sparkline_days_sum_to_the_period_total(client: TestClient) -> None:
    ov = _get(client)
    revenue = next(k for k in ov["kpis"] if k["id"] == "revenue")
    total = sum(p["value"]["value"] for p in revenue["sparkline"])
    assert total == pytest.approx(revenue["comparison"]["value"])


def test_weekly_curve_covers_both_periods(client: TestClient) -> None:
    ov = _get(client, metric_id="revenue")
    weeks = ov["weekly"]
    base_total = sum(w["base"]["value"] for w in weeks if w["base"])
    revenue = next(k for k in ov["kpis"] if k["id"] == "revenue")
    assert base_total == pytest.approx(revenue["base"]["value"])
    assert sum(w["comparison_days"] for w in weeks) == ov["comparison"]["days"]
    assert weeks[0]["base_days"] == 7


def test_matrix_quadrants_split_at_the_medians(client: TestClient) -> None:
    m = _get(client)["matrix"]
    tx, ty = m["x_threshold"]["value"], m["y_threshold"]["value"]
    names = {"Stars", "Volume Trap", "Underused Potential", "Laggards"}
    assert m["x_kpi"] == "utilization" and m["y_kpi"] == "margin"
    assert sum(p["size_share"]["value"] for p in m["points"]) == pytest.approx(1.0)
    for p in m["points"]:
        if p["quadrant"] is None:
            continue
        hi_x, hi_y = p["x"]["value"] >= tx, p["y"]["value"] >= ty
        want = {
            (True, True): "Stars",
            (True, False): "Volume Trap",
            (False, True): "Underused Potential",
            (False, False): "Laggards",
        }[(hi_x, hi_y)]
        assert p["quadrant"] == want and want in names


def test_a_single_segment_has_no_quadrant(client: TestClient) -> None:
    """It would be its own median, so any segment would be called the best (audit M3)."""
    key = _get(client)["matrix"]["points"][0]["segment"]
    m = _get(client, filters=json.dumps({k: [v] for k, v in key.items()}))["matrix"]
    assert [p["segment"] for p in m["points"]] == [key]
    assert m["points"][0]["x"] is not None and m["points"][0]["y"] is not None
    assert m["points"][0]["quadrant"] is None
    assert m["x_threshold"] is None and m["y_threshold"] is None


def test_headline_names_the_largest_drop_and_links_to_it(client: TestClient) -> None:
    h = _get(client, metric_id="profit")["headline"]
    assert h["text"] and h["direction"] in {"up", "down", "flat"}
    drop = h["top_drop"]
    if drop is not None:
        assert drop["change"]["value"] < 0 and set(drop["filters"]) == {"class", "branch"}
        flt = json.dumps(drop["filters"])
        seg = client.get(
            f"{API}/decomposition", params={"metric_id": "profit", "filters": flt}
        ).json()
        assert len(seg["segments"]) == 1
        assert seg["change"]["value"] == pytest.approx(drop["change"]["value"])


def test_overview_errors_and_explain(client: TestClient) -> None:
    assert (
        client.get(f"{API}/overview", params={"metric_id": "x"}).json()["code"] == "unknown_metric"
    )
    ov = _get(client)
    nums = [
        ov["kpis"][0]["comparison"],
        ov["kpis"][2]["change_pct"],
        ov["kpis"][1]["sparkline"][3]["value"],
        ov["weekly"][1]["comparison"],
        ov["matrix"]["points"][0]["size_share"],
        ov["matrix"]["x_threshold"],
        ov["headline"]["change"],
    ]
    for num in nums:
        e = client.get(f"{API}/lineage/explain/{num['explain_key']}").json()
        assert e["value"] == pytest.approx(num["value"]), num["explain_key"]
        assert e["formula"] and e["queries"]


@pytest.mark.parametrize(
    ("effects", "entry_exit", "want"),
    [
        # Audit H4: rounding noise of a factor hid a segment that left.
        ([0.0, 2233.55, -4.5e-13], -4850.77, ("entry_exit", -4850.77)),
        ([-10.0, -30.0, 5.0], 0.0, ("b", -30.0)),
        ([-10.0, -30.0, 5.0], -20.0, ("b", -30.0)),
        ([0.0, 0.0, 0.0], -9.0, ("entry_exit", -9.0)),
    ],
)
def test_the_main_cause_is_the_most_negative_part(
    effects: list[float], entry_exit: float, want: tuple[str, float]
) -> None:
    assert main_cause(("a", "b", "c"), effects, entry_exit) == want


def test_the_headline_cause_is_the_largest_part_of_the_drop_day_by_day(client: TestClient) -> None:
    span = client.get(f"{API}/meta/schema").json()["data_span"]
    first = date.fromisoformat(span["last_month"])
    left = 0
    for i in range(20):
        d0, d1, d2 = (first + timedelta(days=i + k) for k in range(3))
        params = {"base_from": d0, "base_to": d1, "period_from": d1, "period_to": d2}
        drop = _get(client, metric_id="profit", **params)["headline"]["top_drop"]
        if drop is None:
            continue
        seg = client.get(
            f"{API}/decomposition",
            params={"metric_id": "profit", "zero_mode": "entry_exit"} | params,
        ).json()
        row = next(s for s in seg["segments"] if s["key"] == drop["segment"])
        parts = {k: v["value"] for k, v in row["effects"].items()}
        parts["entry_exit"] = row["entry_exit"]["value"]
        cause = min(parts, key=lambda k: parts[k])
        assert (drop["factor"], drop["factor_effect"]["value"]) == (cause, parts[cause]), d0
        left += cause == "entry_exit"
    assert left > 0  # tier T has segments without a rental on some days


def test_branch_names_are_the_cities_of_the_database(client: TestClient, api_cfg: Settings) -> None:
    # Audit M6: three of nine names contradicted dim_branch.
    dims = {d["id"]: d for d in client.get(f"{API}/meta/schema").json()["dimensions"]}
    con = connect(api_cfg.analytic_db, read_only=True, settings=api_cfg)
    try:
        cities = dict(con.execute("SELECT branch_id, city FROM dim_branch").fetchall())
    finally:
        con.close()
    labels = dims["branch"]["value_labels"]
    assert {b: labels[b] for b in cities} == cities
