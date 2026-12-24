"""``GET /audit/release-diff``: statuses, keys that explain themselves, errors, both profiles."""

from __future__ import annotations

import os
import shutil
import statistics
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _releases import OLD, World, altered, variant
from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from api.conftest import API, api_settings
from kpitree.api.app import create_app
from kpitree.common.releases import archived_versions, releases_dir
from kpitree.etl.flat import run_flat
from kpitree.metrics.bridge import shift_month

URL = f"{API}/audit/release-diff"


@pytest.fixture
def client(world: World, tmp_path: Path) -> Iterator[TestClient]:
    cfg = api_settings(world.settings).model_copy(
        update={"app_state_db": tmp_path / "state" / "app_state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        yield c


def _get(client: TestClient, **params: Any) -> Any:
    r = client.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _explain(client: TestClient, key: str) -> Any:
    r = client.get(f"{API}/lineage/explain/{key}")
    assert r.status_code == 200, r.text
    return r.json()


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


def test_one_release_has_no_numbers(client: TestClient, world: World) -> None:
    body = _get(client, metric_id="profit")
    assert body["status"] == "single_release" and body["diff"] is None and body["message"]
    assert body["base_version"] is None and body["notices"] == []
    assert [(r["version"], r["live"]) for r in body["releases"]] == [(world.live_version, True)]
    assert body["data_version"] == world.live_version
    assert body["metric_label"] == "Profit" and body["unit"] == "money"
    assert list(_nums(body)) == []


def test_two_releases_are_compared(client: TestClient, world: World) -> None:
    old = variant(world, OLD, altered(world))
    body = _get(client, metric_id="revenue")
    assert body["status"] == "compared" and body["message"] is None
    assert body["base_version"] == old and body["profile"] == "car_rental"
    assert [r["live"] for r in body["releases"]] == [True, False]
    assert body["releases"][1]["published_at"] and body["releases"][1]["as_of"]
    d = body["diff"]
    assert d["new_months"] == [world.months[0].isoformat()]
    assert d["dropped_months"] == [shift_month(world.months[-1], 1).isoformat()]
    assert d["shared_months"]["value"] == len(d["months"]) == len(world.months) - 1
    assert d["revised_months"]["value"] == sum(m["revised"] for m in d["months"]) == 3
    assert {m["id"] for m in d["metrics"]} == {
        "revenue",
        "variable_costs",
        "fixed_costs",
        "profit",
    }
    assert abs(d["residual"]["value"]) < 1e-6
    assert d["effects"][-1]["kind"] == "entry_exit"
    assert {e["kind"] for e in d["effects"][:-1]} == {"factor"}
    assert [b["dimension"] for b in d["by_dimension"]] == ["class", "branch"]
    assert 0 < len(d["segments"]) <= 10
    assert "BRX" in {r["value"] for r in d["by_dimension"][1]["rows"]}
    assert {n["code"] for n in body["notices"]} <= {"different_run"}


def test_the_default_base_is_the_resolved_one_and_is_in_every_key(
    client: TestClient,
    world: World,
) -> None:
    old = variant(world, OLD, altered(world))
    by_default = _get(client, metric_id="revenue")
    explicit = _get(client, metric_id="revenue", base_version=old)
    assert by_default == explicit
    keys = [n["explain_key"] for _, n in _nums(by_default)]
    assert keys and all(f":v={old}:" in k and k.startswith("release:") for k in keys)
    assert all(":p=car_rental:" in k for k in keys)


def test_every_number_explains_itself_in_its_unit(client: TestClient, world: World) -> None:
    old = variant(world, OLD, altered(world))
    body = _get(client, metric_id="profit")
    nums = list(_nums(body))
    assert len(nums) > 50
    for path, num in nums:
        e = _explain(client, num["explain_key"])
        counted = path[-1] in ("shared_months", "revised_months")
        assert e["value"] == num["value"], path
        assert e["unit"] == ("count" if counted else "money"), path
        assert e["data_version"] == world.live_version
    e = _explain(client, body["diff"]["change"]["explain_key"])
    assert [q["name"] for q in e["queries"]] == [
        f"base_release_{old}",
        f"live_release_{world.live_version}",
    ]
    assert all(q["sql"].count("$") >= 1 and "parameters" in q for q in e["queries"])
    inputs = {i["label"]: i["value"] for i in e["inputs"]}
    assert inputs["Archived release"] == old and inputs["Live release"] == world.live_version
    assert inputs["Archived run"] and inputs["Live as of"]
    assert any("archived copy" in n for n in e["notes"])
    assert [s["id"] for s in e["lineage"]][-1] == "gold_kpi_agg"


def test_a_month_narrows_the_answer_and_stays_in_the_key(client: TestClient, world: World) -> None:
    variant(world, OLD, altered(world))
    month = world.months[1].isoformat()
    body = _get(client, metric_id="revenue", month=month)
    d = body["diff"]
    assert body["month"] == month and d["change"]["value"] == 0.0
    assert len(d["months"]) == len(world.months) - 1  # months and metrics ignore `month`
    assert all(s["month"] == month for s in d["segments"])
    for _, num in _nums(body):
        assert f":mo={month}:" in num["explain_key"]
        assert _explain(client, num["explain_key"])["value"] == num["value"]


def test_filters_reach_both_queries_and_the_key(client: TestClient, world: World) -> None:
    variant(world, OLD, altered(world))
    body = _get(client, metric_id="revenue", filters='{"branch": ["BRX"]}')
    assert body["diff"]["revised_months"]["value"] == 1
    key = body["diff"]["change"]["explain_key"]
    assert ":f=branch@BRX:" in key
    e = _explain(client, key)
    assert e["value"] == body["diff"]["change"]["value"]
    assert all(q["parameters"]["f_branch"] == ["BRX"] for q in e["queries"])


def test_a_changed_cost_alone_revises_profit_and_not_revenue(
    client: TestClient, world: World
) -> None:
    variant(world, OLD, altered(world))
    months = {
        metric: [m["revised"] for m in _get(client, metric_id=metric)["diff"]["months"]]
        for metric in ("revenue", "profit")
    }
    assert months["revenue"][3] is False and months["profit"][3] is True


@pytest.mark.parametrize(
    "version", ["nope", "../../analytic", "..%2F..%2Fanalytic", "A" * 16, "0" * 16]
)
def test_an_unknown_version_is_422_and_no_path_is_made(
    client: TestClient,
    world: World,
    version: str,
) -> None:
    variant(world, OLD, [])
    before = sorted(releases_dir(world.live).iterdir())
    r = client.get(URL, params={"base_version": version})
    assert r.status_code == 422 and r.json()["code"] == "unknown_release"
    assert r.json()["trace_id"] and "version" in r.json()["details"]
    assert sorted(releases_dir(world.live).iterdir()) == before
    live = client.get(URL, params={"base_version": world.live_version})
    assert live.status_code == 422 and live.json()["code"] == "unknown_release"


def test_a_request_that_cannot_be_served_is_422(client: TestClient, world: World) -> None:
    variant(world, OLD, altered(world))
    bad: list[tuple[dict[str, str], str]] = [
        ({"month": world.months[1].replace(day=9).isoformat()}, "invalid_request"),
        ({"month": world.months[0].isoformat()}, "invalid_request"),
        ({"month": "9999-12-01"}, "invalid_request"),  # its end is not a date (audit A7-01)
        ({"month": "2025-13-01"}, "validation_error"),
        ({"metric_id": "nope"}, "unknown_metric"),
        ({"filters": "[1]"}, "invalid_filters"),
        ({"filters": '{"nope": ["x"]}'}, "invalid_request"),
    ]
    for params, code in bad:
        r = client.get(URL, params=params)
        assert (r.status_code, r.json()["code"]) == (422, code), params


def test_a_key_of_a_release_that_is_gone_is_422(client: TestClient, world: World) -> None:
    old = variant(world, OLD, altered(world))
    key = _get(client, metric_id="revenue")["diff"]["change"]["explain_key"]
    live_key = key.replace(f"v={old}", f"v={world.live_version}")
    r = client.get(f"{API}/lineage/explain/{live_key}")
    assert (r.status_code, r.json()["code"]) == (422, "unknown_release")
    (releases_dir(world.live) / f"{old}.duckdb").unlink()
    r = client.get(f"{API}/lineage/explain/{key}")
    assert (r.status_code, r.json()["code"]) == (422, "unknown_release")


def test_keys_that_are_not_ours_are_refused(client: TestClient, world: World) -> None:
    old = variant(world, OLD, altered(world))
    key = _get(client, metric_id="revenue")["diff"]["change"]["explain_key"]
    other = client.get(f"{API}/lineage/explain/{key.replace('n=total.change', 'n=total.nothing')}")
    assert (other.status_code, other.json()["code"]) == (404, "unknown_node")
    assert client.get(f"{API}/lineage/explain/{key.replace(f':v={old}', '')}").status_code == 422
    month = client.get(f"{API}/lineage/explain/{key.replace(':n=', ':mo=2025-99-01:n=')}")
    assert month.status_code == 422


def test_no_published_database_is_503(world: World, tmp_path: Path) -> None:
    cfg = api_settings(make_settings(tmp_path / "empty")).model_copy(
        update={"app_state_db": tmp_path / "state.sqlite"}
    )
    with TestClient(create_app(cfg)) as c:
        r = c.get(URL)
    assert r.status_code == 503 and r.json()["code"] == "data_unavailable"


def test_no_handle_stays_after_a_request(client: TestClient, world: World) -> None:
    old = variant(world, OLD, altered(world))
    body = _get(client)
    client.get(URL, params={"base_version": "nope"})
    client.get(URL, params={"month": "2020-01-01"})
    _explain(client, body["diff"]["change"]["explain_key"])
    spare = world.live.with_name("spare.duckdb")
    shutil.copyfile(world.pristine, spare)
    os.replace(spare, world.live)
    (releases_dir(world.live) / f"{old}.duckdb").unlink()


def test_the_flat_profile_compares_its_own_releases(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "hotel").model_copy(
        update={"profiles_dir": PROFILES, "registry_path": REGISTRY}
    )
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    cfg = settings.model_copy(update={"app_state_db": tmp_path / "state.sqlite"})
    with TestClient(create_app(cfg)) as c:
        once = c.get(URL, params={"profile": FLAT_PROFILE}).json()
        assert once["status"] == "single_release" and once["metric_id"] == "revenue"
        text = FLAT_CSV.read_text(encoding="utf-8")
        fixed = tmp_path / "b" / "flat_bookings.csv"
        fixed.parent.mkdir()
        old = "City Hotel,0,10,2016,June,3,0,2,2,0,0,A,110.00"
        fixed.write_text(text.replace(old, old.replace("110.00", "120.00")), encoding="utf-8")
        second = run_flat(FLAT_PROFILE, fixed, settings=settings)
        r = c.get(URL, params={"profile": FLAT_PROFILE})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "compared" and body["base_version"] == first.content_hash[:16]
        assert body["data_version"] == second.content_hash[:16]
        d = body["diff"]
        assert d["change"]["value"] == 20.0 and d["revised_months"]["value"] == 1
        assert [m["revised"] for m in d["months"]] == [False, True]
        assert {e["id"]: e["value"]["value"] for e in d["effects"]}["price"] == pytest.approx(20.0)
        for _, num in _nums(body):
            e = _explain(c, num["explain_key"])
            assert e["value"] == num["value"] and e["unit"] in ("money", "count")
        assert list(archived_versions(second.database)) == [first.content_hash[:16]]
        assert archived_versions(settings.analytic_db) == {}


def test_twelve_archives_are_listed_and_timed(client: TestClient, world: World) -> None:
    for i in range(12):
        variant(
            world,
            f"{i + 16:02x}" * 32,
            altered(world) if i % 3 == 0 else [],
            mtime=1_700_000_000 + 1000 * i,
        )
    assert len(archived_versions(world.live)) == 12
    body = _get(client, metric_id="profit")
    assert body["status"] == "compared" and len(body["releases"]) == 13
    stamps = [r["published_at"] for r in body["releases"]]
    assert stamps == sorted(stamps, reverse=True)
    spent = []
    for _ in range(20):
        start = time.perf_counter()
        assert client.get(URL, params={"metric_id": "profit"}).status_code == 200
        spent.append((time.perf_counter() - start) * 1000)
    single = []
    for _ in range(20):
        start = time.perf_counter()
        assert client.get(f"{API}/meta/schema").status_code == 200
        single.append((time.perf_counter() - start) * 1000)
    print(
        f"\nrelease-diff, 12 archives, tier T: median {statistics.median(spent):.0f} ms, "
        f"max {max(spent):.0f} ms; /meta/schema median {statistics.median(single):.0f} ms"
    )
