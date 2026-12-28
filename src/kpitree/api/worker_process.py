"""Runs the ingest worker as a child process (ADR-0026).

The API may not import the ETL (ADR-0003), and a file from outside must not be able to take the
memory of the API or bring it down. The child gets its limits through ``KPITREE_*`` variables made
from the settings of this process, so both look at the same files.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO

from pydantic import AliasChoices, ValidationError

from kpitree.api.workspaces import INTERRUPTED
from kpitree.auth.settings import AuthSettings
from kpitree.common.settings import Settings
from kpitree.contracts.worker import (
    MESSAGES,
    InspectionResult,
    RunResult,
    StageEvent,
    WorkerError,
)

log = logging.getLogger("kpitree.api")
MODULE = "kpitree.etl.worker"
_LOG_LINES = 60  # tail of the child's log that is kept
# Limits a host may set without the prefix (ADR-0027); the child gets them with it.
_SHORT_NAMES = frozenset(
    str(name)
    for field in Settings.model_fields.values()
    if isinstance(field.validation_alias, AliasChoices)
    for name in field.validation_alias.choices
)
# The process that reads a file from outside has no use for the secrets of the sign-in.
_SECRETS = frozenset(name.upper() for name in AuthSettings.model_fields)
Outcome = InspectionResult | RunResult | WorkerError


def child_env(settings: Settings, work: Path) -> dict[str, str]:
    """Environment of the child: the ingest limits, and ``work`` for every temporary file.

    Every setting is stated, so neither ``.env`` nor a variable of this process can give the child
    other limits or paths.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith("KPITREE_") and k.upper() not in _SHORT_NAMES | _SECRETS
    }
    cfg = settings.model_copy(
        update={
            "duckdb_memory_limit": settings.ingest_memory_limit,
            "duckdb_threads": settings.ingest_threads,
            "duckdb_temp_dir": work,
        }
    )
    for name in Settings.model_fields:
        value = getattr(cfg, name)
        env[f"KPITREE_{name.upper()}"] = str(value.resolve() if isinstance(value, Path) else value)
    temp = str(work.resolve())
    return env | {"TEMP": temp, "TMP": temp, "TMPDIR": temp, "PYTHONUTF8": "1"}


class WorkerProcess:
    """Starts one child at a time (the caller holds the lock) and can stop it from outside."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._guard = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self.closing = False

    def close(self) -> None:
        """Stop the running child and start no other one."""
        with self._guard:
            self.closing = True
            process = self._process
        if process is not None:
            process.kill()

    def run(
        self,
        args: Sequence[str],
        work: Path,
        timeout: float,
        on_stage: Callable[[StageEvent], None] | None = None,
    ) -> Outcome:
        """Run the worker and return its last message. Blocks; call it in a thread.

        A child that is stopped or crashes gives an error: ``timeout``, ``interrupted`` or
        ``internal_error``.
        """
        interrupted = WorkerError(code="interrupted", message=INTERRUPTED)
        flags = 0
        if sys.platform == "win32":  # a statement: mypy skips it on the other platforms
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        with self._guard:
            if self.closing:
                return interrupted
            # No shell: the arguments are ids made by the server and an extension from a list.
            process = subprocess.Popen(
                [sys.executable, "-m", MODULE, "--child", *args],
                stdin=subprocess.PIPE,  # never written to; its end tells the child we are gone
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=child_env(self._settings, work),
                creationflags=flags,
            )
            self._process = process
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        late = threading.Event()

        def stop() -> None:
            late.set()
            process.kill()

        tail: deque[bytes] = deque(maxlen=_LOG_LINES)
        drain = threading.Thread(target=tail.extend, args=(process.stderr,), daemon=True)
        timer = threading.Timer(timeout, stop)
        timer.daemon = True
        drain.start()
        timer.start()
        last: Outcome | None = None
        try:
            last = _read(process.stdout, on_stage)
            process.wait()
        finally:
            timer.cancel()
            process.kill()
            process.wait()
            drain.join(timeout=5)
            process.stdin.close()
            process.stdout.close()
            with self._guard:
                self._process = None
        if last is not None and not isinstance(last, WorkerError):
            return last
        log.warning(
            "the ingest worker failed",
            extra={
                "worker_args": list(args),
                "exit_code": process.returncode,
                "worker_log": b"".join(tail).decode("utf-8", "replace"),
            },
        )
        if last is not None:
            return last
        if self.closing:
            return interrupted
        if late.is_set():
            return WorkerError(
                code="timeout",
                message=f"Reading the file took longer than {timeout:,.0f} seconds. "
                "Keep fewer rows or columns.",
            )
        return WorkerError(
            code="internal_error", message="The server could not process the file. See its log."
        )


def _read(stream: IO[bytes], on_stage: Callable[[StageEvent], None] | None) -> Outcome | None:
    """Pass the stage events on and return the last message."""
    last: Outcome | None = None
    for line in stream:
        try:
            message = MESSAGES.validate_json(line)
        except ValidationError:
            log.warning("a line of the ingest worker is not a message")
            continue
        if isinstance(message, StageEvent):
            if on_stage is not None:
                on_stage(message)
        else:
            last = message
    return last
