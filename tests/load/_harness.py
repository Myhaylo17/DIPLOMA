"""A real server under load: uvicorn in a process of its own, files from DuckDB, and what it costs.

Everything lives below one directory in ``.claude-tmp/load`` that is removed at the end. The figures
are measured from outside: resident memory of the API and of its worker process, the time until a
job is done, and the time ``/health`` needs meanwhile.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psutil

from _support import ROOT
from kpitree.auth.settings import AuthSettings
from kpitree.common import db
from kpitree.common.settings import Settings

API = "/api/v1"
MAPPING = {
    "date": "date",
    "segment_1": "product",
    "segment_2": "region",
    "quantity": "quantity",
    "unit_price": "price",
    "status": "status",
}
# One row in 50 is cancelled and one in 500 has a status nobody knows; `order_id` and `customer`
# are columns the pipeline does not need but has to read, count and hash.
_ROWS = """
SELECT i AS order_id,
       DATE '2022-01-01' + CAST(i * 31 % 1096 AS INTEGER) AS "date",
       'Product ' || (i % 8) AS product,
       'R' || (i % 5) AS region,
       1 + i % 9 AS quantity,
       CAST((100 + i * 7919 % 9900) / 100.0 AS DECIMAL(12, 2)) AS price,
       CASE WHEN i % 50 = 0 THEN 'cancelled' WHEN i % 500 = 1 THEN 'lost' ELSE 'completed' END
         AS status,
       'customer ' || (hash(i) % 100000) AS customer
FROM range($rows) AS t(i)
"""


@dataclass(frozen=True)
class Truth:
    """What the pipeline has to find, computed from the formula of the rows and not from a file."""

    rows: int
    quarantined: int
    revenue: Decimal


class Files:
    """Synthetic files, made when first asked for."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True)
        self._settings = Settings(duckdb_temp_dir=directory / "tmp", duckdb_memory_limit="2GB")

    def truth(self, rows: int) -> Truth:
        con = db.connect(settings=self._settings)
        try:
            row = db.fetch_one(
                con,
                "SELECT count(*) FILTER (WHERE status = 'lost'), "
                f"sum(quantity * price) FILTER (WHERE status = 'completed') FROM ({_ROWS})",
                {"rows": rows},
            )
        finally:
            con.close()
        assert row is not None
        return Truth(rows, int(row[0]), Decimal(row[1]))

    def path(self, rows: int, extension: str) -> Path:
        """The file of ``rows`` rows with ``.csv``, ``.csv.gz`` or ``.parquet``."""
        path = self.directory / f"load_{rows}{extension}"
        if path.exists():
            return path
        if extension == ".csv.gz":
            with self.path(rows, ".csv").open("rb") as text, gzip.open(path, "wb", 1) as packed:
                shutil.copyfileobj(text, packed, 4 * 2**20)
            return path
        con = db.connect(settings=self._settings)
        try:
            made = con.sql(_ROWS, params={"rows": rows})
            if extension == ".parquet":
                made.write_parquet(path.as_posix())
            else:
                made.write_csv(path.as_posix(), header=True)
        finally:
            con.close()
        return path


@dataclass
class Usage:
    """What one phase cost, in MiB, seconds and ms."""

    seconds: float = 0
    api_peak: float = 0
    worker_peak: float = 0
    both_peak: float = 0
    health_ms: list[float] = field(default_factory=list)
    failures: int = 0

    @property
    def health_median(self) -> float:
        return statistics.median(self.health_ms)

    @property
    def health_p95(self) -> float:
        return sorted(self.health_ms)[int(0.95 * (len(self.health_ms) - 1))]


def _rss(process: psutil.Process) -> float:
    return float(process.memory_info().rss) / 2**20


