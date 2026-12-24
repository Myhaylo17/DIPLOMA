"""Where the experiments keep their results: the last run and a dated copy of every run.

``experiments/results/<stem>.{json,md}`` holds the last run (the API lists that folder);
``experiments/results/history/<stem>_<UTC time>.{json,md}`` keeps each run for good, so a document
can name the exact file its numbers come from. If the file about to be replaced has no dated copy
yet, one is made first: no earlier result is ever lost.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = Path(__file__).resolve().parent / "results"
HISTORY = "history"  # not read by /benchmarks, which lists the folder above
#: What a result depends on, next to the data: uncommitted changes here make a run "dirty".
SOURCES = ("src", "experiments/*.py", "profiles", "metrics", "uv.lock")


def dated(stem: str, run_at: str) -> str:
    """File name of one run: ``<stem>_20261224T172014Z`` for an ISO time in UTC."""
    return f"{stem}_{datetime.fromisoformat(run_at).astimezone(UTC):%Y%m%dT%H%M%SZ}"


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return out.stdout.strip()


def provenance() -> dict[str, Any]:
    """When, with which command, code and libraries the run was made."""
    script = Path(sys.argv[0])
    name = script.resolve().relative_to(ROOT).as_posix() if script.is_file() else script.name
    return {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": " ".join(["uv run python", name, *sys.argv[1:]]),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", "--", *SOURCES)),
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "duckdb": duckdb.__version__,
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpus": os.cpu_count(),
        },
    }


def source_line(report: dict[str, Any]) -> str:
    """One line of Markdown that says where the numbers come from."""
    dirty = " with uncommitted changes" if report["git_dirty"] else ""
    return (
        f"Run at {report['run_at']}, commit `{report['git_commit'][:7]}`{dirty}: "
        f"`{report['command']}`."
    )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8", newline="\n")


def _keep_previous(directory: Path, stem: str) -> None:
    """Give the current ``<stem>`` files a dated copy unless they have one."""
    current = directory / f"{stem}.json"
    if not current.is_file():
        return
    old = json.loads(current.read_text(encoding="utf-8"))
    when = old.get("run_at") or old.get("generated_at")
    if not isinstance(when, str):
        raise ValueError(f"{current} has no time of run; move it by hand")
    for suffix in (".json", ".md"):
        source = directory / f"{stem}{suffix}"
        target = directory / HISTORY / f"{dated(stem, when)}{suffix}"
        if source.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())


def store(stem: str, report: dict[str, Any], markdown: str, directory: Path = OUT_DIR) -> Path:
    """Write the run as the last one and as a dated copy; returns the dated JSON file.

    Raises:
        FileExistsError: a different run already has this name and second.
    """
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    _keep_previous(directory, stem)
    kept = directory / HISTORY / f"{dated(stem, str(report['run_at']))}.json"
    if kept.exists():
        raise FileExistsError(kept)
    for path in (kept, directory / f"{stem}.json"):
        _write(path, text)
        _write(path.with_suffix(".md"), markdown)
    return kept
