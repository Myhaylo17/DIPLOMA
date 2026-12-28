"""Workspaces next to the built-in data sets: isolation, deletion, recovery and the worker."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _auth import as_user
from _ingest import (
    API,
    MAPPING,
    csv_bytes,
    error_of,
    finished,
    ingest_settings,
    loaded,
    rows,
    sha256,
    start,
    upload,
    uploaded,
)
from kpitree.api.app import create_app
from kpitree.api.openapi import render
from kpitree.api.worker_process import WorkerProcess, child_env
from kpitree.api.workspace_store import WorkspaceStore
from kpitree.api.workspaces import remove_tree
from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.contracts.worker import WorkerError
from kpitree.etl.flat import FlatResult

BASE_PAGES = (
    "/overview",
    "/decomposition",
    "/quality/summary",
    "/whatif/backtest",
    "/audit/pit",
    "/lineage/blast-radius",
    "/meta/schema",
    "/health",
)


def _listed(client: TestClient) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = client.get(f"{API}/workspaces").json()["workspaces"]
    return out


def _table(cfg: Settings, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(cfg.app_state_db)) as con:
        return con.execute(sql).fetchall()


@pytest.fixture
def cfg(tmp_path: Path) -> Settings:
    return ingest_settings(tmp_path)


@pytest.fixture
def client(cfg: Settings) -> Iterator[TestClient]:
    with as_user(create_app(cfg)) as c:
        yield c


# ---- the built-in data sets ------------------------------------------------------------------


@pytest.fixture
def published(two_profiles: tuple[Settings, FlatResult], tmp_path: Path) -> Settings:
    """Private copies of the tier-T database and the flat one."""
    source, _ = two_profiles
    cfg = ingest_settings(tmp_path)
    cfg.analytic_db.parent.mkdir(parents=True)
    for profile in ("car_rental", "hotel_bookings"):
        shutil.copyfile(source.analytic_path(profile), cfg.analytic_path(profile))
    return cfg


def test_the_base_data_set_is_not_touched_by_a_workspace(published: Settings) -> None:
    files = [published.analytic_path(p) for p in ("car_rental", "hotel_bookings")]
    before = [sha256(f) for f in files]
    with as_user(create_app(published)) as client:

        def answers() -> list[Any]:
            out = [client.get(f"{API}{p}").json() for p in BASE_PAGES]
            scenario = {"levers": {"price": {"SUV": 0.1}}}
            return [*out, client.post(f"{API}/whatif/simulate", json=scenario).json()]

        first = answers()
        ws = loaded(client, "mine.csv", csv_bytes(rows()))
        assert [w["id"] for w in _listed(client)] == ["car_rental", "hotel_bookings", ws]
        assert [w["kind"] for w in _listed(client)] == ["base", "builtin", "upload"]
        assert [w["readonly"] for w in _listed(client)] == [True, True, False]
        assert all(w["run_id"] for w in _listed(client))
        assert answers() == first
        assert client.delete(f"{API}/workspaces/{ws}").status_code == 204
        assert answers() == first
        for builtin in ("car_rental", "hotel_bookings"):
            refused = client.delete(f"{API}/workspaces/{builtin}")
            assert error_of(refused, 403)["code"] == "workspace_readonly"
        schema = client.get(f"{API}/meta/schema").json()
        assert [p["id"] for p in schema["profiles"]] == ["car_rental", "hotel_bookings"]
    assert [sha256(f) for f in files] == before


def test_reading_only_leaves_the_disk_alone(cfg: Settings, tmp_path: Path) -> None:
    app = create_app(cfg)
    render(app)
    assert list(tmp_path.iterdir()) == []
    with TestClient(app) as client:
        assert [w["id"] for w in _listed(client)] == ["car_rental"]
        assert client.get(f"{API}/ingest/sample").status_code == 200
        assert client.get(f"{API}/ingest/jobs/x").status_code == 401
        assert client.delete(f"{API}/workspaces/ws_{'0' * 12}").status_code == 401
    assert list(tmp_path.iterdir()) == []


# ---- names and limits ------------------------------------------------------------------------


def test_a_name_is_used_once_whatever_its_case(client: TestClient) -> None:
    first = loaded(client, "a.csv", csv_bytes(rows()), workspace="Крамниця Straße")
    up = uploaded(client, "a.csv", csv_bytes(rows()))
    for same in ("крамниця straße", " КРАМНИЦЯ  STRASSE ", "Крамниця\N{NO-BREAK SPACE}Straße"):
        body = error_of(start(client, up, same), 409)
        assert body["code"] == "duplicate_workspace_name"
    # The name of a built-in data set would make two entries of the list look alike.
    taken = error_of(start(client, up, "car rental (full)"), 409)
    assert taken["code"] == "duplicate_workspace_name"
    assert client.delete(f"{API}/workspaces/{first}").status_code == 204
    again = start(client, up, "крамниця straße")
    assert again.status_code == 202
    assert finished(client, again.json()["job_id"])["status"] == "succeeded"


def test_the_suggested_name_is_free(client: TestClient) -> None:
    loaded(client, "my_sales.csv", csv_bytes(rows()))
    assert uploaded(client, "my_sales.csv", csv_bytes(rows()))["suggested_name"] == "my sales 2"
    assert uploaded(client, ".csv.csv", csv_bytes(rows()))["suggested_name"]


def test_the_limits_answer_with_their_codes(tmp_path: Path) -> None:
    cfg = ingest_settings(
        tmp_path, ingest_max_workspaces=1, ingest_max_uploads=2, ingest_upload_ttl_seconds=2
    )
    with as_user(create_app(cfg)) as client:
        ups = [uploaded(client, f"{i}.csv", csv_bytes(rows())) for i in range(2)]
        assert error_of(upload(client, "x.csv", b"a,b\n1,2\n"), 429)["code"] == "too_many_uploads"
        job = start(client, ups[0], "One").json()
        full = error_of(start(client, ups[1], "Two"), 409)
        assert full["code"] == "too_many_workspaces"
        assert finished(client, job["job_id"])["status"] == "succeeded"
        time.sleep(2.1)
        assert error_of(start(client, ups[1], "Two"), 404)["code"] == "unknown_upload"
        assert upload(client, "x.csv", b"a,b\n1,2\n").status_code == 200  # the old one is gone


def test_a_full_queue_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ingest_settings(tmp_path, ingest_max_waiting_jobs=1)
    gate = threading.Event()
    run = WorkerProcess.run

    def slow(self: WorkerProcess, args: Any, *rest: Any) -> Any:
        if args[0] == "run":
            gate.wait(30)
        return run(self, args, *rest)

    monkeypatch.setattr(WorkerProcess, "run", slow)
    with as_user(create_app(cfg)) as client:
        ups = [uploaded(client, f"{i}.csv", csv_bytes(rows())) for i in range(3)]
        first = start(client, ups[0]).json()
        while client.get(f"{API}/ingest/jobs/{first['job_id']}").json()["status"] == "queued":
            time.sleep(0.01)
        second = start(client, ups[1]).json()
        assert error_of(start(client, ups[2]), 429)["code"] == "too_many_jobs"
        # An unfinished workspace is not a data set yet: not listed, not served, not deletable.
        ws = first["workspace_id"]
        assert ws not in [w["id"] for w in _listed(client)]
        page = client.get(f"{API}/overview", params={"profile": ws})
        assert error_of(page, 404)["code"] == "unknown_profile"
        assert client.delete(f"{API}/workspaces/{ws}").status_code == 404
        gate.set()
        for job in (first, second):
            assert finished(client, job["job_id"])["status"] == "succeeded"


# ---- deletion --------------------------------------------------------------------------------


def test_deletion_removes_every_trace(client: TestClient, cfg: Settings) -> None:
    keep = loaded(client, "keep.csv", csv_bytes(rows(14)))
    ws = loaded(client, "drop.csv", csv_bytes(rows(14)))
    for profile in (keep, ws):
        body = {"name": "S", "levers": {"demand": {"*": 0.1}}}
        saved = client.post(f"{API}/whatif/scenarios", params={"profile": profile}, json=body)
        assert saved.status_code == 201, saved.text
    assert client.delete(f"{API}/workspaces/{ws}").status_code == 204
    assert not cfg.workspace_dir(ws).exists()
    for path in ("/overview", "/health", "/whatif/scenarios", "/benchmarks", "/lineage"):
        gone = client.get(f"{API}{path}", params={"profile": ws})
        assert error_of(gone, 404)["code"] == "unknown_profile"
    assert error_of(client.delete(f"{API}/workspaces/{ws}"), 404)["code"] == "unknown_workspace"
    assert [w["id"] for w in _listed(client)] == ["car_rental", keep]
    assert _table(cfg, "SELECT DISTINCT profile FROM scenarios") == [(keep,)]
    assert {r[0][:15] for r in _table(cfg, "SELECT run_id FROM batches")} == {keep}
    assert client.get(f"{API}/overview", params={"profile": keep}).status_code == 200


def test_a_workspace_that_is_being_read_disappears_and_its_files_follow(
    client: TestClient, cfg: Settings
) -> None:
    ws = loaded(client, "open.csv", csv_bytes(rows()))
    con = db.connect(cfg.analytic_path(ws), read_only=True, settings=cfg)
    try:
        assert client.delete(f"{API}/workspaces/{ws}").status_code == 204
        assert ws not in [w["id"] for w in _listed(client)]
        assert client.get(f"{API}/overview", params={"profile": ws}).status_code == 404
    finally:
        con.close()
    _listed(client)  # tries again
    assert not cfg.workspace_dir(ws).exists()
    assert _table(cfg, "SELECT count(*) FROM workspaces") == [(0,)]


def test_a_broken_workspace_does_not_break_the_list(client: TestClient, cfg: Settings) -> None:
    good = loaded(client, "good.csv", csv_bytes(rows()))
    bad = loaded(client, "bad.csv", csv_bytes(rows()))
    cfg.analytic_path(bad).write_bytes(b"not a database")
    assert [w["id"] for w in _listed(client)] == ["car_rental", bad, good]
    assert client.get(f"{API}/overview", params={"profile": bad}).status_code == 503
    cfg.profile_path(bad).write_text("id: [", encoding="utf-8")
    assert client.get(f"{API}/overview", params={"profile": bad}).status_code == 404
    assert client.get(f"{API}/overview", params={"profile": good}).status_code == 200
    assert client.delete(f"{API}/workspaces/{bad}").status_code == 204


def test_only_a_real_child_directory_is_removed(tmp_path: Path) -> None:
    parent, outside = tmp_path / "workspaces", tmp_path / "outside"
    for d in (parent / "ws", outside):
        d.mkdir(parents=True)
        (d / "file").write_text("x", encoding="utf-8")
    assert not remove_tree(outside, parent, attempts=1)
    assert not remove_tree(parent / "ws" / ".." / ".." / "outside", parent, attempts=1)
    assert not remove_tree(parent, parent, attempts=1)
    link = parent / "link"
    if sys.platform == "win32":  # a junction needs no special right
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True)
    else:
        link.symlink_to(outside, target_is_directory=True)
    assert not remove_tree(link, parent, attempts=1)
    assert (outside / "file").is_file()
    assert remove_tree(parent / "ws", parent, attempts=1)
    assert not (parent / "ws").exists()


def test_a_directory_nobody_registered_is_left_alone(cfg: Settings) -> None:
    stranger = cfg.workspace_dir("ws_" + "a" * 12)
    stranger.mkdir(parents=True)
    (stranger / "file").write_text("x", encoding="utf-8")
    with as_user(create_app(cfg)) as client:
        ws = loaded(client, "a.csv", csv_bytes(rows()))
        assert client.delete(f"{API}/workspaces/{stranger.name}").status_code == 404
        client.delete(f"{API}/workspaces/{ws}")
    with as_user(create_app(cfg)) as client:
        assert [w["id"] for w in _listed(client)] == ["car_rental"]
    assert (stranger / "file").is_file()


# ---- stop and start --------------------------------------------------------------------------


def test_a_job_that_a_stopped_server_left_is_cleaned_up(cfg: Settings) -> None:
    with as_user(create_app(cfg)) as client:
        kept = loaded(client, "kept.csv", csv_bytes(rows()))
        half = uploaded(client, "half.csv", csv_bytes(rows()))
    ids = {"running": "ws_" + "1" * 12, "queued": "ws_" + "2" * 12}
    with closing(sqlite3.connect(cfg.app_state_db)) as con, con:
        ((owner,),) = con.execute("SELECT owner_id FROM workspaces").fetchall()
        for status, ws in ids.items():
            con.execute(
                "INSERT INTO workspaces (workspace_id, name, name_key, status, source_file, "
                "created_at, owner_id) "
                "VALUES (?, ?, ?, 'building', 'x.csv', '2026-01-01T00:00:00+00:00', ?)",
                (ws, status, status, owner),
            )
            con.execute(
                "INSERT INTO ingest_jobs (job_id, workspace_id, workspace_name, status, stage, "
                "created_at, owner_id) VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00+00:00', ?)",
                (
                    f"job_{status}",
                    ws,
                    status,
                    status,
                    "gold" if status == "running" else None,
                    owner,
                ),
            )
            cfg.workspace_dir(ws).mkdir()
    unfinished = cfg.uploads_dir / ("up_" + "0" * 32)  # its inspection never ended
    unfinished.mkdir()
    with as_user(create_app(cfg)) as client:
        for status in ids:
            job = client.get(f"{API}/ingest/jobs/job_{status}").json()
            assert (job["status"], job["error"]["code"]) == ("failed", "interrupted")
            assert not cfg.workspace_dir(ids[status]).exists()
        assert {s["status"] for s in job["stages"]} == {"pending"}  # it never started
        assert not unfinished.exists()
        assert [w["id"] for w in _listed(client)] == ["car_rental", kept]
        # The upload is still good, and so are the names of the interrupted jobs.
        response = start(client, half, "running", MAPPING)
        assert finished(client, response.json()["job_id"])["status"] == "succeeded"


def test_a_stop_ends_the_child_and_the_waiting_jobs(cfg: Settings) -> None:
    big = csv_bytes(rows() * 8000)
    with as_user(create_app(cfg)) as client:
        ups = [uploaded(client, f"{i}.csv", big) for i in range(2)]
        jobs = [start(client, up).json() for up in ups]
        while client.get(f"{API}/ingest/jobs/{jobs[0]['job_id']}").json()["status"] == "queued":
            time.sleep(0.01)
        began = time.monotonic()
    assert time.monotonic() - began < 10
    states = _table(cfg, "SELECT status, error_code FROM ingest_jobs")
    assert states == [("failed", "interrupted")] * 2
    assert [p.name for p in cfg.workspaces_dir.iterdir()] == ["_uploads"]
    assert _table(cfg, "SELECT count(*) FROM workspaces") == [(0,)]


def test_a_job_that_takes_too_long_is_stopped(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_job_timeout_seconds=0.05)
    with as_user(create_app(cfg)) as client:
        job_id = start(client, uploaded(client, "a.csv", csv_bytes(rows()))).json()["job_id"]
        job = finished(client, job_id)
        assert job["status"] == "failed" and job["error"]["code"] == "timeout"
        assert not cfg.workspace_dir(job["workspace_id"]).exists()


def test_a_crash_of_the_child_is_an_internal_error(cfg: Settings) -> None:
    with as_user(create_app(cfg)) as client:
        up = uploaded(client, "a.csv", csv_bytes(rows()))
        # The worker refuses to start with a memory limit DuckDB cannot read.
        client.app.state.ingest._worker._settings = cfg.model_copy(  # type: ignore[attr-defined]
            update={"ingest_memory_limit": "nonsense"}
        )
        job = finished(client, start(client, up).json()["job_id"])
        assert job["error"]["code"] == "internal_error"
        assert "nonsense" not in job["error"]["message"]


# ---- the child -------------------------------------------------------------------------------


def test_the_child_gets_every_setting_and_its_own_limits(
    cfg: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KPITREE_DATA_DIR", "elsewhere")
    monkeypatch.setenv("KPITREE_UNKNOWN", "x")
    monkeypatch.setenv("DUCKDB_MEMORY_LIMIT", "9GB")
    cfg = cfg.model_copy(update={"ingest_memory_limit": "256MB", "ingest_threads": 2})
    env = child_env(cfg, tmp_path / "work")
    assert "DUCKDB_MEMORY_LIMIT" not in env
    ours = {k: v for k, v in env.items() if k.startswith("KPITREE_")}
    assert set(ours) == {f"KPITREE_{n.upper()}" for n in Settings.model_fields}
    for name in ours:
        monkeypatch.setenv(name, ours[name])
    child = Settings()
    assert child.data_dir == cfg.data_dir.resolve()
    assert (child.duckdb_memory_limit, child.duckdb_threads) == ("256MB", 2)
    assert child.duckdb_temp_dir == (tmp_path / "work").resolve()
    assert env["TEMP"] == str((tmp_path / "work").resolve())


def test_the_child_ends_with_its_parent(tmp_path: Path) -> None:
    """The API holds the child's standard input open; when it dies the child must not go on."""
    cfg = ingest_settings(tmp_path)
    code = "import time, kpitree.etl.worker as w; w.run = lambda *a: time.sleep(60); w.main(['--child', 'run', 'x'])"  # noqa: E501
    child = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        env=child_env(cfg, cfg.data_dir),
    )
    assert child.stdin is not None
    with pytest.raises(subprocess.TimeoutExpired):
        child.wait(3)
    child.stdin.close()
    assert child.wait(10) == 3


