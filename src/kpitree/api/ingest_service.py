"""Uploads and ingest jobs (ADR-0026).

An upload is a file and its description in a directory of its own; it expires. A job links the
file into a new workspace, writes the generated profile and lets the worker process run the flat
pipeline there; afterwards only the profile and the database stay. One child runs at a time, so two
files never add up their memory. The workspace becomes visible in one step, after its database is
published and the What-If was tried on it.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import re
import secrets
import shutil
import threading
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from fastapi import Request
from pydantic import ValidationError

from kpitree.api.context import AppState, open_readonly
from kpitree.api.errors import ApiError
from kpitree.api.ingest_schemas import (
    ChoiceOut,
    IngestColumn,
    IngestFormat,
    IngestJobResponse,
    IngestLimits,
    IngestRunRequest,
    IngestRunResponse,
    IngestTarget,
    JobErrorOut,
    RuleRowsOut,
    StageOut,
    StageStatus,
    UploadResponse,
    WorkspaceListResponse,
    WorkspaceOut,
)
from kpitree.api.upload_body import check_length, receive_file
from kpitree.api.visitor import get_user
from kpitree.api.worker_process import WorkerProcess
from kpitree.api.workspace_store import (
    DuplicateNameError,
    RuleRows,
    StoredJob,
    TooManyJobsError,
    TooManyWorkspacesError,
    name_key,
)
from kpitree.api.workspaces import remove_tree
from kpitree.auth.store import User
from kpitree.common.settings import Settings
from kpitree.common.values import DATE_FORMATS, DECIMALS, Decimal
from kpitree.contracts.upload import (
    COMPACT_EXTENSIONS,
    COMPACT_FROM_ROWS,
    CURRENCIES,
    EXTENSIONS,
    FORMAT_LABELS,
    SOURCE_STEM,
    TARGET_BY_ID,
    TARGETS,
    TEXT_COPY,
    printable,
    split_name,
    suggest_mapping,
    yes_means_cancelled,
)
from kpitree.contracts.worker import (
    STAGES,
    STORAGE_FULL,
    InspectionResult,
    RunResult,
    StageEvent,
    WorkerError,
)
from kpitree.metrics.models import Catalog, Profile
from kpitree.metrics.upload_profile import UploadSpec, build_profile, to_yaml, with_whatif
from kpitree.metrics.whatif_probe import unavailable_reason

log = logging.getLogger("kpitree.api")
_UPLOAD_ID: Final = re.compile(r"up_[0-9a-f]{32}")
_DESCRIPTION: Final = "upload.json"
_OWNER = "owner"  # the user who sent the file
_MAX_NAME: Final = 60
_IN_USE_SECONDS: Final = 120  # a younger upload may still be mapped by somebody
_INTERNAL: Final = "The server could not load the file. See its log."
_RETRY: Final = {"Retry-After": "30"}


@dataclass(frozen=True)
class _Job:
    job_id: str
    workspace_id: str
    upload_id: str
    profile: Profile
    notes: tuple[str, ...]


def limits_out(settings: Settings) -> IngestLimits:
    """What the server accepts."""
    return IngestLimits(
        max_bytes=settings.ingest_max_bytes,
        max_rows=settings.ingest_max_rows,
        max_columns=settings.ingest_max_columns,
        max_segment_values=settings.ingest_max_segment_values,
        min_months=settings.ingest_min_months,
        max_workspaces=settings.ingest_max_workspaces,
        max_unpacked_bytes=settings.ingest_max_unpacked_bytes,
        timeout_seconds=settings.ingest_job_timeout_seconds,
        compact_from_rows=COMPACT_FROM_ROWS,
        extensions=list(EXTENSIONS),
        formats=[
            IngestFormat(extension=e, label=FORMAT_LABELS[f], compact=e in COMPACT_EXTENSIONS)
            for e, f in EXTENSIONS.items()
        ],
    )


def clean_name(text: str) -> str:
    """A workspace name as it is stored: NFC, without blanks around it, one visible line.

    Raises:
        ApiError: 422 ``invalid_workspace_name``.
    """
    name = unicodedata.normalize("NFC", text).strip()
    visible = any(unicodedata.category(c)[0] in "LNPS" for c in name)
    if not visible or not printable(name) or len(name) > _MAX_NAME:
        raise ApiError(
            422,
            "invalid_workspace_name",
            f"Give the workspace a name of 1 to {_MAX_NAME} visible characters on one line.",
        )
    return name


def _bad_mapping(message: str, *, targets: list[str], columns: list[str]) -> ApiError:
    details = {"targets": targets, "columns": columns}
    return ApiError(422, "invalid_mapping", message, details=details)


def check_mapping(mapping: dict[str, str], upload: UploadResponse) -> None:
    """The mapping fits the targets and the columns of the file.

    Raises:
        ApiError: 422 ``invalid_mapping`` or ``too_many_segment_values``.
    """
    columns = {c.name: c for c in upload.columns}
    unknown = [t for t in mapping if t not in TARGET_BY_ID]
    if unknown:
        raise _bad_mapping("The mapping names unknown fields.", targets=unknown, columns=[])
    lost = {t: c for t, c in mapping.items() if c not in columns}
    if lost:
        raise _bad_mapping(
            "The file has no such column.", targets=list(lost), columns=list(lost.values())
        )
    missing = [t for t in TARGETS if t.required and t.id not in mapping]
    if missing:
        raise _bad_mapping(
            f"Choose a column for: {', '.join(t.label for t in missing)}.",
            targets=[t.id for t in missing],
            columns=[],
        )
    for group in sorted({t.one_of for t in TARGETS if t.one_of}):
        options = [t for t in TARGETS if t.one_of == group]
        if sum(t.id in mapping for t in options) != 1:
            labels = " or ".join(t.label for t in options)
            raise _bad_mapping(
                f"Choose a column for exactly one of: {labels}.",
                targets=[t.id for t in options],
                columns=[mapping[t.id] for t in options if t.id in mapping],
            )
    used = list(mapping.values())
    twice = sorted({c for c in used if used.count(c) > 1})
    if twice:
        raise _bad_mapping(
            "A column can be used for one field only.",
            targets=[t for t, c in mapping.items() if c in twice],
            columns=twice,
        )
    misfits = {t: c for t, c in mapping.items() if columns[c].type not in TARGET_BY_ID[t].accepts}
    if misfits:
        target, column = next(iter(misfits.items()))
        raise _bad_mapping(
            f"The column '{column}' ({columns[column].type}) does not fit the field "
            f"{TARGET_BY_ID[target].label}, which needs: "
            f"{' or '.join(TARGET_BY_ID[target].accepts)}.",
            targets=list(misfits),
            columns=list(misfits.values()),
        )
    most = upload.limits.max_segment_values
    wide = [c for t, c in mapping.items() if t.startswith("segment") and columns[c].distinct > most]
    if wide:
        raise ApiError(
            422,
            "too_many_segment_values",
            f"A segment can have at most {most} different values. Choose a column that groups the "
            "rows, such as a category.",
            details={"columns": wide},
        )


def chosen_date_format(body: IngestRunRequest, upload: UploadResponse) -> str:
    """The date format of the run.

    Raises:
        ApiError: 422 ``ambiguous_date_format`` if several fit and none is given, or
            ``invalid_mapping`` if the given one does not fit.
    """
    name = body.column_mapping["date"]
    fits = next(c.date_formats for c in upload.columns if c.name == name)
    if body.date_format is None:
        if len(fits) == 1:
            return fits[0]
        raise ApiError(
            422,
            "ambiguous_date_format",
            f"The dates of '{name}' can be read in several ways. Choose the format.",
            details={"columns": [name], "date_formats": fits},
        )
    if body.date_format not in fits:
        raise _bad_mapping(
            f"The dates of '{name}' do not have the chosen format.",
            targets=["date"],
            columns=[name],
        )
    return body.date_format


def chosen_decimal(body: IngestRunRequest, upload: UploadResponse) -> Decimal:
    """The decimal separator of the run.

    Raises:
        ApiError: 422 ``ambiguous_decimal_separator`` if both are possible and none is given, or
            ``invalid_mapping`` if the numbers cannot be read with the given one.
    """
    possible = [c.id for c in upload.decimal_separators]
    if body.decimal_separator is None:
        if len(possible) == 1:
            return upload.decimal_separator
        raise ApiError(
            422,
            "ambiguous_decimal_separator",
            "The numbers can be read with a decimal point or a decimal comma. Choose which.",
            details={"decimal_separators": possible},
        )
    if body.decimal_separator not in possible:
        raise _bad_mapping(
            "The numbers of the file do not have the chosen decimal separator.",
            targets=[],
            columns=[],
        )
    return body.decimal_separator


class IngestService:
    """Uploads, the queue of jobs and the worker of one API process.

    ``start`` and ``close`` belong to the lifespan of the application: a job lives as long as the
    event loop it was started in.
    """

    def __init__(self, state: AppState) -> None:
        self.state = state
        self.settings = state.settings
        self.manager = state.workspaces
        self.store = state.workspaces.store
        self._lock = asyncio.Lock()  # one child at a time
        self._worker = WorkerProcess(self.settings)
        self._tasks: set[asyncio.Task[None]] = set()  # the loop keeps weak references only
        self._active: set[str] = set()  # jobs that this process is going to finish
        self._counting = threading.Lock()  # two uploads at once must not both take the last place
        self._receiving: set[str] = set()  # uploads that arrive or are inspected now

    # ---- lifespan ----

    async def start(self) -> None:
        """Clean up after a process that was stopped. Touches nothing if nothing was uploaded."""
        self._lock = asyncio.Lock()
        self._worker = WorkerProcess(self.settings)
        await asyncio.to_thread(self._recover)

    def _recover(self) -> None:
        self.manager.recover()
        for path in self._upload_dirs():
            if not (path / _DESCRIPTION).is_file():  # the inspection never finished
                remove_tree(path, self.settings.uploads_dir, attempts=1)
        self._expire()

    async def close(self) -> None:
        """Stop the child; the running and the waiting jobs end as ``interrupted``."""
        await asyncio.to_thread(self._worker.close)
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- upload ----

    def _upload_dirs(self) -> list[Path]:
        try:
            entries = list(self.settings.uploads_dir.iterdir())
        except OSError:
            return []
        return [p for p in entries if _UPLOAD_ID.fullmatch(p.name)]

    def _expire(self) -> None:
        now = datetime.now(UTC).timestamp()
        for path in self._upload_dirs():
            if path.name in self._receiving:  # a slow line may need longer than the TTL
                continue
            with suppress(OSError):
                if now - path.stat().st_mtime > self.settings.ingest_upload_ttl_seconds:
                    remove_tree(path, self.settings.uploads_dir, attempts=1)

    def _of(self, owner_id: str) -> list[Path]:
        """The uploads of one person."""
        found = []
        for path in self._upload_dirs():
            with suppress(OSError):
                if (path / _OWNER).read_text(encoding="utf-8") == owner_id:
                    found.append(path)
        return found

    def _evict(self, own: list[Path]) -> bool:
        """Remove the oldest upload of a person that is probably abandoned; ``True`` when there is
        room."""
        ages: list[tuple[float, Path]] = []
        now = datetime.now(UTC).timestamp()
        for path in own:
            with suppress(OSError):  # without a description it is still being received
                ages.append((now - (path / _DESCRIPTION).stat().st_mtime, path))
        age, oldest = max(ages, default=(0.0, Path()))
        return age > _IN_USE_SECONDS and remove_tree(oldest, self.settings.uploads_dir, attempts=1)

    def _new_upload_dir(self, owner_id: str) -> Path:
        cfg = self.settings
        with self._counting:
            self._expire()
            own = self._of(owner_id)
            full = len(own) >= cfg.ingest_max_uploads and not self._evict(own)
            if full or len(self._upload_dirs()) >= cfg.ingest_max_uploads_total:
                raise ApiError(
                    429,
                    "too_many_uploads",
                    "Too many files wait to be used. Load one of them, or try again later.",
                    headers=_RETRY,
                )
            path = cfg.uploads_dir / f"up_{secrets.token_hex(16)}"
            self._receiving.add(path.name)
            path.mkdir(parents=True)
            (path / _OWNER).write_text(owner_id, encoding="utf-8")
            return path

    async def upload(self, request: Request, visitor: User | None) -> UploadResponse:
        """Receive, check and describe one file.

        Raises:
            ApiError: see the contract in ``docs/adr/0026``; nothing of a refused file is kept.
        """
        try:
            return await self._upload(request, get_user(visitor).id)
        except ApiError as exc:
            exc.unread_body = True
            raise
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            full = ApiError(507, "storage_full", STORAGE_FULL)
            full.unread_body = True
            raise full from exc

    async def _upload(self, request: Request, owner_id: str) -> UploadResponse:
        max_bytes = self.settings.ingest_max_bytes
        check_length(request, max_bytes)
        path = await asyncio.to_thread(self._new_upload_dir, owner_id)
        try:
            response = await self._receive(request, path, owner_id)
            if await request.is_disconnected():  # nobody will ever use it
                raise ApiError(400, "upload_cancelled", "The upload was cancelled.")
            return response
        except BaseException:  # also when the client goes away
            await asyncio.to_thread(remove_tree, path, self.settings.uploads_dir)
            raise
        finally:
            self._receiving.discard(path.name)

    async def _receive(self, request: Request, path: Path, owner_id: str) -> UploadResponse:
        received = path / "received"
        name, size = await receive_file(
            request,
            received,
            self.settings.ingest_max_bytes,
            idle=self.settings.ingest_receive_idle_seconds,
            total=self.settings.ingest_receive_timeout_seconds,
        )
        extension = split_name(name)[1]
        if extension not in EXTENSIONS:
            raise ApiError(
                415,
                "unsupported_file_type",
                f"This type of file is not supported. Accepted: {', '.join(EXTENSIONS)}. "
                "A spreadsheet can be saved as CSV.",
                details={"extensions": list(EXTENSIONS)},
            )
        await asyncio.to_thread(os.replace, received, path / f"{SOURCE_STEM}{extension}")
        async with self._lock:
            found = await asyncio.to_thread(self._inspect, path, extension)
        # From here on everything reads the text copy; a packed original would only fill the disk.
        original = path / f"{SOURCE_STEM}{extension}"
        if original.name != TEXT_COPY:
            await asyncio.to_thread(original.unlink)
        free = self._free_name(split_name(name)[0], owner_id)
        response = self._describe(path.name, name, size, extension, found, free)
        text = response.model_dump_json()
        await asyncio.to_thread((path / _DESCRIPTION).write_text, text, encoding="utf-8")
        return response

    def _inspect(self, path: Path, extension: str) -> InspectionResult:
        work = path / "tmp"
        work.mkdir()
        out = self._worker.run(
            ["inspect", path.name, extension], work, self.settings.ingest_inspect_timeout_seconds
        )
        remove_tree(work, path)
        if isinstance(out, InspectionResult):
            return out
        if not isinstance(out, WorkerError):
            raise ApiError(500, "internal_error", _INTERNAL)
        if out.code == "interrupted":
            raise ApiError(503, "shutting_down", "The server is stopping. Upload the file again.")
        if out.code == "file_too_large":
            raise ApiError(413, out.code, out.message)
        if out.code == "storage_full":
            raise ApiError(507, out.code, out.message)
        if out.code in ("out_of_memory", "timeout"):
            raise ApiError(413, "file_too_large", out.message)
        if out.code == "internal_error":  # the file made the reader fail in a way nobody foresaw
            raise ApiError(
                422, "unreadable_file", "The file cannot be read. Save it as CSV UTF-8 and retry."
            )
        details = {"columns": out.columns} if out.columns else None
        raise ApiError(422, out.code, out.message, details=details)

    def _describe(
        self,
        upload_id: str,
        name: str,
        size: int,
        extension: str,
        found: InspectionResult,
        suggested_name: str,
    ) -> UploadResponse:
        most = self.settings.ingest_max_segment_values
        base = self.state.catalogs[self.settings.profile].profile.currency.code
        expires = datetime.now(UTC) + timedelta(seconds=self.settings.ingest_upload_ttl_seconds)
        return UploadResponse(
            upload_id=upload_id,
            file_name=name,
            format=EXTENSIONS[extension],
            size_bytes=size,
            rows=found.rows,
            delimiter=found.delimiter if extension in (".csv", ".csv.gz") else None,
            decimal_separator=found.decimal_separator,
            decimal_separators=[
                ChoiceOut(id=d, label=DECIMALS[d]) for d in found.decimal_separators
            ],
            columns=[
                IngestColumn(
                    name=c.name,
                    type=c.type,
                    empty=c.empty,
                    distinct=c.distinct,
                    date_formats=list(c.date_formats),
                )
                for c in found.columns
            ],
            preview=found.preview,
            targets=[
                IngestTarget(
                    id=t.id,
                    label=t.label,
                    description=t.description,
                    required=t.required,
                    one_of=t.one_of,
                    accepts=list(t.accepts),
                )
                for t in TARGETS
            ],
            suggested_mapping=suggest_mapping(found.columns, most),
            date_formats=[ChoiceOut(id=i, label=f.label) for i, f in DATE_FORMATS.items()],
            currencies=[ChoiceOut(id=c, label=f"{c}, {n}") for c, (n, _) in CURRENCIES.items()],
            default_currency=base if base in CURRENCIES else next(iter(CURRENCIES)),
            suggested_name=suggested_name,
            limits=limits_out(self.settings),
            expires_at=expires.replace(microsecond=0),
        )

    def _taken(self, name: str, owner_id: str) -> bool:
        labels = {name_key(c.profile.label) for c in self.state.catalogs.values()}
        return name_key(name) in labels or self.store.name_taken(name, owner_id)

    def _free_name(self, stem: str, owner_id: str) -> str:
        """The file name as a workspace name, with a number if the owner has it already."""
        try:
            name = clean_name(" ".join(stem.replace("_", " ").split())[:_MAX_NAME])
        except ApiError:
            name = "Uploaded file"
        for n in range(2, self.settings.ingest_max_workspaces + 3):
            candidate = name if n == 2 else f"{name[: _MAX_NAME - 4].rstrip()} {n - 1}"
            if not self._taken(candidate, owner_id):
                return candidate
        return name

    def _load_upload(self, upload_id: str, owner_id: str) -> UploadResponse:
        path = self.settings.uploads_dir / upload_id
        try:
            if not _UPLOAD_ID.fullmatch(upload_id):
                raise ValueError
            if (path / _OWNER).read_text(encoding="utf-8") != owner_id:
                raise ValueError
            text = (path / _DESCRIPTION).read_text(encoding="utf-8")
            upload = UploadResponse.model_validate_json(text)
            if upload.expires_at <= datetime.now(UTC):
                raise ValueError
        except (OSError, ValueError) as exc:  # a ValidationError is a ValueError
            raise ApiError(
                404, "unknown_upload", "The uploaded file is no longer there. Upload it again."
            ) from exc
        return upload

    # ---- run ----

    async def run(self, body: IngestRunRequest, owner_id: str) -> IngestRunResponse:
        """Check the choices, reserve a workspace and queue the job.

        Raises:
            ApiError: 404, 409, 422 or 429; nothing is reserved then.
        """
        if self._worker.closing:
            raise ApiError(503, "shutting_down", "The server is stopping. Try again.")
        # Not cancelled with the request: a reserved workspace must get its task.
        return await asyncio.shield(asyncio.ensure_future(self._launch(body, owner_id)))

    async def _launch(self, body: IngestRunRequest, owner_id: str) -> IngestRunResponse:
        job = await asyncio.to_thread(self._prepare, body, owner_id)
        task = asyncio.create_task(self._work(job))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return IngestRunResponse(job_id=job.job_id, workspace_id=job.workspace_id, status="queued")

    def _prepare(self, body: IngestRunRequest, owner_id: str) -> _Job:
        cfg = self.settings
        upload = self._load_upload(body.upload_id, owner_id)
        name = clean_name(body.workspace_name)
        mapping = body.column_mapping
        check_mapping(mapping, upload)
        date_format = chosen_date_format(body, upload)
        decimal = chosen_decimal(body, upload)
        currency = body.currency or upload.default_currency
        if currency not in CURRENCIES:
            raise ApiError(
                422,
                "unknown_currency",
                "Choose a currency from the list.",
                details={"currencies": list(CURRENCIES)},
            )
        workspace_id = f"ws_{secrets.token_hex(6)}"
        try:
            profile = build_profile(
                UploadSpec(
                    workspace_id=workspace_id,
                    name=name,
                    columns={t.id: mapping[t.id] for t in TARGETS if t.id in mapping},
                    date_format=date_format,  # type: ignore[arg-type]  # one of the column's own
                    delimiter=upload.delimiter or ",",
                    decimal=decimal,
                    currency=currency,
                ),
                self.state.catalogs[cfg.profile].registry,
            )
        except ValidationError as exc:
            log.exception("no profile can be made from a mapping")
            raise _bad_mapping(
                "This mapping cannot be used. Choose other columns.",
                targets=list(mapping),
                columns=list(mapping.values()),
            ) from exc
        job_id = f"job_{secrets.token_hex(16)}"
        self._active.add(job_id)
        try:
            self._reserve(job_id, workspace_id, owner_id, name, upload.file_name)
            try:
                self._fill(workspace_id, body.upload_id, profile)
            except BaseException:
                self._fail(job_id, workspace_id, "internal_error", _INTERNAL)
                raise
        except BaseException:
            self._active.discard(job_id)
            raise
        return _Job(job_id, workspace_id, body.upload_id, profile, _status_note(mapping, upload))

    def _reserve(
        self, job_id: str, workspace_id: str, owner_id: str, name: str, source_file: str
    ) -> None:
        cfg = self.settings
        duplicate = ApiError(
            409,
            "duplicate_workspace_name",
            "A data set with this name exists. Choose another name.",
            details={"name": name},
        )
        if name_key(name) in {name_key(c.profile.label) for c in self.state.catalogs.values()}:
            raise duplicate
        try:
            self.store.reserve(
                job_id=job_id,
                workspace_id=workspace_id,
                owner_id=owner_id,
                name=name,
                source_file=source_file,
                max_workspaces=cfg.ingest_max_workspaces,
                max_total=cfg.ingest_max_workspaces_total,
                max_waiting=cfg.ingest_max_waiting_jobs,
                max_waiting_total=cfg.ingest_max_waiting_jobs_total,
            )
        except DuplicateNameError as exc:
            raise duplicate from exc
        except TooManyWorkspacesError as exc:
            raise ApiError(
                409,
                "too_many_workspaces",
                "The server has no room for another workspace. Try again later."
                if exc.server
                else f"You already have {cfg.ingest_max_workspaces} workspaces. Delete one first.",
            ) from exc
        except TooManyJobsError as exc:
            raise ApiError(
                429,
                "too_many_jobs",
                "Too many files wait to be loaded. Try again when one is done.",
                headers=_RETRY,
            ) from exc

    def _fill(self, workspace_id: str, upload_id: str, profile: Profile) -> None:
        """Put the file into the workspace (the upload stays for another try) and add the
        profile. A second name for the same file takes no space; a copy is the way out where the
        file system has no hard links."""
        raw = self.settings.workspace_dir(workspace_id) / "raw"
        raw.mkdir(parents=True)
        source = self.settings.uploads_dir / upload_id / TEXT_COPY
        try:
            os.link(source, raw / TEXT_COPY)
        except OSError:
            shutil.copyfile(source, raw / TEXT_COPY)
        self._write_profile(profile)

    def _write_profile(self, profile: Profile) -> None:
        path = self.settings.profile_path(profile.id)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(to_yaml(profile), encoding="utf-8", newline="\n")
        os.replace(temporary, path)

    async def _work(self, job: _Job) -> None:
        try:
            async with self._lock:
                await asyncio.to_thread(self._execute, job)
        except Exception:  # not even the failure could be written; `_settle` does it later
            log.exception("a job could not be closed", extra={"job_id": job.job_id})
        finally:
            self._active.discard(job.job_id)

    def _settle(self) -> None:
        """Close the jobs that nobody works on any more, because their end could not be stored.

        A job counts as lost only when it is in neither of two looks at the active ones: it may
        begin or end while the table is read.
        """
        before = set(self._active)
        lost = [j for j in self.store.unfinished_jobs() if j.job_id not in before]
        for job in lost:
            if job.job_id not in self._active:
                self._fail(job.job_id, job.workspace_id, "internal_error", _INTERNAL)

    def _execute(self, job: _Job) -> None:
        """Run one job to its end; every way out leaves a finished job."""
        try:
            if not self._worker.closing:
                self.store.start(job.job_id)
            assert job.profile.ingest is not None
            titles = {r.code: r.title for r in job.profile.ingest.rules}

            def on_stage(event: StageEvent) -> None:
                counts = event.gate.by_rule.items() if event.gate else ()
                rows = [RuleRows(c, titles.get(c, c), n) for c, n in sorted(counts)]
                self.store.stage(job.job_id, event.stage, event.gate, rows)

            work = self.settings.workspace_dir(job.workspace_id) / "tmp"
            work.mkdir()
            out = self._worker.run(
                ["run", job.workspace_id], work, self.settings.ingest_job_timeout_seconds, on_stage
            )
            remove_tree(work, work.parent)
            if isinstance(out, RunResult):
                remove_tree(work.with_name("raw"), work.parent)  # the database holds the result
                notes = [*job.notes, *out.notes, *self._finish_profile(job, out)]
                self.store.succeed(job.job_id, job.workspace_id, out.run_id, notes)
                remove_tree(self.settings.uploads_dir / job.upload_id, self.settings.uploads_dir)
                return
            error = out if isinstance(out, WorkerError) else None
            code, message = (error.code, error.message) if error else ("internal_error", _INTERNAL)
        except Exception:
            log.exception("an ingest job failed", extra={"job_id": job.job_id})
            code, message = "internal_error", _INTERNAL
        self._fail(job.job_id, job.workspace_id, code, message)

    def _finish_profile(self, job: _Job, result: RunResult) -> list[str]:
        """Try the What-If on the published data and write the final profile; returns notes."""
        self._write_profile(with_whatif(job.profile, months=result.months, reason=None))
        # As every later request loads it: from the written file.
        catalog = Catalog.load(
            self.settings.registry_path, self.settings.profile_path(job.workspace_id)
        )
        con = open_readonly(self.settings, self.settings.analytic_path(job.workspace_id))
        try:
            reason = unavailable_reason(con, catalog)
        finally:
            con.close()
        if reason is None:
            return []
        note = f"What-If is not available: {reason}"
        self._write_profile(with_whatif(job.profile, months=result.months, reason=note))
        return [note]

    def _fail(self, job_id: str, workspace_id: str, code: str, message: str) -> None:
        self.store.fail(job_id, workspace_id, code, message)
        self.store.remove_traces(workspace_id)
        self.manager.discard(workspace_id)

    # ---- answers ----

    def job(self, job_id: str, owner_id: str) -> IngestJobResponse:
        """State of a job.

        Raises:
            ApiError: 404 ``unknown_job``, also for a job of somebody else.
        """
        self._settle()
        job = self.store.job(job_id)
        if job is None or job.owner_id != owner_id:
            raise ApiError(404, "unknown_job", "No such job.")
        return IngestJobResponse(
            job_id=job.job_id,
            workspace_id=job.workspace_id,
            workspace_name=job.workspace_name,
            status=job.status,
            stage=job.stage,
            stages=_stages(job),
            rows_in=job.rows_in,
            rows_passed=job.rows_passed,
            rows_quarantined=job.rows_quarantined,
            rows_warned=job.rows_warned,
            quarantined_by_rule=[
                RuleRowsOut(code=r.code, title=r.title, rows=r.rows) for r in job.by_rule
            ],
            notes=job.notes,
            error=None
            if job.error is None
            else JobErrorOut(code=job.error[0], message=job.error[1]),
            created_at=job.created_at,
            finished_at=job.finished_at,
        )

    def workspaces(self, visitor: User | None) -> WorkspaceListResponse:
        """The base data set, the other built-in ones that are published, then the visitor's own."""
        self._settle()
        self.manager.sweep()
        base = self.settings.profile
        ids = [base, *(p for p in self.state.catalogs if p != base)]
        out = []
        for pid in ids:
            path = self.settings.analytic_path(pid)
            if pid != base and not path.is_file():
                continue
            profile = self.state.catalogs[pid].profile
            out.append(
                WorkspaceOut(
                    id=pid,
                    name=profile.label,
                    kind="base" if pid == base else "builtin",
                    readonly=True,
                    data_label=profile.data_label,
                    run_id=self.manager.run_id(path),
                    source_file=None,
                    rows_passed=None,
                    rows_quarantined=None,
                    created_at=None,
                )
            )
        out += [
            WorkspaceOut(
                id=w.workspace_id,
                name=w.name,
                kind="upload",
                readonly=False,
                data_label="Uploaded data",
                run_id=w.run_id,
                source_file=w.source_file,
                rows_passed=w.rows_passed,
                rows_quarantined=w.rows_quarantined,
                created_at=w.created_at,
            )
            for w in self.manager.ready(visitor.id if visitor else None)
        ]
        return WorkspaceListResponse(workspaces=out)

    def delete(self, workspace_id: str, owner_id: str) -> None:
        """Delete a workspace of its owner.

        Raises:
            ApiError: 403 ``workspace_readonly``, or 404 ``unknown_workspace``, also for a
                workspace of somebody else.
        """
        if workspace_id in self.state.catalogs:
            raise ApiError(403, "workspace_readonly", "A built-in data set cannot be deleted.")
        if not self.manager.delete(workspace_id, owner_id):
            raise ApiError(404, "unknown_workspace", "No such workspace.")


def _status_note(mapping: dict[str, str], upload: UploadResponse) -> tuple[str, ...]:
    """How yes and no in the status column are read, when it holds nothing else."""
    column = mapping.get("status")
    kind = next((c.type for c in upload.columns if c.name == column), None)
    if column is None or kind not in ("boolean", "integer"):
        return ()
    yes = "cancelled" if yes_means_cancelled(column) else "kept"
    return (f"In the column '{column}', 1, true and yes were read as {yes} rows.",)


def _stages(job: StoredJob) -> list[StageOut]:
    """Status of every stage: the ones before the current one are done, later ones pending."""
    order = [stage for stage, _ in STAGES]
    at = order.index(job.stage) if job.stage is not None else -1
    current: StageStatus = {
        "queued": "pending",
        "running": "running",
        "succeeded": "done",
        "failed": "failed",
    }[job.status]  # type: ignore[assignment]
    return [
        StageOut(
            id=stage,
            label=label,
            status="done" if i < at else current if i == at else "pending",
        )
        for i, (stage, label) in enumerate(STAGES)
    ]
