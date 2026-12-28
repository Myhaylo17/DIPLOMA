"""Data ingest: ``/ingest/*`` (limits, sample, upload, run, job) and ``/workspaces`` (ADR-0026).

Own data sets need an account; every one is seen by its owner only (ADR-0028).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response

from kpitree.api.errors import ERROR_RESPONSES, ErrorResponse
from kpitree.api.ingest_schemas import (
    IngestJobResponse,
    IngestLimits,
    IngestRunRequest,
    IngestRunResponse,
    UploadResponse,
    WorkspaceListResponse,
)
from kpitree.api.ingest_service import IngestService, limits_out
from kpitree.api.visitor import SignedIn, Visitor
from kpitree.contracts.sample import sample_csv

router = APIRouter(tags=["ingest"], responses=ERROR_RESPONSES)


def _errors(**texts: str) -> dict[int | str, dict[str, Any]]:
    return {int(k[1:]): {"model": ErrorResponse, "description": text} for k, text in texts.items()}


_GUEST = "Nobody is signed in"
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


def get_service(request: Request) -> IngestService:
    """The ingest service of the application."""
    service: IngestService = request.app.state.ingest
    return service


Service = Annotated[IngestService, Depends(get_service)]


@router.get("/ingest/limits", operation_id="ingest_limits", response_model=IngestLimits)
def ingest_limits(service: Service) -> IngestLimits:
    """How large a file may be and which types are accepted, as this server is configured."""
    return limits_out(service.settings)


@router.get(
    "/ingest/sample",
    operation_id="ingest_sample",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def ingest_sample() -> Response:
    """A small valid CSV (synthetic) to try the upload with."""
    return Response(
        sample_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sample.csv"'},
    )


@router.post(
    "/ingest/upload",
    operation_id="ingest_upload",
    response_model=UploadResponse,
    openapi_extra=_FILE_BODY,
    responses=_errors(
        _401=_GUEST,
        _413="The file is larger than the limit",
        _415="Not one of the accepted file types",
        _429="Too many files wait to be used",
        _507="The disk of the server is full",
    ),
)
async def ingest_upload(request: Request, service: Service, visitor: Visitor) -> UploadResponse:
    """Accept one CSV (plain or gzip), Parquet, JSON or NDJSON file and suggest a mapping."""
    return await service.upload(request, visitor)


@router.post(
    "/ingest/run",
    operation_id="ingest_run",
    response_model=IngestRunResponse,
    status_code=202,
    responses=_errors(
        _401=_GUEST,
        _409="A workspace with this name exists, or there are too many workspaces",
        _429="Too many jobs wait",
    ),
)
async def ingest_run(body: IngestRunRequest, service: Service, user: SignedIn) -> IngestRunResponse:
    """Start the pipeline in the background; one job runs at a time, others wait."""
    return await service.run(body, user.id)


@router.get(
    "/ingest/jobs/{job_id}",
    operation_id="ingest_job",
    response_model=IngestJobResponse,
    responses=_errors(_401=_GUEST),
)
def ingest_job(job_id: JobId, service: Service, user: SignedIn) -> IngestJobResponse:
    """Status, current stage and data-quality counts of a job."""
    return service.job(job_id, user.id)


@router.get("/workspaces", operation_id="workspaces", response_model=WorkspaceListResponse)
def workspaces(service: Service, visitor: Visitor) -> WorkspaceListResponse:
    """The protected built-in data sets and, for a signed-in user, their own workspaces."""
    return service.workspaces(visitor)


@router.delete(
    "/workspaces/{workspace_id}",
    operation_id="delete_workspace",
    status_code=204,
    response_class=Response,
    responses=_errors(_401=_GUEST, _403="A built-in data set cannot be deleted"),
)
def delete_workspace(workspace_id: WorkspaceId, service: Service, user: SignedIn) -> None:
    """Delete an uploaded workspace, its files and its saved scenarios."""
    service.delete(workspace_id, user.id)
