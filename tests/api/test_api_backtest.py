"""``GET /whatif/backtest`` on tier T and on the flat profile (ADR-0022 F4)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

URL = f"{API}/whatif/backtest"
DEFAULT = ("2023-05-01", "2023-07-01")  # tier T has six months: the last two
RESULT = {"horizon_from": DEFAULT[0], "horizon_to": DEFAULT[1]}
FIXED_NOTICES = {
    "known_decisions": "Prices and capacity of the horizon are taken as known. The average price "
    "also reflects discounts and mix, not only decisions.",
    "no_trend": "The model has no trend: growth, inflation and events shared by all segments "
    "appear as volume.",
    "hindsight_estimate": "The split between volume and price uses an elasticity estimated with "
    "the horizon included. It is an estimate too.",
    "interval_scope": "The 90 % interval covers the elasticity and monthly noise, not a change of "
    "the market.",
}


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    settings, _ = two_profiles
    cfg = settings.model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        yield c


def _get(client: TestClient, **params: str) -> dict[str, Any]:
    r = client.get(URL, params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _ok(client: TestClient, **params: str) -> dict[str, Any]:
    body = _get(client, **params)
    assert body["status"] == "ok", body["message"]
    return body


def _error(client: TestClient, status: int, code: str, **params: str) -> dict[str, Any]:
    r = client.get(URL, params=params)
    assert (r.status_code, r.json()["code"]) == (status, code), r.text
    body: dict[str, Any] = r.json()
    assert set(body) == {"code", "message", "trace_id", "details"}
    return body


def _nums(
    node: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """``(path without list positions, number)`` of every ``Num`` of a response."""
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            yield path, node
            return
        for k, v in node.items():
            yield from _nums(v, (*path, k))
    elif isinstance(node, list):
        for v in node:
            yield from _nums(v, path)


def _expected_unit(path: tuple[str, ...]) -> str:
    """The unit of a place in the response, stated here and not read back from the explain key."""
    if "elasticity" in path:
        return "elasticity"
    if "levers" in path or path[-1] in ("wape", "wape_cells", "bias"):
        return "share"
    return "count" if path[-1] in ("months_inside", "months_expected") else "money"


def _node(key: str) -> str:
    return key.rsplit(":n=", 1)[1]


def _explain(client: TestClient, key: str) -> dict[str, Any]:
    r = client.get(f"{API}/lineage/explain/{key}")
    assert r.status_code == 200, (key, r.text)
    body: dict[str, Any] = r.json()
    return body


# ---- the answer --------------------------------------------------------------------------------


def test_the_default_answer_is_the_last_third_of_the_months(client: TestClient) -> None:
    body = _ok(client)
    assert body["profile"] == "car_rental" and body["message"] is None
    assert body["horizon"] == {"start": DEFAULT[0], "end": DEFAULT[1], "days": 61}
    r = body["result"]
    assert r["base"]["start"] == "2023-03-01" and r["base"]["end"] == DEFAULT[0]
    assert r["training"]["start"] == "2023-01-01" and r["training"]["end"] == DEFAULT[0]
    assert r["season_matched"] is False
    assert [m["month"] for m in r["revenue"]["months"]] == ["2023-05-01", "2023-06-01"]
    assert [m["base_month"] for m in r["revenue"]["months"]] == ["2023-03-01", "2023-04-01"]
    assert r["profit"] is not None and r["profit"]["output"] == "profit"
    assert r["revenue"]["output"] == "revenue"


@pytest.mark.parametrize("output", ["revenue", "profit"])
def test_forecast_plus_terms_is_actual(client: TestClient, output: str) -> None:
    o = _ok(client)["result"][output]
    v = {k: o[k]["value"] for k in ("base", "predicted", "actual", "error", "residual")}
    assert v["error"] == pytest.approx(v["actual"] - v["predicted"], rel=1e-12)
    terms = {t["id"]: t["value"]["value"] for t in o["terms"]}
    assert set(terms) >= {"volume", "price"} | ({"cost_drift"} if output == "profit" else set())
    assert (output == "profit") == ("cost_drift" in terms)
    assert v["predicted"] + sum(terms.values()) + v["residual"] == pytest.approx(
        v["actual"], rel=1e-12
    )
    assert abs(v["residual"]) < 1e-12 * max(abs(v["actual"]), abs(v["predicted"]))
    for t in o["terms"]:
        assert (
            t["label"]
            == {
                "volume": "Volume and capacity",
                "price": "Price and reaction to price",
                "cost_drift": "Cost rates",
                "entry_exit": "Entry and exit",
            }[t["id"]]
        )
    months = o["months"]
    assert sum(m["actual"]["value"] for m in months) == pytest.approx(v["actual"], rel=1e-12)
    assert sum(m["predicted"]["value"] for m in months) == pytest.approx(v["predicted"], rel=1e-12)
    assert all(m["low"]["value"] <= m["high"]["value"] for m in months)
    assert o["months_inside"]["value"] == sum(m["inside"] for m in months)
    assert o["months_expected"]["value"] == pytest.approx(0.9 * len(months))
    for m in months:
        assert m["inside"] == (m["low"]["value"] <= m["actual"]["value"] <= m["high"]["value"])


def test_the_reason_of_a_profit_error_is_named(client: TestClient) -> None:
    notices = {n["code"]: n["message"] for n in _ok(client)["notices"]}
    assert "keeps the cost rates of the base" in notices["frozen_cost_rates"]
    assert "Cost rates" in notices["frozen_cost_rates"]


def test_error_measures_follow_their_definitions(client: TestClient) -> None:
    o = _ok(client)["result"]["revenue"]
    predicted = [m["predicted"]["value"] for m in o["months"]]
    actual = [m["actual"]["value"] for m in o["months"]]
    wape = sum(abs(a - p) for a, p in zip(actual, predicted, strict=True)) / sum(map(abs, actual))
    assert o["wape"]["value"] == pytest.approx(wape, rel=1e-12)
    assert o["bias"]["value"] == pytest.approx(
        (sum(predicted) - sum(actual)) / abs(sum(actual)), rel=1e-12
    )
    assert o["wape_cells"]["value"] >= o["wape"]["value"] - 1e-12  # cells cannot offset errors


def test_levers_elasticities_and_groups_describe_the_selection(client: TestClient) -> None:
    r = _ok(client)["result"]
    assert [x["kind"] for x in r["levers"]] == ["price"] * 5 + ["capacity"] * 3
    assert all((x["extrapolated"] is None) == (x["kind"] == "capacity") for x in r["levers"])
    assert [e["group"] for e in r["elasticity"]] == [g["group"] for g in r["groups"]]
    for e in r["elasticity"]:
        assert e["ci95_low"]["value"] < e["estimate"]["value"] < e["ci95_high"]["value"]
        assert e["hindsight_low"]["value"] < e["hindsight"]["value"] < e["hindsight_high"]["value"]
        zero = any(
            e[lo]["value"] <= 0 <= e[hi]["value"]
            for lo, hi in (("ci95_low", "ci95_high"), ("hindsight_low", "hindsight_high"))
        )
        assert e["unmeasured"] is zero
    assert r["unmeasured"] == [e["group"] for e in r["elasticity"] if e["unmeasured"]]
    assert sum(g["predicted"]["value"] for g in r["groups"]) == pytest.approx(
        r["revenue"]["predicted"]["value"], rel=1e-12
    )
    assert sum(g["actual"]["value"] for g in r["groups"]) == pytest.approx(
        r["revenue"]["actual"]["value"], rel=1e-12
    )


def test_notices_of_the_adr(client: TestClient) -> None:
    body = _ok(client)
    notices = {n["code"]: n for n in body["notices"]}
    assert [n["code"] for n in body["notices"]][:4] == list(FIXED_NOTICES)
    for code, message in FIXED_NOTICES.items():
        assert notices[code]["message"] == message
    assert "season_not_matched" in notices  # the base is the months right before the horizon
    assert notices["season_not_matched"]["message"] == (
        "The base is the months right before the horizon, so the season is part of volume."
    )
    unmeasured = body["result"]["unmeasured"]
    assert ("unmeasured_groups" in notices) == bool(unmeasured)
    if unmeasured:
        assert notices["unmeasured_groups"]["context"] == {"groups": unmeasured}
        assert notices["unmeasured_groups"]["message"] == (
            "For these groups an interval contains 0, so their split between volume and price is "
            "not reliable."
        )
    extrapolated = [x for x in body["result"]["levers"] if x["extrapolated"]]
    assert ("extrapolated_prices" in notices) == bool(extrapolated)
    unmeasurable = [x for x in body["result"]["levers"] if x["value"] is None]
    assert ("levers_not_replayed" in notices) == bool(unmeasurable)


def test_the_same_request_gives_the_same_bytes(client: TestClient) -> None:
    first = client.get(URL).content
    assert client.get(URL).content == first
    other = client.get(URL, params={"filters": json.dumps({"class": ["SUV"]})}).content
    assert (
        other != first
        and client.get(URL, params={"filters": json.dumps({"class": ["SUV"]})}).content == other
    )


def test_an_explicit_horizon_equal_to_the_default_gives_the_same_answer(
    client: TestClient,
) -> None:
    default = client.get(URL)
    explicit = client.get(URL, params=RESULT)
    assert explicit.status_code == 200
    assert explicit.content == default.content  # figures and keys alike


def test_filters_narrow_the_selection_and_keep_the_model(client: TestClient) -> None:
    plain = _ok(client)["result"]
    flt = json.dumps({"class": ["SUV", "VAN"], "branch": ["BR01"]})
    body = _ok(client, filters=flt)
    r = body["result"]
    assert [e["group"] for e in r["elasticity"]] == ["SUV", "VAN"]
    for e in r["elasticity"]:  # the model ignores the filters, as the simulator does
        same = next(p for p in plain["elasticity"] if p["group"] == e["group"])
        assert e["estimate"]["value"] == same["estimate"]["value"]
        assert e["hindsight"]["value"] == same["hindsight"]["value"]
    assert 0 < r["revenue"]["actual"]["value"] < plain["revenue"]["actual"]["value"]
    assert all(":f=branch@BR01+class@SUV,VAN" in n["explain_key"] for _, n in _nums(r))


# ---- every number explains itself --------------------------------------------------------------


def _check_explains(client: TestClient, body: dict[str, Any]) -> set[str]:
    seen: dict[str, tuple[float, str]] = {}
    for path, num in _nums(body):
        seen[num["explain_key"]] = (num["value"], _expected_unit(path))
    assert seen
    wrong = {}
    for key, (value, unit) in seen.items():
        e = _explain(client, key)
        if (e["value"], e["unit"], e["key"]) != (
            pytest.approx(value, rel=1e-9, abs=1e-9),
            unit,
            key,
        ):
            wrong[_node(key)] = (e["value"], e["unit"], value, unit)
        assert e["formula"] and e["queries"] and e["lineage"]
    assert wrong == {}
    return set(seen)


def test_every_number_explains_to_its_own_value_and_unit(client: TestClient) -> None:
    body = _ok(client)
    checked = _check_explains(client, body)
    assert checked == {n["explain_key"] for _, n in _nums(body)}
    nodes = {_node(k) for k in checked}
    r = body["result"]
    expected: set[str] = set()
    for o in ("revenue", "profit"):
        expected |= {
            f"{o}.{f}"
            for f in (
                [
                    "base",
                    "predicted",
                    "actual",
                    "error",
                    "residual",
                    "wape",
                    "wape_cells",
                    "bias",
                    "months_inside",
                    "months_expected",
                ]
            )
        }
        expected |= {f"{o}.fx.{t['id']}" for t in r[o]["terms"]}
        expected |= {
            f"{o}.month.{m['month'][:7]}.{f}"
            for m in r[o]["months"]
            for f in ("predicted", "actual", "low", "high")
        }
    expected |= {f"lever.{j}.value" for j in range(len(r["levers"]))}
    expected |= {
        f"elasticity.{j}.{f}"
        for j in range(len(r["elasticity"]))
        for f in [
            "estimate",
            "ci95_low",
            "ci95_high",
            "hindsight",
            "hindsight_low",
            "hindsight_high",
        ]
    }
    expected |= {
        f"group.{j}.{f}" for j in range(len(r["groups"])) for f in ["predicted", "actual", "wape"]
    }
    assert nodes == expected


def test_a_filtered_answer_explains_itself_too(client: TestClient) -> None:
    body = _ok(client, filters=json.dumps({"class": ["SUV"]}))
    assert _check_explains(client, body) == {n["explain_key"] for _, n in _nums(body)}


def test_the_key_names_the_resolved_horizon_also_for_the_default(client: TestClient) -> None:
    key = _ok(client)["result"]["revenue"]["actual"]["explain_key"]
    assert key.startswith(f"backtest:h={DEFAULT[0]}..{DEFAULT[1]}:p=car_rental:n=")
    e = _explain(client, key)
    assert e["kind"] == "backtest" and e["node"] == "revenue.actual"
    inputs = {i["label"]: i["value"] for i in e["inputs"]}
    assert inputs["Horizon"] == f"{DEFAULT[0]}..{DEFAULT[1]}"
    assert inputs["Season matched"] == "no" and "Elasticity SUV" in inputs
    assert any("Hindsight" in label for label in inputs)


def test_the_formula_of_a_term_names_its_factors(client: TestClient) -> None:
    body = _ok(client)
    key = next(
        t["value"]["explain_key"]
        for t in body["result"]["profit"]["terms"]
        if t["id"] == "cost_drift"
    )
    formula = _explain(client, key)["formula"]
    for factor in ("unit_cost", "revenue_share", "fixed_rate", "other_cost"):
        assert factor in formula


# ---- errors ------------------------------------------------------------------------------------


@pytest.mark.parametrize("only", [{"horizon_from": "2023-05-01"}, {"horizon_to": "2023-07-01"}])
def test_one_end_of_the_horizon_is_invalid_period(client: TestClient, only: dict[str, str]) -> None:
    _error(client, 422, "invalid_period", **only)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2023-05-02", "2023-07-01"),  # not the 1st
        ("2023-05-01", "2023-06-15"),
        ("2023-06-01", "2023-05-01"),  # ends before it starts
        ("2023-05-01", "2023-05-01"),  # empty
    ],
)
def test_a_horizon_that_is_not_whole_months_is_invalid_horizon(
    client: TestClient, start: str, end: str
) -> None:
    body = _error(client, 422, "invalid_horizon", horizon_from=start, horizon_to=end)
    assert "whole months" in body["message"]


def test_more_than_twelve_months_is_invalid_horizon_even_when_outside_the_data(
    client: TestClient,
) -> None:
    _error(client, 422, "invalid_horizon", horizon_from="2020-01-01", horizon_to="2021-02-01")
    # twelve months are allowed by the shape; this one is outside the data instead
    _error(client, 422, "invalid_request", horizon_from="2022-01-01", horizon_to="2023-01-01")


@pytest.mark.parametrize(
    ("start", "end"),
    [("2023-05-01", "2023-09-01"), ("2022-10-01", "2023-02-01"), ("2024-01-01", "2024-03-01")],
)
def test_a_horizon_outside_the_data_is_invalid_request(
    client: TestClient, start: str, end: str
) -> None:
    _error(client, 422, "invalid_request", horizon_from=start, horizon_to=end)


@pytest.mark.parametrize(
    "filters",
    [{"class": ["NOPE"]}, {"nothing": ["x"]}],
)
def test_a_bad_filter_or_an_empty_selection_is_invalid_request(
    client: TestClient, filters: dict[str, list[str]]
) -> None:
    _error(client, 422, "invalid_request", filters=json.dumps(filters))


def test_a_malformed_filter_is_invalid_filters(client: TestClient) -> None:
    _error(client, 422, "invalid_filters", filters="[1]")


def test_too_little_history_is_an_answer_not_an_error(client: TestClient) -> None:
    body = _get(client, horizon_from="2023-03-01", horizon_to="2023-05-01")
    assert body["status"] == "insufficient_history" and body["result"] is None
    assert body["message"] == "Fewer than 3 months before the horizon."
    assert body["horizon"] == {"start": "2023-03-01", "end": "2023-05-01", "days": 61}
    assert body["notices"] == []
    assert not list(_nums(body))


# ---- explain errors ----------------------------------------------------------------------------


def _key(node: str, h: str = f"{DEFAULT[0]}..{DEFAULT[1]}", **extra: str) -> str:
    params = ":".join(f"{k}={v}" for k, v in {"h": h, "p": "car_rental", **extra}.items())
    return f"backtest:{params}:n={node}"


def test_an_unknown_node_is_404(client: TestClient) -> None:
    for node in ("revenue.nope", "profit.fx.nope", "lever.99.value", "revenue.month.2023-01.low"):
        r = client.get(f"{API}/lineage/explain/{_key(node)}")
        assert (r.status_code, r.json()["code"]) == (404, "unknown_node"), node


def test_a_node_of_a_replay_that_could_not_run_is_404(client: TestClient) -> None:
    key = _key("revenue.actual", h="2023-03-01..2023-05-01")
    r = client.get(f"{API}/lineage/explain/{key}")
    assert (r.status_code, r.json()["code"]) == (404, "unknown_node")


@pytest.mark.parametrize(
    "key",
    [
        "backtest:p=car_rental:n=revenue.actual",  # no horizon
        "backtest:h=soon:p=car_rental:n=revenue.actual",
        "backtest:h=2023-05-01..:p=car_rental:n=revenue.actual",
        f"backtest:h={DEFAULT[0]}..{DEFAULT[1]}:p=car_rental:f=class:n=revenue.actual",
        "backtest:h=2023-05-15..2023-07-01:p=car_rental:n=revenue.actual",  # not whole months
        "backtest:h=2023-07-01..2023-05-01:p=car_rental:n=revenue.actual",  # reversed
        "backtest:h=2022-01-01..2023-07-01:p=car_rental:n=revenue.actual",  # over 12 months
    ],
)
def test_a_bad_explain_key_is_invalid_explain_key(client: TestClient, key: str) -> None:
    r = client.get(f"{API}/lineage/explain/{key}")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_explain_key"), r.text


# ---- the flat profile --------------------------------------------------------------------------


def test_a_profile_without_what_if_has_no_backtest(hotel: TestClient) -> None:
    r = hotel.get(URL, params={"profile": "hotel_bookings"})
    assert (r.status_code, r.json()["code"]) == (422, "capability_disabled")
    r = hotel.get(URL, params={"profile": "hotel_bookings", **RESULT})
    assert (r.status_code, r.json()["code"]) == (422, "capability_disabled")
    key = _key("revenue.actual").replace("p=car_rental", "p=hotel_bookings")
    r = hotel.get(f"{API}/lineage/explain/{key}")
    assert (r.status_code, r.json()["code"]) == (422, "capability_disabled")


def test_the_default_profile_still_answers_next_to_the_flat_one(hotel: TestClient) -> None:
    assert _ok(hotel)["profile"] == "car_rental"


def test_the_ends_of_the_interval_explain_the_percentiles(client: TestClient) -> None:
    month = _ok(client)["result"]["revenue"]["months"][0]
    for end, text in (("low", "5th percentile"), ("high", "95th percentile")):
        formula = _explain(client, month[end]["explain_key"])["formula"]
        assert formula.startswith(text) and "Monte Carlo" in formula
    assert "percentile" not in _explain(client, month["predicted"]["explain_key"])["formula"]