def test_a_closed_worker_starts_nothing(cfg: Settings, tmp_path: Path) -> None:
    worker = WorkerProcess(cfg)
    worker.close()
    out = worker.run(["run", "x"], tmp_path, 5)
    assert isinstance(out, WorkerError) and out.code == "interrupted"
    assert os.listdir(tmp_path) == []


def test_a_job_whose_end_could_not_be_stored_is_closed_later(
    client: TestClient, cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state file was locked: the job must not wait for ever, nor keep its name."""
    up = uploaded(client, "lost.csv", csv_bytes(rows()))

    def locked(*_: Any, **__: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        for name in ("start", "fail"):
            patch.setattr(WorkspaceStore, name, locked)
        job = start(client, up, "Lost").json()
        service = client.app.state.ingest  # type: ignore[attr-defined]
        end = time.monotonic() + 20
        while service._active and time.monotonic() < end:
            time.sleep(0.02)
        assert not service._active
    body = finished(client, job["job_id"], seconds=5)
    assert (body["status"], body["error"]["code"]) == ("failed", "internal_error")
    assert not cfg.workspace_dir(job["workspace_id"]).exists()
    assert start(client, up, "Lost").status_code == 202


def test_an_abandoned_upload_makes_room(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_max_uploads=2)
    with as_user(create_app(cfg)) as client:
        ups = [uploaded(client, f"{i}.csv", csv_bytes(rows())) for i in range(2)]
        assert upload(client, "x.csv", b"a,b\n1,2\n").status_code == 429  # both are fresh
        old = time.time() - 130
        os.utime(cfg.uploads_dir / ups[1]["upload_id"] / "upload.json", (old, old))
        assert upload(client, "x.csv", b"a,b\n1,2\n").status_code == 200
        assert error_of(start(client, ups[1]), 404)["code"] == "unknown_upload"
        assert start(client, ups[0]).status_code == 202
