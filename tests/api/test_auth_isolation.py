"""Own data sets need an account and are seen by their owner only (ADR-0028)."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _auth import as_user
from _ingest import API, csv_bytes, error_of, ingest_settings, loaded, rows, start, upload, uploaded
from kpitree.api.app import create_app
from kpitree.api.visitor import MAX_BODY
from kpitree.api.worker_process import child_env
from kpitree.auth.settings import AuthSettings
from kpitree.common.settings import Settings

MISSING = f"ws_{'0' * 12}"


class World:
    """Ann has a workspace, a scenario in it, an upload and a job; Bob has nothing."""

    def __init__(self, app: FastAPI, ann: TestClient) -> None:
        self.app, self.ann = app, ann
        self.bob, self.guest = as_user(app, "bob"), TestClient(app)
        self.workspace = loaded(ann, "ann.csv", csv_bytes(rows(14)), workspace="Ann's sales")
        self.upload = uploaded(ann, "next.csv", csv_bytes(rows()))
        with closing(sqlite3.connect(app.state.kpitree.settings.app_state_db)) as con:
            ((self.job,),) = con.execute("SELECT job_id FROM ingest_jobs").fetchall()
        overview = ann.get(f"{API}/overview", params={"profile": self.workspace}).json()
        self.keys = sorted(_explain_keys(overview))


def _explain_keys(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("explain_key"), str):
            yield node["explain_key"]
        for value in node.values():
            yield from _explain_keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from _explain_keys(value)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    app = create_app(ingest_settings(tmp_path_factory.mktemp("world")))
    with as_user(app, "ann") as ann:
        yield World(app, ann)


def _ids(client: TestClient) -> list[str]:
    return [w["id"] for w in client.get(f"{API}/workspaces").json()["workspaces"]]


def test_everybody_sees_the_built_in_data_and_their_own(world: World) -> None:
    assert _ids(world.ann) == ["car_rental", world.workspace]
    assert _ids(world.bob) == _ids(world.guest) == ["car_rental"]


def _scoped(app: FastAPI) -> list[tuple[str, str]]:
    """Every operation that takes a profile."""
    return [
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
        if any(p["name"] == "profile" for p in operation.get("parameters", []))
    ]


def test_every_route_with_a_profile_hides_what_belongs_to_somebody_else(world: World) -> None:
    routes = _scoped(world.app)
    assert len(routes) >= 20
    for method, path in routes:
        url = path.replace("{scenario_id}", "x").replace("{metric_id}", "x")
        assert "{" not in url, url
        answers = {}
        for name, client in (("bob", world.bob), ("guest", world.guest)):
            for profile in (world.workspace, MISSING):
                answer = client.request(method, url, params={"profile": profile}, json={})
                answers[name, profile] = (answer.status_code, answer.json()["code"])
                assert "Ann" not in answer.text, url
        # The same answer as for an id that never existed.
        for name in ("bob", "guest"):
            assert answers[name, world.workspace] == answers[name, MISSING], url
        assert answers["bob", world.workspace][0] in (404, 422), (url, answers)


def test_an_explain_key_opens_nothing_for_others(world: World) -> None:
    assert world.keys
    for key in world.keys[:3]:
        assert world.workspace in key
        url = f"{API}/lineage/explain/{quote(key, safe='')}"
        assert world.ann.get(url).status_code == 200
        for client in (world.bob, world.guest):
            assert error_of(client.get(url), 404)["code"] == "unknown_profile"


def test_a_guest_is_asked_to_sign_in(world: World) -> None:
    guest = world.guest
    body = {"upload_id": world.upload["upload_id"], "workspace_name": "x", "column_mapping": {}}
    answers = [
        upload(guest, "a.csv", csv_bytes(rows())),
        guest.post(f"{API}/ingest/run", json=body),
        guest.get(f"{API}/ingest/jobs/{world.job}"),
        guest.delete(f"{API}/workspaces/{world.workspace}"),
        guest.delete(f"{API}/workspaces/car_rental"),
    ]
    assert [error_of(a, 401)["code"] for a in answers] == ["sign_in_required"] * 5
    for route in ("limits", "sample"):
        assert guest.get(f"{API}/ingest/{route}").status_code == 200


def test_another_user_can_neither_use_nor_delete(world: World) -> None:
    bob = world.bob
    assert error_of(bob.get(f"{API}/ingest/jobs/{world.job}"), 404)["code"] == "unknown_job"
    assert error_of(start(bob, world.upload, "Mine"), 404)["code"] == "unknown_upload"
    refused = bob.delete(f"{API}/workspaces/{world.workspace}")
    assert error_of(refused, 404)["code"] == "unknown_workspace"
    assert refused.json()["message"] == bob.delete(f"{API}/workspaces/{MISSING}").json()["message"]
    assert world.workspace in _ids(world.ann)
    health = world.ann.get(f"{API}/health", params={"profile": world.workspace}).json()
    assert health["status"] == "ok"


def test_a_name_says_nothing_about_the_data_of_others(world: World) -> None:
    up = uploaded(world.bob, "Ann's sales.csv", csv_bytes(rows()))
    assert up["suggested_name"] == "Ann's sales"
    job = start(world.bob, up, "Ann's sales")
    assert job.status_code == 202
    again = uploaded(world.ann, "Ann's sales.csv", csv_bytes(rows()))
    assert again["suggested_name"] == "Ann's sales 2"
    refused = error_of(start(world.ann, again, "ANN'S SALES"), 409)
    assert refused["code"] == "duplicate_workspace_name"


def test_uploads_of_one_person_do_not_block_another(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_max_uploads=2, ingest_max_uploads_total=3)
    app = create_app(cfg)
    with as_user(app, "ann") as ann:
        bob, eve = as_user(app, "bob"), as_user(app, "eve")
        mine = [uploaded(ann, "a.csv", csv_bytes(rows()))["upload_id"] for _ in range(2)]
        for name in mine:  # old enough to be taken for abandoned
            description = cfg.uploads_dir / name / "upload.json"
            os.utime(description, (time.time() - 1000,) * 2)
        uploaded(bob, "b.csv", csv_bytes(rows()))
        refused = upload(eve, "e.csv", csv_bytes(rows()))
        assert error_of(refused, 429)["code"] == "too_many_uploads"
        assert all((cfg.uploads_dir / name).is_dir() for name in mine)
        uploaded(ann, "c.csv", csv_bytes(rows()))  # takes the place of her own oldest one
        assert sum((cfg.uploads_dir / name).is_dir() for name in mine) == 1


def test_the_limits_count_per_person_and_for_the_server(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_max_workspaces=1, ingest_max_workspaces_total=2)
    app = create_app(cfg)
    with as_user(app, "ann") as ann:
        bob, eve = as_user(app, "bob"), as_user(app, "eve")
        # One event loop, as on a server. A client of its own ends its loop with every answer, and
        # with it a job whose thread has not begun yet.
        bob.portal = ann.portal
        for client in (ann, bob):
            loaded(client, "a.csv", csv_bytes(rows()))
        for client, words in ((ann, "You already have 1"), (eve, "no room")):
            answer = start(client, uploaded(client, "b.csv", csv_bytes(rows())), "B")
            body = error_of(answer, 409)
            assert body["code"] == "too_many_workspaces" and words in body["message"]


OLD = """
CREATE TABLE workspaces (workspace_id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL,
  status TEXT NOT NULL, source_file TEXT NOT NULL, run_id TEXT, rows_passed INTEGER,
  rows_quarantined INTEGER, created_at TEXT NOT NULL);
