"""Large and invalid JSON bodies: a short refusal that costs next to nothing (audit SEC-1)."""

from __future__ import annotations

import json
import tracemalloc
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from api.conftest import API
from kpitree.api.errors import MAX_PROBLEMS
from kpitree.api.routes.whatif import MAX_FILTER_VALUES
from kpitree.api.visitor import MAX_BODY

JSON = {"content-type": "application/json"}
MARK = "SENT-BY-THE-CLIENT"


def _post(client: TestClient, route: str, body: str) -> Response:
    return client.post(f"{API}{route}", content=body.encode(), headers=JSON)


def _peak(work: Callable[[], Response]) -> tuple[Response, int]:
    """The answer and the most memory that Python objects took meanwhile."""
    tracemalloc.start()
    try:
        return work(), tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize(
    "route", ["/whatif/simulate", "/whatif/surface", "/whatif/goal-seek", "/whatif/scenarios"]
)
def test_the_body_of_the_audit_is_refused_unread(client: TestClient, route: str) -> None:
    """666 KB of wrong filter values were 332,000 errors: 25.5 MB and a second without answers."""
    body = '{"filters":{"c":[' + ",".join(["1"] * 333_000) + "]}}"
    assert 660_000 < len(body) < 670_000
    response, peak = _peak(lambda: _post(client, route, body))
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"
    assert len(response.content) < 1_000
    assert peak < 8 * 2**20


BODIES: dict[str, Any] = {
    "values of a filter": {"filters": {"c": [1] * 20_000}},
    "values of a lever": {"levers": {"p": {f"{MARK}{i}": MARK for i in range(1_200)}}},
    "names": {"filters": {f"{i:x}": 1 for i in range(6_000)}},
    "one long name": {"filters": {MARK * 3_000: 1}},
    "one long value": {"use_elasticity": MARK * 3_000},
}


@pytest.mark.parametrize("name", BODIES)
def test_an_invalid_body_gets_a_short_answer(client: TestClient, name: str) -> None:
    body = json.dumps(BODIES[name], separators=(",", ":"))
    assert 36_000 < len(body) <= MAX_BODY
    response, peak = _peak(lambda: _post(client, "/whatif/simulate", body))
    assert response.status_code == 422, response.text[:200]
    assert len(response.content) < 10_000
    assert peak < 24 * 2**20
    answer = response.json()
    assert answer["code"] == "validation_error"
    errors = answer["details"]["errors"]
    assert 1 <= len(errors) <= MAX_PROBLEMS
    assert answer["details"]["total"] >= len(errors)
    assert all(set(e) == {"where", "problem"} for e in errors)


def test_a_refusal_never_repeats_what_was_sent(client: TestClient) -> None:
    secret = {"email": MARK, "password": [MARK]}
    response = client.post(f"{API}/auth/login", json=secret)
    assert response.status_code == 422
    assert MARK not in response.text and "input" not in response.text


def test_the_number_of_all_problems_is_named(client: TestClient) -> None:
    levers = {"price": {f"k{i}": "x" for i in range(57)}}
    details = client.post(f"{API}/whatif/simulate", json={"levers": levers}).json()["details"]
    assert details["total"] == 57 and len(details["errors"]) == MAX_PROBLEMS
    assert details["errors"][0]["where"] == "body.levers.price.k0"


def test_a_long_filter_stops_at_the_first_value_over(client: TestClient) -> None:
    body = {"filters": {"class": [1] * (MAX_FILTER_VALUES + 1)}}
    details = client.post(f"{API}/whatif/simulate", json=body).json()["details"]
    assert details["total"] == 1
    assert details["errors"][0]["where"] == "body.filters.class"


def test_a_body_at_the_limit_is_read(client: TestClient) -> None:
    padded = json.dumps({"levers": {}}).ljust(MAX_BODY)
    assert _post(client, "/whatif/simulate", padded).status_code == 200
    assert _post(client, "/whatif/simulate", padded + " ").status_code == 413
