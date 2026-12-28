"""Load and stress tests of the data ingest (ADR-0027). ``make load``; not part of ``make check``.

T1 to T3 load growing files through a real server and check the result against the formula the rows
were made with. The bounds are far above what a laptop needs: they catch a table that is held in
memory or a server that stops answering, not a slow machine.
"""

from __future__ import annotations

import gzip
import sqlite3
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from _harness import Files, Server

from kpitree.common import db

pytestmark = pytest.mark.load
WORKER_MIB = 1024 + 700  # the DuckDB limit, and Python, Arrow and the overhead of DuckDB
API_GROWTH_MIB = 200  # the API never holds a file


def _check_result(server: Server, workspace: str, job: dict[str, Any], files: Files) -> None:
    truth = files.truth(job["rows_in"])
    assert job["rows_quarantined"] == truth.quarantined
    path = server.root / "data" / "workspaces" / workspace / "analytic.duckdb"
    con = db.connect(path, read_only=True)
    try:
        found = db.scalar(con, "SELECT sum(revenue) FROM gold_kpi_agg")
    finally:
        con.close()
    assert Decimal(found) == truth.revenue


def _load(
    server: Server, files: Files, report: list[dict[str, Any]], case: str, rows: int, ext: str
) -> None:
    path = files.path(rows, ext)
    before = server.api_memory()
    began = time.monotonic()
    with server.watched() as receiving:
        response = server.upload(path)
    upload_s = time.monotonic() - began
    assert response.status_code == 200, response.text
    up = response.json()
    assert up["rows"] == rows
    with server.watched() as usage:
        started = server.start(up["upload_id"], f"{case} {rows} {ext}")
        assert started.status_code == 202, started.text
        job = server.finished(started.json()["job_id"])
    assert job["status"] == "succeeded", (job["error"], server.log())
    workspace = job["workspace_id"]
    _check_result(server, workspace, job, files)

    for _ in range(100):  # the process ends right after its last message
        if not server.workers():
            break
        time.sleep(0.05)
    database = server.root / "data" / "workspaces" / workspace / "analytic.duckdb"
    assert server.workers() == []  # all of its memory is back with the system
    after = server.api_memory()
    worst = max(usage.both_peak, receiving.both_peak)
    latency = [*usage.health_ms]
    report.append(
        {
            "case": case,
            "rows": f"{rows:,}",
            "format": ext,
            "file_mb": round(path.stat().st_size / 1e6, 1),
            "upload_s": round(upload_s, 1),
            "etl_s": round(usage.seconds, 1),
            "worker_mib": round(max(usage.worker_peak, receiving.worker_peak)),
            "api_mib": round(max(usage.api_peak, receiving.api_peak)),
            "both_mib": round(worst),
            "after_mib": round(after),
            "db_mib": round(database.stat().st_size / 2**20, 1),
            "health_ms": f"{usage.health_median:.0f} / {usage.health_p95:.0f} / {max(latency):.0f}",
        }
    )
    print(report[-1])
    assert max(usage.worker_peak, receiving.worker_peak) < WORKER_MIB
    assert max(usage.api_peak, receiving.api_peak) - before < API_GROWTH_MIB
    assert after - before < API_GROWTH_MIB
    assert usage.failures == receiving.failures == 0
    assert usage.health_p95 < 1000

    assert server.client.get("/overview", params={"profile": workspace}).status_code == 200
    assert server.left() == [f"{workspace}/analytic.duckdb", f"{workspace}/profile.yaml"]
    assert server.client.delete(f"/workspaces/{workspace}").status_code == 204
    assert server.left() == []


CASES = [
    ("T1", 200_000, ".csv"),
    ("T2", 2_000_000, ".parquet"),
    ("T2", 2_000_000, ".csv.gz"),
    ("T3", 5_000_000, ".parquet"),
    ("T3", 5_000_000, ".csv.gz"),
]


