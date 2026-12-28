"""An answer sent before the request body has arrived, and the first writes of a new state file."""

from __future__ import annotations

import errno
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pytest
import uvicorn
from fastapi import FastAPI

from _auth import as_user
from _ingest import ingest_settings
from kpitree.api import early_answer, ingest_service
from kpitree.api.app import create_app
from kpitree.api.scenarios import ScenarioStore
from kpitree.api.visitor import ACCESS
from kpitree.api.workspace_store import WorkspaceStore
from kpitree.etl.worker import disk_is_full

NAME = f"__Host-{ACCESS}"


@dataclass(frozen=True)
class Line:
    """Where the server listens, and who is signed in there."""

    port: int
    token: str

    def head(self, length: int) -> bytes:
        """The headers of an upload of ``length`` bytes."""
        return (
            "POST /api/v1/ingest/upload HTTP/1.1\r\nHost: localhost\r\n"
            f"Cookie: {NAME}={self.token}\r\n"
            f"Content-Type: multipart/form-data; boundary=x\r\nContent-Length: {length}\r\n\r\n"
        ).encode()


@contextmanager
def _serve(app: FastAPI) -> Iterator[Line]:
    """A real server: the test client has no connection that could be reset."""
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield Line(port, as_user(app).cookies[NAME])
    server.should_exit = True
    thread.join()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Line]:
    with _serve(create_app(ingest_settings(tmp_path, ingest_max_mb=1))) as line:
        yield line


def _all(line: socket.socket) -> bytes:
    got = b""
    while piece := line.recv(65536):
        got += piece
    return got


def test_a_client_that_reads_only_after_sending_gets_the_answer(site: Line) -> None:
    size = 40 * 2**20
    with socket.create_connection(("127.0.0.1", site.port), timeout=30) as line:
        line.sendall(site.head(size))
        for _ in range(40):
            line.sendall(b"1" * 2**20)
        answer = _all(line)
    assert answer.startswith(b"HTTP/1.1 413") and b"file_too_large" in answer
    assert b"connection: close" in answer.lower()


def test_a_client_that_waits_gets_the_answer_at_once_and_is_let_go(
    site: Line, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(early_answer, "IDLE_SECONDS", 0.5)
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", site.port), timeout=30) as line:
        line.sendall(site.head(2**40))
        assert line.recv(12) == b"HTTP/1.1 413"
        assert time.monotonic() - began < 0.5
        _all(line)
    assert time.monotonic() - began < 5


def test_a_client_that_never_stops_is_cut_off(site: Line, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(early_answer, "LINGER_SECONDS", 1.0)
    began = time.monotonic()
    with (
        socket.create_connection(("127.0.0.1", site.port), timeout=30) as line,
        pytest.raises(OSError),
    ):
        line.sendall(site.head(2**40))
        while time.monotonic() - began < 20:
            line.sendall(b"1" * 1000)
            time.sleep(0.01)
    assert time.monotonic() - began < 10


def test_a_body_that_was_read_keeps_the_connection(site: Line) -> None:
    body = b"--x\r\nContent-Disposition: form-data; name=other\r\n\r\n1\r\n--x--\r\n"
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", site.port), timeout=30) as line:
        for _ in range(2):
            line.sendall(site.head(len(body)) + body)
            answer = line.recv(65536)
            assert answer.startswith(b"HTTP/1.1 422") and b"connection: close" not in answer.lower()
            while b"}" not in answer:
                answer = line.recv(65536)
    assert time.monotonic() - began < 2


def test_a_full_disk_is_named(site: Line, monkeypatch: pytest.MonkeyPatch) -> None:
    async def full(*_: object, **__: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ingest_service, "receive_file", full)
    with socket.create_connection(("127.0.0.1", site.port), timeout=30) as line:
        line.sendall(site.head(4) + b"abcd")
        answer = _all(line)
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
                    owner_id=f"u{i % 2}",
                    name=f"n{i}",
                    source_file="a.csv",
                    max_workspaces=10,
                    max_total=10,
                    max_waiting=10,
                    max_waiting_total=10,
                )

            list(pool.map(write, range(8)))
            assert len(WorkspaceStore(path).workspaces()) == 6


def test_a_body_that_never_comes_frees_its_place(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_receive_idle_seconds=0.5)
    with (
        _serve(create_app(cfg)) as site,
        socket.create_connection(("127.0.0.1", site.port), timeout=30) as line,
    ):
        line.sendall(site.head(1000) + b"--x\r\n")
        answer = _all(line)
    assert answer.startswith(b"HTTP/1.1 408") and b"upload_timeout" in answer
    assert list(cfg.uploads_dir.iterdir()) == []


def test_a_body_that_trickles_ends_too(tmp_path: Path) -> None:
    cfg = ingest_settings(tmp_path, ingest_receive_timeout_seconds=1)
    with (
        _serve(create_app(cfg)) as site,
        socket.create_connection(("127.0.0.1", site.port), timeout=0.1) as line,
    ):
        line.sendall(site.head(10**6) + b"--x\r\n")
        answer, began = b"", time.monotonic()
        while not answer and time.monotonic() - began < 20:
            line.sendall(b"1")
            with suppress(TimeoutError):
                answer = line.recv(12)
    assert answer == b"HTTP/1.1 408" and time.monotonic() - began < 10
