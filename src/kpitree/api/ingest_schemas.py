"""Request and response models of the data ingest and the workspaces (ADR-0026).

The contract is fixed here and in ``docs/openapi.json``; the frontend types are generated from it.
Every label a person reads (targets, stages, formats) comes from the API, so the wizard holds no
words of a domain.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

FileFormat = Literal["csv", "csv_gz", "parquet", "json", "ndjson"]
ColumnType = Literal["integer", "number", "date", "boolean", "text"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]
StageStatus = Literal["pending", "running", "done", "failed"]
StageId = Literal["raw", "bronze", "dq_gate", "silver", "gold", "publish"]
WorkspaceKind = Literal["base", "builtin", "upload"]
UploadId = Annotated[str, Field(pattern=r"^up_[0-9a-f]{32}$")]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- upload ----------------------------------------------------------------------------------


class IngestFormat(BaseModel):
    """A type of file that is accepted. ``compact`` files are several times smaller than CSV."""

    extension: str
    label: str
    compact: bool


class IngestLimits(BaseModel):
    """What the server accepts; shown before a file is chosen.

    ``max_unpacked_bytes`` is the text a compressed file may unpack to. From ``compact_from_rows``
    rows on a compact format is recommended. ``timeout_seconds`` is the longest a build may take.
    """

    max_bytes: int
    max_rows: int
    max_columns: int
    max_segment_values: int
    min_months: int
    max_workspaces: int
    max_unpacked_bytes: int
    timeout_seconds: float
    compact_from_rows: int
    extensions: list[str]
    formats: list[IngestFormat]


class IngestColumn(BaseModel):
    """A column of the uploaded file.

    ``date_formats`` lists every format that nearly all values fit (ids of
    :class:`UploadResponse.date_formats`); more than one means that the file does not say which.
    ``distinct`` counts different values and stops at ``max_segment_values + 1``.
    """

    name: str
    type: ColumnType
    empty: int
    distinct: int
    date_formats: list[str]


class IngestTarget(BaseModel):
    """A field of the metric model that a column can be mapped to.

    ``required`` targets need a column. Of the targets that share a ``one_of`` group exactly one
    needs a column. ``accepts`` lists the column types that fit.
    """

    id: str
    label: str
    description: str
    required: bool
    one_of: str | None
    accepts: list[ColumnType]


class ChoiceOut(BaseModel):
    """An option of a list: id for the request, label for people."""

    id: str
    label: str


class UploadResponse(BaseModel):
    """An accepted file: its shape, a preview and a suggested mapping (``target id -> column``).

    ``preview`` holds up to five rows as text, cells in the order of ``columns``.
    ``decimal_separators`` lists how the numbers may be read, the likely way first; more than one
    means that the file does not say which (``1.250``), and the run has to name it.
    """

    upload_id: str
    file_name: str
    format: FileFormat
    size_bytes: int
    rows: int
    delimiter: str | None
    decimal_separator: Literal[".", ","]
    decimal_separators: list[ChoiceOut]
    columns: list[IngestColumn]
    preview: list[list[str | None]]
    targets: list[IngestTarget]
    suggested_mapping: dict[str, str]
    date_formats: list[ChoiceOut]
    currencies: list[ChoiceOut]
    default_currency: str
    suggested_name: str
    limits: IngestLimits
    expires_at: datetime


# ---- run and job -----------------------------------------------------------------------------


class IngestRunRequest(_Request):
    """Start the pipeline for an upload.

    ``column_mapping`` is ``target id -> column name``. ``date_format`` may be omitted when the
    date column fits exactly one format, and ``decimal_separator`` when the file has only one;
    ``currency`` defaults to the one of the base data set.
    """

    upload_id: UploadId
    workspace_name: Annotated[str, Field(min_length=1, max_length=60)]
    column_mapping: Annotated[dict[str, str], Field(min_length=1, max_length=20)]
    date_format: Annotated[str, Field(max_length=20)] | None = None
    decimal_separator: Literal[".", ","] | None = None
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class IngestRunResponse(BaseModel):
    """The accepted job; ask ``GET /ingest/jobs/{job_id}`` how it goes."""

    job_id: str
    workspace_id: str
    status: JobStatus


class StageOut(BaseModel):
    """A step of the pipeline, in the order they run."""

    id: StageId
    label: str
    status: StageStatus


class RuleRowsOut(BaseModel):
    """Rows that one data-quality rule quarantined."""

    code: str
    title: str
    rows: int


class JobErrorOut(BaseModel):
    """Why a job failed: a stable code and a sentence that says what to do."""

    code: str
    message: str


class IngestJobResponse(BaseModel):
    """State of an ingest job.

    ``stage`` is the step that runs, or the last one that ran. The row counts are ``None`` until
    the data-quality gate has finished: ``rows_in = rows_passed + rows_quarantined``.
    """

    job_id: str
    workspace_id: str
    workspace_name: str
    status: JobStatus
    stage: StageId | None
    stages: list[StageOut]
    rows_in: int | None
    rows_passed: int | None
    rows_quarantined: int | None
    rows_warned: int | None
    quarantined_by_rule: list[RuleRowsOut]
    notes: list[str]
    error: JobErrorOut | None
    created_at: datetime
    finished_at: datetime | None


# ---- workspaces ------------------------------------------------------------------------------


class WorkspaceOut(BaseModel):
    """A data set the application can show. ``id`` is the value of the ``profile`` parameter.

    ``readonly`` data sets ship with the application and cannot be deleted. The fields about the
    file are ``None`` for them.
    """

    id: str
    name: str
    kind: WorkspaceKind
    readonly: bool
    data_label: str
    run_id: str | None
    source_file: str | None
    rows_passed: int | None
    rows_quarantined: int | None
    created_at: datetime | None


class WorkspaceListResponse(BaseModel):
    """The base data set first, then the other built-in ones, then uploads (newest first)."""

    workspaces: list[WorkspaceOut]
