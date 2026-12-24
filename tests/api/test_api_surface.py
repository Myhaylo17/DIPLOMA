"""``POST /whatif/surface``: cells against the simulator, keys, units, errors, notices (F2).

The data are tier T (six months, weak elasticities), so most price changes are marked as not
measured; the tests derive what they expect from the response and the simulator, never from a
figure.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.api.keys import decode_json, parse_key
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

URL = f"{API}/whatif/surface"
HOTEL = {"profile": "hotel_bookings"}
PRICE_STAR = {"lever": "price", "key": "*"}
COSTS_STAR = {"lever": "costs", "key": "*"}


@pytest.fixture
def hotel(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    cfg = two_profiles[0].model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        yield c


def _body(
    x: dict[str, str] = PRICE_STAR,
    y: dict[str, str] = COSTS_STAR,
    *,
    size: int = 5,
    **rest: Any,
) -> dict[str, Any]:
    return {"x": x, "y": y, "size": size, **rest}


def _post(client: TestClient, body: dict[str, Any], status: int = 200) -> Any:
    r = client.post(URL, json=body)
    assert r.status_code == status, r.text
    return r.json()


def _error(client: TestClient, body: dict[str, Any], status: int = 422) -> dict[str, Any]:
    err: dict[str, Any] = _post(client, body, status)
    assert set(err) >= {"code", "message", "trace_id", "details"}, err
    return err


def _nums(
    node: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """``(path without list positions, num)`` of every number of a response."""
    if isinstance(node, dict):
        if set(node) == {"value", "explain_key"}:
            yield path, node
            return
        for k, v in node.items():
            yield from _nums(v, (*path, k))
    elif isinstance(node, list):
        for v in node:
            yield from _nums(v, path)


def _unit(path: tuple[str, ...]) -> str:
    """Unit from the place of a number in the response, not from its key."""
    return "money" if path[0] == "cells" else "share"


def _path(key: str) -> str:
    """Path of an explain key. The web client sends it percent-encoded once, which uvicorn
    decodes once; the TestClient decodes one more time, so a key that holds ``%2A`` needs two."""
    return quote(quote(key, safe=""), safe="")


def _explain(client: TestClient, key: str) -> dict[str, Any]:
    r = client.get(f"{API}/lineage/explain/{_path(key)}")
    assert r.status_code == 200, (key, r.text)
    out: dict[str, Any] = r.json()
    return out


def _check_explains(client: TestClient, num: dict[str, Any], path: tuple[str, ...]) -> None:
    e = _explain(client, num["explain_key"])
    assert e["key"] == num["explain_key"]
    assert e["value"] == pytest.approx(num["value"], rel=1e-12, abs=1e-9), num["explain_key"]
    assert e["unit"] == _unit(path), (path, e["unit"])
    assert e["formula"] and e["queries"] and e["lineage"]


def _simulated(
    client: TestClient, levers: dict[str, dict[str, float]], **rest: Any
) -> dict[str, Any]:
    r = client.post(f"{API}/whatif/simulate", json={"levers": levers, **rest})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _levers_at(
    body: dict[str, Any], surface: dict[str, Any], ix: int, iy: int
) -> dict[str, dict[str, float]]:
    """Levers of the request with the two axes set to the values of cell ``(ix, iy)``."""
    levers = {k: dict(v) for k, v in body.get("levers", {}).items()}
    for axis, i in ((body["x"], ix), (body["y"], iy)):
        name = "x" if axis is body["x"] else "y"
        levers.setdefault(axis["lever"], {})[axis["key"]] = surface[name]["values"][i]["value"]
    return levers


def _sample(nx: int, ny: int) -> list[tuple[int, int]]:
    corners = [(0, 0), (nx - 1, 0), (0, ny - 1), (nx - 1, ny - 1)]
    return [*corners, (nx // 2, ny // 2), (1, ny - 2), (nx - 2, 1)]


SCENARIOS = {
    "price against costs, nothing else": _body(),
    "axis overrides a lever in force": _body(
        {"lever": "price", "key": "*"},
        {"lever": "fleet", "key": "BR01"},
        levers={"price": {"*": 0.1}, "fleet": {"BR01": -0.2, "BR02": 0.05}, "costs": {"*": 0.02}},
    ),
    "star with an explicit key": _body(
        {"lever": "price", "key": "SUV"},
        {"lever": "demand", "key": "*"},
        levers={"price": {"*": 0.05, "ECON": -0.04}, "demand": {"VAN": 0.03}},
    ),
    "star axis next to an explicit key in force": _body(
        {"lever": "price", "key": "*"},
        {"lever": "costs", "key": "*"},
        levers={"price": {"SUV": -0.06}},
    ),
    "two axes on one lever": _body(
        {"lever": "price", "key": "SUV"},
        {"lever": "price", "key": "ECON"},
        levers={"demand": {"*": 0.02}},
    ),
    "elasticity off": _body(levers={"price": {"PREM": 0.03}}, use_elasticity=False),
    "filtered": _body(
        {"lever": "price", "key": "ECON"},
        {"lever": "fleet", "key": "*"},
        filters={"class": ["ECON", "SUV"]},
    ),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_cell_is_the_point_of_the_simulator(client: TestClient, name: str) -> None:
    body = SCENARIOS[name]
    out = _post(client, body)
    nx, ny = len(out["x"]["values"]), len(out["y"]["values"])
    assert len(out["cells"]) == nx * ny
    assert [(c["ix"], c["iy"]) for c in out["cells"]] == [
        (ix, iy) for iy in range(ny) for ix in range(nx)
    ]
    for ix, iy in _sample(nx, ny):
        cell = out["cells"][iy * nx + ix]
        sim_body = {k: v for k, v in body.items() if k not in ("x", "y", "size", "levers")}
        sim = _simulated(client, _levers_at(body, out, ix, iy), **sim_body)
        assert cell["revenue"]["value"] == pytest.approx(
            sim["revenue"]["point"]["value"], rel=1e-9, abs=1e-6
        ), (name, ix, iy)
        assert (cell["profit"] is None) == (sim["profit"] is None)
        if cell["profit"] is not None:
            assert cell["profit"]["value"] == pytest.approx(
                sim["profit"]["point"]["value"], rel=1e-9, abs=1e-6
            ), (name, ix, iy)


def test_the_axis_values_have_zero_and_the_zero_cell_changes_nothing(client: TestClient) -> None:
    out = _post(client, _body(size=7))
    for axis in ("x", "y"):
        values = [v["value"] for v in out[axis]["values"]]
        assert values == sorted(set(values)) and 0.0 in values and len(values) == 7
    assert out["x"]["kind"] == "price" and out["y"]["kind"] == "cost"
    assert out["x"]["dimension"] == "class" and out["y"]["dimension"] is None
    at_zero = {a: [v["value"] for v in out[a]["values"]].index(0.0) for a in ("x", "y")}
    zero = out["cells"][at_zero["y"] * 7 + at_zero["x"]]
    assert (zero["ix"], zero["iy"]) == (at_zero["x"], at_zero["y"])
    assert zero["revenue"]["value"] == pytest.approx(0.0, abs=1e-6)
    assert zero["profit"]["value"] == pytest.approx(0.0, abs=1e-6)
    assert zero["safe"] and zero["reliability"] == "in_observed_range"


def test_the_key_of_a_cell_has_the_scenario_without_the_axis_pairs(client: TestClient) -> None:
    body = _body(levers={"price": {"*": 0.1, "SUV": 0.02}, "costs": {"*": 0.03}})
    out = _post(client, body)
    parsed = parse_key(out["cells"][0]["revenue"]["explain_key"])
    assert parsed.kind == "surface" and parsed.params["p"] == "car_rental"
    assert parsed.params["s"] == "5"
    assert parsed.params["x"] == "price@%2A" and parsed.params["y"] == "costs@%2A"
    assert decode_json(parsed.params["q"])["l"] == {"price": {"SUV": 0.02}}


def test_size_sets_the_grid_and_the_default_is_15(client: TestClient) -> None:
    for size in (5, 9, 21):
        out = _post(client, _body(size=size))
        assert len(out["x"]["values"]) == size and len(out["cells"]) == size * size
    out = _post(client, {"x": PRICE_STAR, "y": COSTS_STAR})
    assert len(out["x"]["values"]) == 15 and len(out["cells"]) == 225


# ---- keys ----------------------------------------------------------------------------------


@pytest.mark.parametrize("use_elasticity", [True, False])
def test_every_number_explains_itself(client: TestClient, use_elasticity: bool) -> None:
    out = _post(client, _body(levers={"demand": {"*": 0.02}}, use_elasticity=use_elasticity))
    numbers = list(_nums({k: out[k] for k in ("x", "y", "cells", "contours")}))
    heads = {path[0] for path, _ in numbers}
    assert heads == {"x", "y", "cells", "contours"}
    assert {path[-1] for path, _ in numbers if path[0] == "contours"} == {"x0", "y0", "x1", "y1"}
    keys = [n["explain_key"] for _, n in numbers]
    assert len(set(keys)) == len(keys)
    for path, num in numbers:
        _check_explains(client, num, path)


def test_numbers_of_the_default_size_explain_themselves(client: TestClient) -> None:
    out = _post(client, {"x": PRICE_STAR, "y": COSTS_STAR, "levers": {"demand": {"*": 0.02}}})
    picks = [
        (("x",), out["x"]["values"][4]),
        (("y",), out["y"]["values"][11]),
        (("cells", "revenue"), out["cells"][97]["revenue"]),
        (("cells", "profit"), out["cells"][97]["profit"]),
        (("cells", "profit"), out["cells"][224]["profit"]),
    ]
    for output in out["contours"]:
        assert output["lines"], output["output"]
        line = output["lines"][-1]
        picks += [(("contours", "lines", end), line[end]) for end in ("x0", "y0", "x1", "y1")]
    for path, num in picks:
        _check_explains(client, num, path)


def test_the_explanation_of_a_cell_names_both_axis_values(client: TestClient) -> None:
    out = _post(client, _body())
    e = _explain(client, out["cells"][7]["revenue"]["explain_key"])
    labels = {i["label"] for i in e["inputs"]}
    assert {f"x = {out['x']['lever_label']}", f"y = {out['y']['lever_label']}"} <= labels
    assert "no noise" in e["formula"]


def test_unknown_node_is_404(client: TestClient) -> None:
    key = _post(client, _body())["cells"][0]["revenue"]["explain_key"]
    head = key.rsplit(":n=", 1)[0]
    for node in ("cell.9.9.revenue", "cell.0.0.nothing", "x.99", "line.profit.999.x0", "nope"):
        r = client.get(f"{API}/lineage/explain/{_path(f'{head}:n={node}')}")
        assert r.status_code == 404 and r.json()["code"] == "unknown_node", (node, r.text)


def _replace(key: str, name: str, value: str | None) -> str:
    parts = key.split(":")
    out = []
    for part in parts:
        if part.startswith(f"{name}="):
            if value is not None:
                out.append(f"{name}={value}")
        else:
            out.append(part)
    return ":".join(out)


def _b64(value: Any) -> str:
    from kpitree.api.keys import encode_json

    return encode_json(value)


TAMPERED = [
    ("s", "4"),
    ("s", "3"),
    ("s", "23"),
    ("s", "five"),
    ("s", None),
    ("q", "AAAA"),
    ("q", None),
    ("q", _b64({})),
    ("q", _b64([1, 2])),
    ("q", _b64({"l": 1, "e": True, "f": {}})),
    ("q", _b64({"l": {"price": "x"}, "e": True, "f": {}})),
    ("q", _b64({"l": {}, "e": "maybe", "f": {}})),
    ("x", "price"),
    ("x", None),
    ("y", "costs"),
    ("y", None),
]


@pytest.mark.parametrize(("name", "value"), TAMPERED)
def test_tampered_parameters_are_invalid_explain_keys(
    client: TestClient, name: str, value: str | None
) -> None:
    key = _post(client, _body())["cells"][0]["revenue"]["explain_key"]
    r = client.get(f"{API}/lineage/explain/{_path(_replace(key, name, value))}")
    assert r.status_code == 422 and r.json()["code"] == "invalid_explain_key", r.text


def test_a_key_to_an_axis_of_another_scenario_still_answers_for_that_scenario(
    client: TestClient,
) -> None:
    key = _post(client, _body())["cells"][0]["revenue"]["explain_key"]
    other = _replace(key, "x", "price@SUV")
    e = _explain(client, other)
    fresh = _post(client, _body({"lever": "price", "key": "SUV"}))["cells"][0]["revenue"]
    assert e["value"] == pytest.approx(fresh["value"])


# ---- errors --------------------------------------------------------------------------------


def test_the_same_axis_twice_is_refused(client: TestClient) -> None:
    assert _error(client, _body(PRICE_STAR, PRICE_STAR))["code"] == "same_axis"
    same = {"lever": "price", "key": "SUV"}
    assert _error(client, _body(same, dict(same)))["code"] == "same_axis"
    _post(client, _body(same, {"lever": "price", "key": "ECON"}))


@pytest.mark.parametrize("size", [-1, 0, 3, 4, 6, 14, 22, 23, 25, 100])
def test_even_or_out_of_range_size_is_a_validation_error(client: TestClient, size: int) -> None:
    assert _error(client, _body(size=size))["code"] == "validation_error"


def test_a_size_that_is_not_a_number_is_a_validation_error(client: TestClient) -> None:
    assert _error(client, {**_body(), "size": "big"})["code"] == "validation_error"


@pytest.mark.parametrize(
    "body",
    [
        _body({"lever": "nope", "key": "*"}),
        _body({"lever": "price", "key": "NOPE"}),
        _body({"lever": "costs", "key": "SUV"}),
        _body(levers={"nope": {"*": 0.1}}),
        _body(levers={"demand": {"NOPE": 0.1}}),
        _body(levers={"demand": {"*": 5.0}}),
        _body(levers={"demand": {"*": -1.0}}),
        _body(filters={"class": ["NOPE"]}),
        _body(filters={"nope": ["SUV"]}),
    ],
)
def test_unknown_lever_key_or_value_is_an_invalid_request(
    client: TestClient, body: dict[str, Any]
) -> None:
    assert _error(client, body)["code"] == "invalid_request"


def test_the_two_axes_are_required(client: TestClient) -> None:
    assert _error(client, {"x": PRICE_STAR})["code"] == "validation_error"
    assert _error(client, {})["code"] == "validation_error"


def test_a_scenario_too_long_for_an_explain_key_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    levers = {"price": {"SUV": 0.0123456789012345}, "demand": {"VAN": 0.0123456789012345}}
    assert _post(client, _body(levers=levers))["cells"]
    monkeypatch.setattr("kpitree.api.routes.surface.MAX_REQUEST_JSON", 40)
    assert _error(client, _body(levers=levers))["code"] == "request_too_large"


def test_the_flat_profile_has_no_what_if(hotel: TestClient) -> None:
    r = hotel.post(URL, params=HOTEL, json=_body())
    assert r.status_code == 422 and r.json()["code"] == "capability_disabled", r.text
    same = hotel.post(URL, params=HOTEL, json=_body(PRICE_STAR, PRICE_STAR))
    assert same.status_code == 422


# ---- reliability, safe, notices -------------------------------------------------------------


SIGN_NOISE = 1e-3  # UAH; the service counts |z| <= 1e-12 x (revenue + costs) as 0


def _profit(cell: dict[str, Any]) -> float:
    assert cell["profit"] is not None
    return float(cell["profit"]["value"])


def test_safe_means_not_below_zero_and_in_the_observed_range(client: TestClient) -> None:
    out = _post(client, _body(size=9, levers={"demand": {"*": 0.02}}))
    assert out["output"] == "profit"
    for c in out["cells"]:
        if c["safe"]:
            assert c["reliability"] == "in_observed_range"
            assert _profit(c) >= -SIGN_NOISE
        elif c["reliability"] == "in_observed_range":
            assert _profit(c) < SIGN_NOISE
    assert any(c["safe"] for c in out["cells"]) and any(not c["safe"] for c in out["cells"])


def test_a_price_change_without_a_demand_reaction_is_never_safe(client: TestClient) -> None:
    out = _post(client, _body(size=9, use_elasticity=False))
    xs = [v["value"] for v in out["x"]["values"]]
    seen = {"price_changed": 0, "price_unchanged_safe": 0}
    for c in out["cells"]:
        if xs[c["ix"]] != 0:
            seen["price_changed"] += 1
            assert not c["safe"]
            assert c["reliability"] in {"reaction_ignored", "extrapolated"}
        elif c["safe"]:
            seen["price_unchanged_safe"] += 1
            assert c["reliability"] == "in_observed_range"
    assert seen["price_changed"] and seen["price_unchanged_safe"]
    assert out["unidentified_groups"] == []
    codes = [n["code"] for n in out["notices"]]
    assert "elasticity_off" in codes and "unidentified_elasticity" not in codes


def test_a_price_change_that_the_data_do_not_identify_is_not_safe(client: TestClient) -> None:
    out = _post(client, _body(size=9))
    assert out["unidentified_groups"], "tier T is expected to have unmeasured groups"
    xs = [v["value"] for v in out["x"]["values"]]
    for c in out["cells"]:
        if xs[c["ix"]] != 0:
            assert c["reliability"] == "unidentified_elasticity" and not c["safe"]
        else:
            assert c["reliability"] == "in_observed_range"
    notice = next(n for n in out["notices"] if n["code"] == "unidentified_elasticity")
    assert notice["context"]["groups"] == out["unidentified_groups"]


def test_borders_mark_the_cells_next_to_a_sign_change(client: TestClient) -> None:
    out = _post(client, _body(size=9))
    nx = len(out["x"]["values"])
    ny = len(out["y"]["values"])
    inside = [
        [_profit(out["cells"][iy * nx + ix]) >= -SIGN_NOISE for ix in range(nx)] for iy in range(ny)
    ]
    for c in out["cells"]:
        ix, iy = c["ix"], c["iy"]
        expected = any(
            0 <= jx < nx and 0 <= jy < ny and inside[jy][jx] != inside[iy][ix]
            for jx, jy in ((ix - 1, iy), (ix + 1, iy), (ix, iy - 1), (ix, iy + 1))
        )
        assert c["borders"] == expected, (ix, iy)
    assert any(c["borders"] for c in out["cells"])


def _codes(out: dict[str, Any]) -> list[str]:
    return [n["code"] for n in out["notices"]]


def test_notices_follow_the_scenario(client: TestClient) -> None:
    price = {"lever": "price", "key": "SUV"}, {"lever": "price", "key": "ECON"}
    plain = _post(client, _body(*price))
    assert _codes(plain)[:2] == ["point_estimate", "interpolated_line"]
    assert "no_observed_range" not in _codes(plain)
    assert "elasticity_off" not in _codes(plain)
    assert "lever_outside_filter" not in _codes(plain)
    messages = {n["code"]: n["message"] for n in plain["notices"]}
    assert messages["point_estimate"].startswith("Every cell is a point estimate")
    assert (
        messages["interpolated_line"] == "The break-even line is interpolated between grid points."
    )

    assert "no_observed_range" in _codes(_post(client, _body()))  # costs on an axis
    assert "no_observed_range" in _codes(
        _post(client, _body(*price, levers={"fleet": {"*": 0.05}}))
    )
    assert "no_observed_range" not in _codes(
        _post(client, _body(*price, levers={"fleet": {"*": 0.0}}))
    )
    assert "elasticity_off" in _codes(_post(client, _body(*price, use_elasticity=False)))

    idle = _post(
        client,
        _body(
            {"lever": "price", "key": "ECON"},
            {"lever": "fleet", "key": "BR01"},
            filters={"class": ["SUV"]},
        ),
    )
    notice = next(n for n in idle["notices"] if n["code"] == "lever_outside_filter")
    assert "price:ECON" in notice["context"]["levers"]


def test_the_words_of_a_recommendation_are_not_used(client: TestClient) -> None:
    text = json.dumps(_post(client, _body())["notices"]).lower()
    for word in ("optimal", "best", "recommend"):
        assert word not in text


# ---- determinism ---------------------------------------------------------------------------


def test_the_same_request_gives_the_same_bytes(client: TestClient) -> None:
    body = _body(size=9, levers={"price": {"SUV": 0.02}})
    first = client.post(URL, json=body)
    second = client.post(URL, json=body)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert first.content != client.post(URL, json=_body(size=9)).content


def test_the_response_names_the_profile_the_months_and_the_output(client: TestClient) -> None:
    out = _post(client, _body())
    assert out["profile"] == "car_rental" and out["use_elasticity"] is True
    assert out["data_version"] and len(out["baseline_months"]) >= 1
    assert out["baseline_months"] == sorted(out["baseline_months"])
    assert {c["output"] for c in out["contours"]} == {"revenue", "profit"}
    assert out["output"] == "profit"