CREATE UNIQUE INDEX workspaces_name ON workspaces (name_key) WHERE status <> 'deleting';
CREATE TABLE ingest_jobs (job_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
  workspace_name TEXT NOT NULL, status TEXT NOT NULL, stage TEXT, rows_in INTEGER,
  rows_passed INTEGER, rows_quarantined INTEGER, rows_warned INTEGER,
  by_rule_json TEXT NOT NULL DEFAULT '[]', notes_json TEXT NOT NULL DEFAULT '[]', error_code TEXT,
  error_message TEXT, created_at TEXT NOT NULL, finished_at TEXT);
INSERT INTO workspaces VALUES ('ws_111111111111', 'Old', 'old', 'ready', 'old.csv', 'r', 1, 0,
  '2026-01-01T00:00:00+00:00');
INSERT INTO ingest_jobs (job_id, workspace_id, workspace_name, status, created_at)
  VALUES ('job_1', 'ws_111111111111', 'Old', 'succeeded', '2026-01-01T00:00:00+00:00');
"""


def test_a_state_file_from_before_the_accounts(tmp_path: Path) -> None:
    """Its workspaces belong to nobody: they stay on the disk, and no one is shown them."""
    cfg = ingest_settings(tmp_path)
    cfg.app_state_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cfg.app_state_db)) as con:
        con.executescript(OLD)
    app = create_app(cfg)
    assert _ids(TestClient(app)) == ["car_rental"]  # read before the first start
    with as_user(app) as client:
        assert _ids(client) == ["car_rental"]
        old = client.get(f"{API}/health", params={"profile": "ws_111111111111"})
        assert old.status_code == 404
        assert client.get(f"{API}/ingest/jobs/job_1").status_code == 404
        assert client.delete(f"{API}/workspaces/ws_111111111111").status_code == 404
        loaded(client, "a.csv", csv_bytes(rows()), workspace="Old")
    with closing(sqlite3.connect(cfg.app_state_db)) as con:
        assert con.execute("SELECT count(*) FROM workspaces").fetchone() == (2,)


def test_ordinary_requests_are_small(world: World) -> None:
    big = {"content": b"x" * (MAX_BODY + 1), "headers": {"content-type": "application/json"}}
    url = f"{API}/auth/otp/request"
    assert error_of(world.guest.post(url, **big), 413)["code"] == "request_too_large"
    chunks: dict[str, Any] = {"content": iter([b"{", b"}"])}
    assert error_of(world.guest.post(url, **chunks), 411)["code"] == "length_required"


def test_the_worker_gets_no_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in AuthSettings.model_fields:
        monkeypatch.setenv(name.upper(), "hidden")
    env = child_env(Settings(), tmp_path)
    assert "hidden" not in env.values()
