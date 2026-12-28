"""``PATCH`` and ``DELETE /whatif/scenarios/{id}`` and the rules of a scenario name (A-030)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

URL = f"{API}/whatif/scenarios"
BAD_NAMES = {
    "": "validation_error",
    "x" * 81: "validation_error",
    "   ": "invalid_request",
    "\t": "invalid_request",
    "a\nb": "invalid_request",
    "a\x00b": "invalid_request",
    "a\x7f": "invalid_request",
    f"a{chr(0x2028)}b": "invalid_request",
}


def _save(client: TestClient, name: str) -> dict[str, Any]:
    r = client.post(URL, json={"name": name, "levers": {"price": {"*": 0.04}}})
    assert r.status_code == 201, r.text
    saved: dict[str, Any] = r.json()
    return saved


def _names(client: TestClient) -> list[str]:
    return [s["name"] for s in client.get(URL).json()["scenarios"]]


def _rows(client: TestClient) -> list[tuple[Any, ...]]:
    path = client.app.state.kpitree.settings.app_state_db  # type: ignore[attr-defined]
    with closing(sqlite3.connect(path)) as con:
        return con.execute(
            "SELECT rowid, scenario_id, profile, data_version, levers_json, use_elasticity, "
            "filters_json, results_json, created_at FROM scenarios ORDER BY rowid"
        ).fetchall()


def _check_error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert set(body) == {"code", "message", "trace_id", "details"} and body["code"] == code
    assert body["trace_id"] == response.headers["X-Trace-Id"] != "untraced"
    return body


def _statuses_at_once(calls: list[Callable[[], Any]]) -> list[int]:
    gate = Barrier(len(calls))

    def run(call: Callable[[], Any]) -> int:
        gate.wait()
        return int(call().status_code)

    with ThreadPoolExecutor(len(calls)) as pool:
        return sorted(pool.map(run, calls))


def test_rename_keeps_the_stored_result_the_version_and_the_order(client: TestClient) -> None:
    first, second = _save(client, "A"), _save(client, "B")
    rows = _rows(client)
    r = client.patch(f"{URL}/{first['id']}", json={"name": "  Ціна +4 %  "})
    assert r.status_code == 200, r.text
    assert r.json() == {**first, "name": "Ціна +4 %"}
    assert _rows(client) == rows  # every column but the name, byte for byte
    assert client.get(URL).json()["scenarios"] == [r.json(), second]


def test_rename_conflicts_with_another_scenario_but_not_with_itself(client: TestClient) -> None:
    first, _ = _save(client, "A"), _save(client, "B")
    body = _check_error(
        client.patch(f"{URL}/{first['id']}", json={"name": " B "}), 409, "scenario_name_exists"
    )
    assert body["details"] == {"name": "B"}
    assert _names(client) == ["A", "B"]
    assert client.patch(f"{URL}/{first['id']}", json={"name": "A"}).json() == first


def test_delete_answers_204_without_a_body_and_frees_the_name(client: TestClient) -> None:
    first = _save(client, "A")
    _save(client, "B")
    r = client.delete(f"{URL}/{first['id']}")
    assert r.status_code == 204 and r.content == b"" and r.headers["X-Trace-Id"]
    assert _names(client) == ["B"]
    _check_error(client.delete(f"{URL}/{first['id']}"), 404, "unknown_scenario")
    assert _save(client, "A")["id"] != first["id"]


def test_an_unknown_id_is_404(client: TestClient) -> None:
    _save(client, "A")
    for scenario_id in ("nope", "%27%20OR%201%3D1%20--"):
        url = f"{URL}/{scenario_id}"
        _check_error(client.patch(url, json={"name": "Z"}), 404, "unknown_scenario")
        _check_error(client.delete(url), 404, "unknown_scenario")
    assert _names(client) == ["A"]


@pytest.mark.parametrize(("name", "code"), BAD_NAMES.items())
def test_save_and_rename_refuse_the_same_names(client: TestClient, name: str, code: str) -> None:
    saved = _save(client, "A")
    _check_error(client.patch(f"{URL}/{saved['id']}", json={"name": name}), 422, code)
    _check_error(client.post(URL, json={"name": name, "levers": {}}), 422, code)
    assert _names(client) == ["A"]


def test_a_name_that_is_not_text_is_422(client: TestClient) -> None:
    saved = _save(client, "A")
    url = f"{URL}/{saved['id']}"
    for body in ('{"name": "\\ud800"}', '{"name": 1}', '{"name": null}', "{}", "[", ""):
        r = client.patch(url, content=body, headers={"Content-Type": "application/json"})
        _check_error(r, 422, "validation_error")
    assert _names(client) == ["A"]


def test_a_name_of_80_characters_is_accepted(client: TestClient) -> None:
    saved = _save(client, "A")
    r = client.patch(f"{URL}/{saved['id']}", json={"name": "я" * 80})
    assert r.status_code == 200 and r.json()["name"] == "я" * 80


def test_a_data_set_has_room_for_so_many_scenarios(api_cfg: Settings, tmp_path: Path) -> None:
    changes = {"app_state_db": tmp_path / "state.sqlite", "max_scenarios": 2}
    with TestClient(create_app(api_cfg.model_copy(update=changes))) as client:
        first = _save(client, "A")
        _save(client, "B")
        full = client.post(URL, json={"name": "C", "levers": {}})
        _check_error(full, 409, "too_many_scenarios")
        assert client.delete(f"{URL}/{first['id']}").status_code == 204
        _save(client, "C")


def test_a_repeated_filter_value_is_stored_once(client: TestClient) -> None:
    dimension = client.get("/api/v1/meta/schema").json()["dimensions"][0]
    name, value = dimension["id"], dimension["values"][0]
    body = {"name": "A", "levers": {}, "filters": {name: [value] * 5000}}
    saved = client.post(URL, json=body)
    assert saved.status_code == 201 and saved.json()["filters"] == {name: [value]}
    many = {**body, "name": "B", "filters": {name: [f"made up {n}" for n in range(5000)]}}
    assert client.post(URL, json=many).status_code == 422
    assert _names(client) == ["A"]


def test_a_scenario_of_another_profile_is_unknown(
    two_profiles: tuple[Settings, FlatResult], tmp_path: Path
) -> None:
    cfg = two_profiles[0].model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as client:
        saved = _save(client, "A")
        url, other = f"{URL}/{saved['id']}", {"profile": "hotel_bookings"}
        _check_error(client.patch(url, json={"name": "Z"}, params=other), 404, "unknown_scenario")
        _check_error(client.delete(url, params=other), 404, "unknown_scenario")
        assert client.get(URL).json()["scenarios"] == [saved]


@pytest.fixture
def origin(api_cfg: Settings) -> Iterator[str]:
    yield api_cfg.cors_origin_list[0]


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_a_browser_may_rename_and_delete(client: TestClient, origin: str, method: str) -> None:
    ask = {
        "Access-Control-Request-Method": method,
        "Access-Control-Request-Headers": "content-type",
    }
    ok = client.options(f"{URL}/x", headers={"Origin": origin, **ask})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == origin
    assert method in ok.headers["access-control-allow-methods"]
    evil = client.options(f"{URL}/x", headers={"Origin": "http://evil.example", **ask})
    assert evil.status_code == 400 and "access-control-allow-origin" not in evil.headers


def test_deletes_at_once_give_one_204_and_404(client: TestClient) -> None:
    url = f"{URL}/{_save(client, 'A')['id']}"
    assert _statuses_at_once([lambda: client.delete(url)] * 6) == [204] + [404] * 5


def test_renames_at_once_to_one_name_give_one_200_and_409(client: TestClient) -> None:
    ids = [_save(client, name)["id"] for name in ("A", "B", "C", "D")]
    calls = [lambda i=i: client.patch(f"{URL}/{i}", json={"name": "Z"}) for i in ids]
    assert _statuses_at_once(calls) == [200] + [409] * 3  # type: ignore[arg-type]
    assert _names(client).count("Z") == 1


def test_a_rename_and_a_delete_at_once_leave_no_500(client: TestClient) -> None:
    for i in range(5):
        url = f"{URL}/{_save(client, f'A{i}')['id']}"
        done = _statuses_at_once(
            [lambda u=url: client.delete(u), lambda u=url: client.patch(u, json={"name": "Z"})]  # type: ignore[misc]
        )
        assert done in ([200, 204], [204, 404])
        assert _names(client) == []