@pytest.mark.parametrize(("case", "rows", "ext"), CASES, ids=[f"{c}-{r}{e}" for c, r, e in CASES])
def test_a_growing_file_is_loaded_in_bounded_memory(
    server: Server, files: Files, report: list[dict[str, Any]], case: str, rows: int, ext: str
) -> None:
    _load(server, files, report, case, rows, ext)


@pytest.mark.heavy
@pytest.mark.parametrize("ext", [".csv", ".csv.gz", ".parquet"])
def test_the_largest_file_that_is_accepted(
    server: Server, files: Files, report: list[dict[str, Any]], ext: str
) -> None:
    _load(server, files, report, "T3 heavy", 15_000_000, ext)


# ---- T4: too much, or broken -----------------------------------------------------------------


@pytest.fixture(scope="module")
def small(work: Path) -> Iterator[Server]:
    """A server with low limits: 5 MB, 50,000 rows, two waiting jobs."""
    running = Server(
        work / "small",
        INGEST_MAX_MB="5",
        INGEST_MAX_ROWS="50000",
        INGEST_MAX_UNPACKED_MB="20",
        KPITREE_INGEST_MAX_WAITING_JOBS="2",
    )
    yield running
    running.close()


def _damaged(path: Path, target: Path) -> Path:
    """The middle half overwritten. One changed byte is not enough: DuckDB writes Parquet without
    checksums, and half of such changes only give another valid value."""
    data = bytearray(path.read_bytes())
    quarter = len(data) // 4
    data[quarter : 3 * quarter] = b"\xff" * (2 * quarter)
    target.write_bytes(data)
    return target


def test_an_overload_is_refused_at_once_and_leaves_nothing(
    small: Server, files: Files, work: Path
) -> None:
    big = files.path(200_000, ".csv")  # 12 MB
    assert big.stat().st_size > 5 * 2**20
    with small.watched() as usage:
        began = time.monotonic()
        response = small.upload(big)
        assert time.monotonic() - began < 5
    assert (response.status_code, response.json()["code"]) == (413, "file_too_large")
    assert usage.failures == 0

    broken = work / "broken"
    broken.mkdir()
    packed = files.path(200_000, ".csv.gz")
    (broken / "cut.csv.gz").write_bytes(packed.read_bytes()[: 2**20])
    (broken / "text.csv.gz").write_bytes(b"date,product,price\n")
    (broken / "bomb.csv.gz").write_bytes(gzip.compress(b"a,b\n" + b"1,2\n" * 8_000_000))
    (broken / "quote.csv").write_bytes(b'date,product,price\n2024-01-01,"open,1\n' * 1000)
    (broken / "binary.csv").write_bytes(bytes(range(256)) * 4000)
    (broken / "long.csv").write_bytes(b"a,b\n" + b"1,2\n" * 50_001)
    _damaged(files.path(2_000, ".parquet"), broken / "damaged.parquet")
    _damaged(files.path(2_000, ".csv.gz"), broken / "damaged.csv.gz")
    codes = {}
    for path in sorted(broken.iterdir()):
        assert path.stat().st_size < 5 * 2**20, path.name
        answer = small.upload(path)
        codes[path.name] = (answer.status_code, answer.json().get("code"))
    assert codes == {
        "binary.csv": (422, "unreadable_file"),
        "bomb.csv.gz": (413, "file_too_large"),
        "cut.csv.gz": (422, "unreadable_file"),
        "damaged.csv.gz": (422, "unreadable_file"),
        "damaged.parquet": (422, "unreadable_file"),
        "long.csv": (422, "too_many_rows"),
        "quote.csv": (422, "unreadable_file"),
        "text.csv.gz": (422, "unreadable_file"),
    }
    assert small.left() == []
    assert small.workers() == []


