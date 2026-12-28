"""Messages between the API and its ingest worker: one JSON object per line (ADR-0026).

The API may not import the ETL (ADR-0003) and starts it as a child process. Everything the child
has to say goes through these models: its standard output holds nothing else, its log is on the
standard error output.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from kpitree.common.values import DateFormat, Decimal

StageId = Literal["raw", "bronze", "dq_gate", "silver", "gold", "publish"]
STAGES: Final[tuple[tuple[StageId, str], ...]] = (
    ("raw", "Raw"),
    ("bronze", "Bronze"),
    ("dq_gate", "DQ Gate"),
    ("silver", "Silver"),
    ("gold", "Gold"),
    ("publish", "Publish"),
)
ColumnType = Literal["integer", "number", "date", "boolean", "text"]


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ColumnInfo(_Message):
    """A column of the file.

    Attributes:
        distinct: Different values, counted up to one more than a segment may have.
        date_formats: Every format that nearly all values of the column fit.
        status_words: Whether nearly all values are words the pipeline knows as a status.
    """

    name: str
    type: ColumnType
    empty: int
    distinct: int
    date_formats: list[DateFormat]
    status_words: bool


class InspectionResult(_Message):
    """What the file holds. The last line of a successful inspection.

    ``decimal_separators`` are the ones the numbers may be read with: more than one means that the
    file does not say which. ``decimal_separator`` is the more likely of them.
    """

    type: Literal["inspection"] = "inspection"
    rows: int
    delimiter: Literal[",", ";", "\t", "|"]
    decimal_separator: Decimal
    decimal_separators: list[Decimal]
    columns: list[ColumnInfo]
    preview: list[list[str | None]]


class GateCounts(_Message):
    """Result of the data-quality gate; ``by_rule`` counts the quarantined rows per error rule."""

    rows_in: int
    rows_passed: int
    rows_quarantined: int
    rows_warned: int
    by_rule: dict[str, int]


class StageEvent(_Message):
    """A stage of the pipeline has started; with ``gate`` the DQ gate has finished."""

    type: Literal["stage"] = "stage"
    stage: StageId
    gate: GateCounts | None = None


class RunResult(_Message):
    """The database is published. The last line of a successful run.

    ``notes`` are sentences for the user about rows that no rule has touched.
    """

    type: Literal["result"] = "result"
    run_id: str
    months: int
    notes: list[str] = []


STORAGE_FULL = "The disk of the server is full. Delete a workspace, or try a smaller file."


class WorkerError(_Message):
    """The file cannot be used; ``message`` is for people and holds no path and no SQL."""

    type: Literal["error"] = "error"
    code: str
    message: str
    columns: list[str] = []


WorkerMessage = Annotated[
    InspectionResult | StageEvent | RunResult | WorkerError, Field(discriminator="type")
]
MESSAGES: Final[TypeAdapter[WorkerMessage]] = TypeAdapter(WorkerMessage)
