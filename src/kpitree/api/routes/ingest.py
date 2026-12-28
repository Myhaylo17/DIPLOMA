"""Data ingest: ``/ingest/*`` (sample, upload, run, job) and ``/workspaces`` (ADR-0026)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request, Response

from kpitree.api.errors import ERROR_RESPONSES, ApiError, ErrorResponse
from kpitree.api.ingest_schemas import (
    IngestJobResponse,
    IngestRunRequest,
    IngestRunResponse,
    UploadResponse,
    WorkspaceListResponse,
)

router = APIRouter(tags=["ingest"], responses=ERROR_RESPONSES)


def _errors(**texts: str) -> dict[int | str, dict[str, Any]]:
    return {int(k[1:]): {"model": ErrorResponse, "description": text} for k, text in texts.items()}


_FILE_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}
JobId = Annotated[str, Path(description="Job id of `POST /ingest/run`.")]
WorkspaceId = Annotated[str, Path(description="Workspace id of `GET /workspaces`.")]


def _todo() -> ApiError:
    return ApiError(501, "not_implemented", "Not implemented yet.")


@router.get(
    "/ingest/sample",
    operation_id="ingest_sample",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def ingest_sample() -> Response:
    """A small valid CSV (synthetic) to try the upload with."""
    raise _todo()


@router.post(
    "/ingest/upload",
    operation_id="ingest_upload",
    response_model=UploadResponse,
    openapi_extra=_FILE_BODY,
    responses=_errors(
        _413="The file is larger than the limit",
        _415="Not one of the accepted file types",
        _429="Too many files wait to be used",
    ),
)
async def ingest_upload(request: Request) -> UploadResponse:
    """Accept one CSV, Parquet, JSON or NDJSON file; describe it and suggest a mapping."""
    raise _todo()


@router.post(
    "/ingest/run",
    operation_id="ingest_run",
    response_model=IngestRunResponse,
    status_code=202,
    responses=_errors(
        _409="A workspace with this name exists, or there are too many workspaces",
        _429="Too many jobs wait",
    ),
)
async def ingest_run(body: IngestRunRequest) -> IngestRunResponse:
    """Start the pipeline in the background; one job runs at a time, others wait."""
    raise _todo()


@router.get("/ingest/jobs/{job_id}", operation_id="ingest_job", response_model=IngestJobResponse)
def ingest_job(job_id: JobId) -> IngestJobResponse:
    """Status, current stage and data-quality counts of a job."""
    raise _todo()


@router.get("/workspaces", operation_id="workspaces", response_model=WorkspaceListResponse)
def workspaces() -> WorkspaceListResponse:
    """The protected base data set and every uploaded workspace that is ready."""
    raise _todo()


@router.delete(
    "/workspaces/{workspace_id}",
    operation_id="delete_workspace",
    status_code=204,
    response_class=Response,
    responses=_errors(_403="A built-in data set cannot be deleted"),
)
def delete_workspace(workspace_id: WorkspaceId) -> None:
    """Delete an uploaded workspace, its files and its saved scenarios."""
    raise _todo()
