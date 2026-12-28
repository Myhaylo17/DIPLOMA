"""An answer sent before the request body has arrived, and the first writes of a new state file."""

from __future__ import annotations

import errno
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pytest
import uvicorn

from _ingest import ingest_settings
from kpitree.api import early_answer, ingest_service
from kpitree.api.app import create_app
from kpitree.api.scenarios import ScenarioStore
from kpitree.api.workspace_store import WorkspaceStore
from kpitree.etl.worker import disk_is_full


@pytest.fixture
def port(tmp_path: Path) -> Iterator[int]:
    """A real server: the test client has no connection that could be reset."""
    app = create_app(ingest_settings(tmp_path, ingest_max_mb=1))
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield server.servers[0].sockets[0].getsockname()[1]
    server.should_exit = True
    thread.join()


def _head(length: int) -> bytes:
    return (
        "POST /api/v1/ingest/upload HTTP/1.1\r\nHost: localhost\r\n"
        f"Content-Type: multipart/form-data; boundary=x\r\nContent-Length: {length}\r\n\r\n"
    ).encode()


def _all(line: socket.socket) -> bytes:
    got = b""
    while piece := line.recv(65536):
        got += piece
    return got


def test_a_client_that_reads_only_after_sending_gets_the_answer(port: int) -> None:
    size = 40 * 2**20
    with socket.create_connection(("127.0.0.1", port), timeout=30) as line:
        line.sendall(_head(size))
        for _ in range(40):
            line.sendall(b"1" * 2**20)
        answer = _all(line)
    assert answer.startswith(b"HTTP/1.1 413") and b"file_too_large" in answer
    assert b"connection: close" in answer.lower()


def test_a_client_that_waits_gets_the_answer_at_once_and_is_let_go(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(early_answer, "IDLE_SECONDS", 0.5)
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", port), timeout=30) as line:
        line.sendall(_head(2**40))
        assert line.recv(12) == b"HTTP/1.1 413"
        assert time.monotonic() - began < 0.5
        _all(line)
    assert time.monotonic() - began < 5


def test_a_client_that_never_stops_is_cut_off(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(early_answer, "LINGER_SECONDS", 1.0)
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", port), timeout=30) as line, pytest.raises(OSError):
        line.sendall(_head(2**40))
        while time.monotonic() - began < 20:
            line.sendall(b"1" * 1000)
            time.sleep(0.01)
    assert time.monotonic() - began < 10


def test_a_body_that_was_read_keeps_the_connection(port: int) -> None:
    body = b"--x\r\nContent-Disposition: form-data; name=other\r\n\r\n1\r\n--x--\r\n"
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", port), timeout=30) as line:
        for _ in range(2):
            line.sendall(_head(len(body)) + body)
            answer = line.recv(65536)
            assert answer.startswith(b"HTTP/1.1 422") and b"connection: close" not in answer.lower()
            while b"}" not in answer:
                answer = line.recv(65536)
    assert time.monotonic() - began < 2


def test_a_full_disk_is_named(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    async def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ingest_service, "receive_file", full)
    with socket.create_connection(("127.0.0.1", port), timeout=30) as line:
        line.sendall(_head(4) + b"abcd")
        answer = line.recv(65536)
    assert answer.startswith(b"HTTP/1.1 507") and b"storage_full" in answer


def test_the_worker_knows_a_full_disk() -> None:
    wrapped = ValueError("cannot be read")
    wrapped.__cause__ = OSError(errno.ENOSPC, "No space left on device")
    assert disk_is_full(wrapped)
    assert disk_is_full(duckdb.IOException("There is not enough space on the disk"))
    assert not disk_is_full(duckdb.IOException('Cannot open "data/workspaces/ws_1/x.duckdb"'))
    assert not disk_is_full(OSError(errno.EACCES, "Permission denied"))


def test_the_first_writes_of_a_new_state_file_may_come_together(tmp_path: Path) -> None:
    with ThreadPoolExecutor(8) as pool:
        for n in range(60):
            path = tmp_path / f"state{n}.sqlite"
            gate = threading.Barrier(8)

            def write(i: int, path: Path = path, gate: threading.Barrier = gate) -> None:
                gate.wait()
                if i % 4 == 3:
                    ScenarioStore(path).list("p")
                    return
                WorkspaceStore(path).reserve(
                    job_id=f"j{i}",
                    workspace_id=f"w{i}",
                    name=f"n{i}",
                    source_file="a.csv",
                    max_workspaces=10,
                    max_waiting=10,
                )

            list(pool.map(write, range(8)))
            assert len(WorkspaceStore(path).workspaces()) == 6
