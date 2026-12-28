"""The ingest worker: ``python -m kpitree.etl.worker inspect <upload> <ext> | run <workspace>``.

A child process of the API (ADR-0026). It gets its limits and paths through ``KPITREE_*`` variables,
writes one JSON message per line to the standard output (:mod:`kpitree.contracts.worker`) and logs
to the standard error output. A failure is a message too; the exit code is then 1. A crash leaves no
last message, which the API reports as an internal error.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import duckdb
import pyarrow as pa

from kpitree.common.db import connect, scalar
from kpitree.common.errors import ContractError
from kpitree.common.logging import configure_logging
from kpitree.common.settings import Settings, is_workspace_id
from kpitree.contracts.upload import EXTENSIONS, TEXT_COPY
from kpitree.contracts.worker import (
    STORAGE_FULL,
    GateCounts,
    RunResult,
    StageEvent,
    StageId,
    WorkerError,
)
from kpitree.etl.config import EtlConfig
from kpitree.etl.unpack import UnusableFileError

LOG = logging.getLogger("kpitree.etl.worker")
# Small Arrow batches: they lie outside the memory limit of DuckDB.
_CONFIG = EtlConfig(batch_rows=8_192, row_group_size=32_768)
_NO_SPACE = re.compile("no space left|not enough space", re.IGNORECASE)  # Linux, Windows
_NICE = 10  # requests to the API go before the pipeline
_NO_MEMORY = "The file needs more memory than the server allows. Keep fewer rows or columns."

Message = StageEvent | RunResult | WorkerError


def _send(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def inspect(upload: str, extension: str, settings: Settings) -> None:
    """Describe an uploaded file (last line: ``inspection``)."""
    from kpitree.etl.inspection import inspect_upload  # each command loads only what it needs

    if extension not in EXTENSIONS or Path(upload).name != upload:
        raise ValueError("not an upload")
    _send(inspect_upload(settings.uploads_dir / upload, extension, settings).model_dump_json())


def run(workspace: str, settings: Settings) -> None:
    """Load the file of a workspace with its profile and publish it (last line: ``result``)."""
    from kpitree.etl.flat import FlatDataError, run_flat

    if not is_workspace_id(workspace):
        raise ValueError("not a workspace")

    def progress(stage: StageId, gate: GateCounts | None) -> None:
        _send(StageEvent(stage=stage, gate=gate).model_dump_json())

    source = settings.workspace_dir(workspace) / "raw" / TEXT_COPY
    try:
        result = run_flat(workspace, source, cfg=_CONFIG, settings=settings, progress=progress)
    except FlatDataError as exc:
        message = exc.message
        if exc.code == "no_valid_rows":
            message = (
                "No row passed the data-quality rules. Check the mapping and the date format; the "
                "counts show which rule rejected the rows."
            )
        raise UnusableFileError(exc.code, message) from exc
    except ContractError as exc:
        raise UnusableFileError(
            "unreadable_file",
            "The file could not be read completely. Check it and upload it again.",
        ) from exc
    con = connect(result.database, read_only=True, settings=settings)
    try:
        months = int(scalar(con, "SELECT count(DISTINCT period) FROM gold_kpi_agg"))
    finally:
        con.close()
    _send(
        RunResult(run_id=result.run_id, months=months, notes=list(result.notes)).model_dump_json()
    )


def disk_is_full(error: BaseException | None) -> bool:
    """Whether a write failed for want of space; DuckDB says so only in its text."""
    while error is not None:
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            return True
        if isinstance(error, duckdb.IOException) and _NO_SPACE.search(str(error)):
            return True
        error = error.__cause__ or error.__context__
    return False


def guarded(work: Callable[[], None]) -> int:
    """Run ``work`` and turn a failure into a message; returns the exit code."""
    try:
        work()
        return 0
    except UnusableFileError as exc:
        LOG.warning("the file cannot be used: %s", exc.code, exc_info=True)
        error = WorkerError(code=exc.code, message=exc.message, columns=exc.columns)
        if disk_is_full(exc):  # the reader saw a failed write and blamed the file
            error = WorkerError(code="storage_full", message=STORAGE_FULL)
    except (duckdb.OutOfMemoryException, pa.ArrowMemoryError, MemoryError):
        LOG.exception("out of memory")
        error = WorkerError(code="out_of_memory", message=_NO_MEMORY)
    except Exception as exc:
        LOG.exception("the worker failed")
        if disk_is_full(exc):
            error = WorkerError(code="storage_full", message=STORAGE_FULL)
        else:
            error = WorkerError(
                code="internal_error", message="The server could not process the file. See its log."
            )
    _send(error.model_dump_json())
    return 1


def _end_with_parent() -> None:
    """Stop when the API is gone: it holds the other end of our standard input open."""
    if not os.read(0, 1):  # not sys.stdin: a thread that waits in it blocks the exit of Python
        os._exit(3)


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--child"]:
        args = args[1:]
        if sys.platform != "win32":  # Windows: the API starts us with a lower priority
            os.nice(_NICE)
        threading.Thread(target=_end_with_parent, daemon=True).start()
    settings = Settings()
    configure_logging(settings.log_level)
    match args:
        case ["inspect", upload, extension]:
            return guarded(lambda: inspect(upload, extension, settings))
        case ["run", workspace]:
            return guarded(lambda: run(workspace, settings))
        case _:
            LOG.error("usage: worker inspect <upload> <ext> | run <workspace>")
            return 2


if __name__ == "__main__":
    sys.exit(main())
