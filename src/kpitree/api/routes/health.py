"""``GET /api/v1/health``: data version, profile and status (shell, KB §5)."""

from __future__ import annotations

from typing import Annotated, Literal

import duckdb
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from kpitree.api.context import (
    AppState,
    ProfileParam,
    analytic_path,
    data_version,
    file_version,
    get_state,
    open_readonly,
    profile_catalog,
)
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.visitor import Visitor

router = APIRouter(tags=["meta"], responses=ERROR_RESPONSES)

_META_KEYS = ("run_id", "tier", "as_of", "first_date", "etl_version", "content_hash")


class HealthResponse(BaseModel):
    """Service status for the shell (``no_data`` until the ETL has published)."""

    status: Literal["ok", "no_data"]
    profile: str
    profile_label: str
    data_label: str
    profiles: list[str]
    data_version: str | None
    data: dict[str, str]
    message: str | None = None


@router.get("/health", operation_id="health", response_model=HealthResponse)
def health(
    state: Annotated[AppState, Depends(get_state)],
    visitor: Visitor,
    profile: ProfileParam = None,
) -> HealthResponse:
    """Version of the published data, the active profile and whether data is available."""
    catalog = profile_catalog(state, profile, visitor)
    base = {
        "profile": catalog.profile.id,
        "profile_label": catalog.profile.label,
        "data_label": catalog.profile.data_label,
        "profiles": sorted(state.catalogs),
    }
    path = analytic_path(state.settings, catalog.profile.id)
    try:
        version = file_version(path)
        con = open_readonly(state.settings, path)
    except ApiError as exc:
        return HealthResponse(
            status="no_data", data_version=None, data={}, message=exc.message, **base
        )
    try:
        rows = con.execute("SELECT key, value FROM etl_meta").fetchall()
    except duckdb.Error:
        rows = []
    finally:
        con.close()
    meta = {str(k): str(v) for k, v in rows if k in _META_KEYS}
    return HealthResponse(
        status="ok",
        data_version=data_version(meta.get("content_hash"), version),
        data=meta,
        **base,
    )