def test_a_body_without_a_length_is_stopped_while_it_streams(small: Server) -> None:
    """Nobody says how large it is. The client gets the answer, and what it still sends goes neither
    to the disk nor to memory."""
    before = small.api_memory()

    def body() -> Iterator[bytes]:
        yield (
            b'--xx\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
            b"date,product,price\n"
        )
        for _ in range(1000):
            yield b"1" * 2**20

    headers = {"content-type": "multipart/form-data; boundary=xx"}
    with small.watched() as usage:
        response = small.client.post("/ingest/upload", content=body(), headers=headers)
    assert (response.status_code, response.json()["code"]) == (413, "file_too_large")
    assert response.headers["connection"] == "close"
    assert usage.api_peak - before < 100 and usage.failures == 0
    assert small.left() == []


def test_a_client_that_sends_a_large_file_gets_the_answer(small: Server, files: Files) -> None:
    """Refused by its stated length before a byte is read; the answer must not be lost."""
    big = files.path(2_000_000, ".csv")  # 125 MB
    for _ in range(3):
        response = small.upload(big)
        assert (response.status_code, response.json()["code"]) == (413, "file_too_large")
    assert small.left() == []


# ---- T5: many at once ------------------------------------------------------------------------


def _states(server: Server) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(server.root / "app_state.sqlite")) as con:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return con.execute(
            "SELECT w.status, j.status FROM ingest_jobs j LEFT JOIN workspaces w "
            "USING (workspace_id) ORDER BY j.rowid"
        ).fetchall()


def test_five_jobs_at_once_run_one_after_the_other(server: Server, files: Files) -> None:
    path = files.path(200_000, ".parquet")
    ups = [server.upload(path).json()["upload_id"] for _ in range(5)]
    most = 0
    with server.watched() as usage, ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(lambda i: server.start(ups[i], f"Parallel {i}"), range(5)))
        assert [a.status_code for a in answers] == [202] * 5, [a.text for a in answers]
        jobs = [a.json()["job_id"] for a in answers]
        while True:
            # One query sees all jobs at the same moment; five requests would not.
            seen = [job for _, job in _states(server)][-5:]
            most = max(most, seen.count("running"))
            if set(seen) <= {"succeeded", "failed"}:
                break
            time.sleep(0.01)
        assert all(server.finished(j)["status"] == "succeeded" for j in jobs)
    assert seen == ["succeeded"] * 5
    assert most == 1
    assert usage.worker_peak < WORKER_MIB and usage.failures == 0
    assert len({a.json()["workspace_id"] for a in answers}) == 5
    assert [s for s in _states(server) if s[0]] == [("ready", "succeeded")] * 5
    for a in answers:
        assert server.client.delete(f"/workspaces/{a.json()['workspace_id']}").status_code == 204
    assert server.left() == []


def test_a_full_queue_answers_429_and_reserves_nothing(small: Server, files: Files) -> None:
    path = files.path(40_000, ".parquet")
    ups = [small.upload(path).json()["upload_id"] for _ in range(5)]
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(lambda i: small.start(ups[i], f"Queue {i}"), range(5)))
    accepted = [a.json() for a in answers if a.status_code == 202]
    refused = [a for a in answers if a.status_code == 429]
    assert len(accepted) + len(refused) == 5
    assert 2 <= len(accepted) <= 3  # one may run already while two wait
    for a in refused:
        assert a.json()["code"] == "too_many_jobs" and int(a.headers["retry-after"]) > 0
    for job in accepted:
        assert small.finished(job["job_id"])["status"] == "succeeded"
    assert _states(small) == [("ready", "succeeded")] * len(accepted)


def test_one_name_for_five_jobs_goes_to_the_first(small: Server, files: Files) -> None:
    for w in small.client.get("/workspaces").json()["workspaces"]:
        if w["kind"] == "upload":
            small.client.delete(f"/workspaces/{w['id']}")
    upload = small.upload(files.path(2_000, ".csv")).json()["upload_id"]
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(lambda _: small.start(upload, "Same name"), range(5)))
    codes = sorted(a.status_code for a in answers)
    assert codes == [202, 409, 409, 409, 409], [a.text for a in answers]
    (job,) = [a.json()["job_id"] for a in answers if a.status_code == 202]
    assert small.finished(job)["status"] == "succeeded"
