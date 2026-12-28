"""Fixtures of the load tests, and the table of what they measured (``make load``)."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import psutil
import pytest
from _harness import Files, Server, scratch

from _support import ROOT

_RESULTS: list[dict[str, Any]] = []


@pytest.fixture(scope="session")
def work() -> Iterator[Path]:
    yield from scratch()


@pytest.fixture(scope="session")
def files(work: Path) -> Files:
    return Files(work / "files")


@pytest.fixture(scope="module")
def server(work: Path, request: pytest.FixtureRequest) -> Iterator[Server]:
    """The API with the default limits."""
    running = Server(work / request.module.__name__.rpartition(".")[2])
    yield running
    running.close()


@pytest.fixture(scope="session")
def report() -> list[dict[str, Any]]:
    """Rows of the result table."""
    return _RESULTS


_COLUMNS = {
    "case": "Case",
    "rows": "Rows",
    "format": "Format",
    "file_mb": "File, MB",
    "upload_s": "Upload and inspection, s",
    "etl_s": "ETL, s",
    "worker_mib": "Peak worker, MiB",
    "api_mib": "Peak API, MiB",
    "both_mib": "Peak both, MiB",
    "after_mib": "API after, MiB",
    "db_mib": "Database, MiB",
    "health_ms": "/health median / p95 / max, ms",
}


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Write the table to ``LOAD_REPORT`` (a stem without a suffix), if it is set."""
    stem = os.environ.get("LOAD_REPORT")
    if not stem or not _RESULTS or session.exitstatus:
        return
    now = datetime.now(UTC)
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "src", "tests", "uv.lock"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).stdout.strip()
    facts = {
        "run_at": now.isoformat(timespec="seconds"),
        "commit": commit + (" with uncommitted changes" if dirty else ""),
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "memory_gib": round(psutil.virtual_memory().total / 2**30, 1),
        "duckdb": duckdb.__version__,
        "data": "Synthetic",
    }
    lines = [
        "# Load test of the data ingest",
        "",
        "Synthetic rows, one server, default limits (DuckDB of the worker: 1 GB, 4 threads). "
        + ", ".join(f"{k}: {v}" for k, v in facts.items())
        + ".",
        "",
        "| " + " | ".join(_COLUMNS.values()) + " |",
        "|" + "---|" * len(_COLUMNS),
        *("| " + " | ".join(str(r[c]) for c in _COLUMNS) + " |" for r in _RESULTS),
    ]
    path = ROOT / f"{stem}_{now:%Y%m%dT%H%M%SZ}"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({**facts, "results": _RESULTS}, indent=2)
    path.with_suffix(".json").write_text(text + "\n", encoding="utf-8", newline="\n")
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
