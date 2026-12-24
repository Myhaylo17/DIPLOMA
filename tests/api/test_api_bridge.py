"""``GET /decomposition/bridge``: both profiles, keys, totals and errors."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.conftest import API
from kpitree.api.app import create_app
from kpitree.common.settings import Settings
from kpitree.etl.flat import FlatResult

BRIDGE = f"{API}/decomposition/bridge"


@pytest.fixture
def both(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Iterator[TestClient]:
    cfg = two_profiles[0].model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as client:
        yield client


def _get(client: TestClient, url: str, **params: Any) -> Any:
    r = client.get(url, params=params)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("profile", ["car_rental", "hotel_bookings"])
def test_steps_share_values_and_keys_with_the_decomposition(both: TestClient, profile: str) -> None:
    span = _get(both, f"{API}/meta/schema", profile=profile)["data_span"]
    body = _get(
        both,
        BRIDGE,
        profile=profile,
        period_from=span["first_month"],
        period_to=span["months_end"],
    )
    assert body["steps"]
    for s in body["steps"]:
        pair = _get(
            both,
            f"{API}/decomposition",
            profile=profile,
            base_from=s["base"]["start"],
            base_to=s["base"]["end"],
            period_from=s["comparison"]["start"],
            period_to=s["comparison"]["end"],
        )
        steps = {x["id"]: x["value"] for x in pair["steps"]}
        assert s["entry_exit"] == steps.pop("entry_exit")  # the value and the explain key
        assert s["effects"] == steps
        for name in ("base_value", "comparison_value", "change", "residual"):
            assert s[name] == pair[name]
    totals = body["totals"]
    first, last = body["steps"][0], body["steps"][-1]
    assert totals["change"]["value"] == pytest.approx(
        last["comparison_value"]["value"] - first["base_value"]["value"], abs=0.005
    )


def test_every_total_can_be_explained(client: TestClient) -> None:
    body = _get(client, BRIDGE, metric_id="profit")
    t = body["totals"]
    nums = [t["base_value"], t["comparison_value"], t["change"], t["residual"], t["entry_exit"]]
    for num in [*nums, *t["effects"].values()]:
        e = _get(client, f"{API}/lineage/explain/{num['explain_key']}")
        assert e["value"] == num["value"] and e["unit"] == "money"
    assert any("two-period" in n for n in e["notes"])


def test_the_default_is_the_last_year(client: TestClient) -> None:
    span = _get(client, f"{API}/meta/schema")["data_span"]
    body = _get(client, BRIDGE)
    assert body["step"] == "mom" and body["period"]["end"] == span["months_end"]
    assert len(body["steps"]) + len(body["omitted"]) <= 12


@pytest.mark.parametrize(
    "params",
    [
        {"period_from": "2025-01-01"},
        {"period_from": "2001-01-01", "period_to": "2025-01-01"},
        {"step": "weekly"},
        {"metric_id": "nope"},
        {"filters": '{"nope": ["x"]}'},
    ],
)
def test_bad_requests(client: TestClient, params: dict[str, str]) -> None:
    r = client.get(BRIDGE, params=params)
    assert r.status_code == 422 and r.json()["code"]


@pytest.mark.parametrize(
    ("key", "status"),
    [
        ("bridge:m=profit:n=total.change:p=car_rental", 422),
        ("bridge:m=profit:p=car_rental:r=2025-01-01..2025-03-01:s=x:n=total.change", 422),
        ("bridge:m=profit:p=car_rental:n=total.change", 422),
    ],
)
def test_bad_keys(client: TestClient, key: str, status: int) -> None:
    assert client.get(f"{API}/lineage/explain/{key}").status_code == status