class Server:
    """The API on a free port with its data below ``root``."""

    def __init__(self, root: Path, **limits: str) -> None:
        self.root = root
        root.mkdir(parents=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("KPITREE_", "INGEST_", "DUCKDB_"))
            and k.lower() not in AuthSettings.model_fields
        }
        env |= {
            "KPITREE_DATA_DIR": str(root / "data"),
            "KPITREE_ANALYTIC_DB": str(root / "data" / "gold" / "analytic.duckdb"),
            "KPITREE_APP_STATE_DB": str(root / "app_state.sqlite"),
            "KPITREE_DUCKDB_TEMP_DIR": str(root / "tmp"),
            "KPITREE_DUCKDB_MEMORY_LIMIT": "512MB",
            "KPITREE_API_PORT": str(port),
            "KPITREE_LOG_LEVEL": "WARNING",
            "AUTH_COOKIE_SECURE": "false",  # the client of the tests speaks plain http
            "OTP_IP_RESEND_SECONDS": "0",
            "EMAIL_OUTBOX_FILE": str(root / "codes.jsonl"),
            **limits,
        }
        base = ROOT / "data" / "gold" / "analytic.duckdb"
        if base.is_file():  # so that /health opens a database, as it does in use
            copy = root / "data" / "gold" / "analytic.duckdb"
            copy.parent.mkdir(parents=True)
            shutil.copyfile(base, copy)
        self._log = (root / "api.log").open("wb")
        self._process = subprocess.Popen(
            [sys.executable, "-m", "kpitree.api.main"],
            cwd=ROOT,
            env=env,
            stdout=self._log,
            stderr=self._log,
        )
        self.process = psutil.Process(self._process.pid)
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{port}{API}", timeout=900)
        self._wait()
        self._sign_in()

    def _sign_in(self) -> None:
        email = {"email": "load@example.com"}
        assert self.client.post("/auth/otp/request", json=email).status_code == 202
        lines = (self.root / "codes.jsonl").read_text(encoding="utf-8").splitlines()
        code = {"code": json.loads(lines[-1])["code"]}
        assert self.client.post("/auth/otp/verify", json=email | code).status_code == 200

    def _wait(self) -> None:
        for _ in range(300):
            with suppress(httpx.TransportError):
                if self.client.get("/health").status_code == 200:
                    return
            assert self._process.poll() is None, self.log()
            time.sleep(0.1)
        raise AssertionError("the API does not start")

    def log(self) -> str:
        return (self.root / "api.log").read_text(encoding="utf-8", errors="replace")[-4000:]

    def close(self) -> None:
        self.client.close()
        with suppress(psutil.NoSuchProcess):
            for child in self.process.children(recursive=True):
                child.kill()
        self._process.kill()
        self._process.wait()
        self._log.close()

    # ---- processes ----

    def workers(self) -> list[psutil.Process]:
        """Worker processes that are alive now."""
        found = []
        with suppress(psutil.NoSuchProcess):
            for child in self.process.children(recursive=True):
                with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                    if "kpitree.etl.worker" in child.cmdline():
                        found.append(child)
        return found

    def api_memory(self) -> float:
        """Resident memory of the API without its children, in MiB. On Windows the interpreter of
        a virtual environment starts the real one, so the whole tree but the worker counts."""
        workers = {p.pid for p in self.workers()}
        tree = [self.process, *self.process.children(recursive=True)]
        workers |= {c.pid for p in tree if p.pid in workers for c in p.children(recursive=True)}
        return sum(_rss(p) for p in tree if p.pid not in workers)

    def _sample(self, usage: Usage) -> None:
        with suppress(psutil.NoSuchProcess):
            worker = 0.0
            for p in self.workers():
                with suppress(psutil.NoSuchProcess):
                    worker += _rss(p)
            api = self.api_memory()
            usage.api_peak = max(usage.api_peak, api)
            usage.worker_peak = max(usage.worker_peak, worker)
            usage.both_peak = max(usage.both_peak, api + worker)

    def watched(self) -> Watch:
        """Context manager that measures memory and ``/health`` until it is left."""
        return Watch(self)

    # ---- files on disk ----

    def left(self) -> list[str]:
        """Files below the workspaces directory."""
        top = self.root / "data" / "workspaces"
        return sorted(p.relative_to(top).as_posix() for p in top.rglob("*") if p.is_file())

    # ---- requests ----

    def upload(self, path: Path, name: str | None = None) -> httpx.Response:
        with path.open("rb") as file:
            return self.client.post("/ingest/upload", files={"file": (name or path.name, file)})

    def start(self, upload_id: str, name: str) -> httpx.Response:
        body = {"upload_id": upload_id, "workspace_name": name, "column_mapping": MAPPING}
        return self.client.post("/ingest/run", json=body)

    def finished(self, job_id: str, seconds: float = 900) -> dict[str, Any]:
        """The job when it has ended and its worker is gone."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            job: dict[str, Any] = self.client.get(f"/ingest/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                return job
            time.sleep(0.1)
        raise AssertionError(f"the job is still {job['status']}")


class Watch:
    """Samples memory all the time and asks ``/health`` ten times a second."""

    def __init__(self, server: Server) -> None:
        self._server = server
        self._stop = threading.Event()
        self.usage = Usage()
        self._threads = [
            threading.Thread(target=self._memory, daemon=True),
            threading.Thread(target=self._health, daemon=True),
        ]

    def _memory(self) -> None:
        while not self._stop.is_set():
            self._server._sample(self.usage)
            self._stop.wait(0.05)

    def _health(self) -> None:
        with httpx.Client(base_url=self._server.client.base_url, timeout=30) as client:
            while not self._stop.is_set():
                began = time.perf_counter()
                try:
                    ok = client.get("/health").status_code == 200
                except httpx.TransportError:
                    ok = False
                self.usage.health_ms.append(1000 * (time.perf_counter() - began))
                self.usage.failures += not ok
                self._stop.wait(0.1)

    def __enter__(self) -> Usage:
        self._began = time.monotonic()
        for t in self._threads:
            t.start()
        return self.usage

    def __exit__(self, *_: object) -> None:
        self.usage.seconds = time.monotonic() - self._began
        self._stop.set()
        for t in self._threads:
            t.join()


def scratch() -> Iterator[Path]:
    """A new directory in ``.claude-tmp/load``, removed at the end whatever happens."""
    path = ROOT / ".claude-tmp" / "load" / uuid4().hex[:8]
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        for _ in range(50):  # Windows lets go of the files of a killed process a little later
            shutil.rmtree(path, ignore_errors=True)
            if not path.exists():
                break
            time.sleep(0.1)
        with suppress(OSError):
            path.parent.rmdir()
