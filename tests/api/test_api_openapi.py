"""The API contract: committed snapshot, error model and ``explain_key`` on every number."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from _support import ROOT
from kpitree.api.app import create_app
from kpitree.api.openapi import render
from kpitree.common.settings import Settings

# Numeric fields that are not indicators: counts of rows or draws, indexes, configuration of a
# slider or a coverage level. Everything else in a response must be a ``Num`` (KB §5).
EXEMPT: dict[str, str] = {
    "Num.value": "the wrapper itself",
    "MethodOut.elapsed_us": "measured wall time of a method; differs on every call",
    "PeriodOut.days": "length of a period in days",
    "WeekOut.index": "week index",
    "WeekOut.base_days": "days of the week inside the period",
    "WeekOut.comparison_days": "days of the week inside the period",
    "MethodOut.permutations": "number of factor orders tried",
    "WhatIfResponse.n_draws": "number of Monte Carlo draws",
    "IntervalOut.coverage": "nominal coverage of an interval",
    "TornadoOut.rank": "rank",
    "ModelInfo.n_cells": "size of the fit",
    "ModelInfo.n_dropped": "size of the fit",
    "ModelInfo.n_clusters": "size of the fit",
    "ModelInfo.n_periods": "size of the fit",
    "VersionOut.version": "version number",
    "QuarantineItem.extract_seq": "watermark of the source row",
    "QuarantineItem.booking_id": "identifier of the source row",
    "QuarantineResponse.total": "pagination",
    "QuarantineResponse.limit": "pagination",
    "QuarantineResponse.offset": "pagination",
    "LeverOut.min": "slider range (configuration)",
    "LeverOut.max": "slider range (configuration)",
    "LeverOut.step": "slider step (configuration)",
    "WhatIfMeta.u_cap": "configuration of the profile",
    "WhatIfMeta.n_draws": "configuration of the profile",
    "WhatIfMeta.tornado_step": "configuration of the profile",
    "WhatIfMeta.baseline_months": "configuration of the profile",
    "SurfaceRequest.size": "points per axis of the grid (a request setting)",
    "GoalSeekRequest.target_delta": "target of a search (a request setting)",
    "GoalSeekRequest.target_delta_pct": "target of a search (a request setting)",
    "SurfaceCellOut.ix": "position of a cell in the grid",
    "SurfaceCellOut.iy": "position of a cell in the grid",
    "AxisOut.step": "tick step of a chart axis (configuration)",
    "AxisOut.digits": "digits of a chart axis (configuration)",
    "TermOut.sign": "sign of a term",
    "TreeNodeOut.sign": "sign of a term",
    "TreeValueOut.sign": "sign of a term",
    "ExplainInput.value": "a substituted value shown in the drawer (the drawer explains numbers)",
    "ExplainResponse.value": "the number being explained",
    "ErrorResponse.details": "error details",
    "RunOut.payload": "stored experiment result, as written by the script",
    "NoticeOut.context": "context of a notice",
    "QueryOut.parameters": "bound query parameters",
    "IngestLimits.max_bytes": "limit of an upload (configuration)",
    "IngestLimits.max_rows": "limit of an upload (configuration)",
    "IngestLimits.max_columns": "limit of an upload (configuration)",
    "IngestLimits.max_segment_values": "limit of an upload (configuration)",
    "IngestLimits.min_months": "limit of an upload (configuration)",
    "IngestLimits.max_workspaces": "limit of an upload (configuration)",
    "IngestLimits.max_unpacked_bytes": "limit of an upload (configuration)",
    "IngestLimits.timeout_seconds": "limit of an upload (configuration)",
    "IngestLimits.compact_from_rows": "from here on a compact format is advised (configuration)",
    "AuthProviders.resend_after_seconds": "waiting time for a code (configuration)",
    "AuthProviders.code_length": "digits of a code (configuration)",
    "AuthProviders.password_min_length": "digits of a code (configuration)",
    "AuthProviders.password_max_length": "digits of a code (configuration)",
    "OtpSent.expires_in_seconds": "life of a code (configuration)",
    "OtpSent.resend_after_seconds": "waiting time for a code (configuration)",
    "UploadResponse.size_bytes": "size of a file that is not loaded yet",
    "UploadResponse.rows": "size of a file that is not loaded yet; no data set to explain it with",
    "IngestColumn.empty": "count in a file that is not loaded yet",
    "IngestColumn.distinct": "count in a file that is not loaded yet",
    "IngestJobResponse.rows_in": "progress of a job; the quality page explains it later",
    "IngestJobResponse.rows_passed": "progress of a job; the quality page explains it later",
    "IngestJobResponse.rows_quarantined": "progress of a job; the quality page explains it later",
    "IngestJobResponse.rows_warned": "progress of a job; the quality page explains it later",
    "LeftOutMonthOut.rows": "row count of a notice, next to the dates it covers",
    "RuleRowsOut.rows": "progress of a job; the quality page explains it later",
    "WorkspaceOut.rows_passed": "row count in the list of data sets, not of the open one",
    "WorkspaceOut.rows_quarantined": "row count in the list of data sets, not of the open one",
}
NUMERIC = {"number", "integer"}


def _is_numeric(prop: dict[str, Any]) -> bool:
    if prop.get("type") in NUMERIC:
        return True
    return any(x.get("type") in NUMERIC for x in prop.get("anyOf", []))


def _unwrapped_numbers(spec: dict[str, Any]) -> list[str]:
    bad = []
    for name, schema in spec["components"]["schemas"].items():
        for prop, body in schema.get("properties", {}).items():
            items = body.get("items", {})
            if (_is_numeric(body) or _is_numeric(items)) and f"{name}.{prop}" not in EXEMPT:
                bad.append(f"{name}.{prop}")
    return bad


def test_snapshot_matches_the_application(api_cfg: Settings) -> None:
    committed = (ROOT / "docs" / "openapi.json").read_text(encoding="utf-8")
    assert committed == render(create_app(api_cfg)), (
        "run `make openapi` and commit docs/openapi.json"
    )


def test_every_number_of_a_response_is_a_num(api_cfg: Settings) -> None:
    spec = create_app(api_cfg).openapi()
    assert _unwrapped_numbers(spec) == []
    assert {"Num", "ErrorResponse"} <= set(spec["components"]["schemas"])
    assert spec["components"]["schemas"]["Num"]["required"] == ["value", "explain_key"]


def test_exemptions_are_used(api_cfg: Settings) -> None:
    spec = create_app(api_cfg).openapi()
    present = {
        f"{n}.{p}"
        for n, s in spec["components"]["schemas"].items()
        for p in s.get("properties", {})
    }
    assert sorted(set(EXEMPT) - present) == [], "remove exemptions of fields that no longer exist"


def test_every_operation_documents_the_error_model_and_has_a_unique_id(api_cfg: Settings) -> None:
    spec = create_app(api_cfg).openapi()
    ids = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            ids.append(op["operationId"])
            assert "422" in op["responses"], (method, path)
            body = op["responses"]["422"]["content"]["application/json"]["schema"]
            assert body["$ref"].endswith("/ErrorResponse"), (method, path)
    assert len(ids) == len(set(ids)) == 42


def test_all_kb_endpoints_exist(api_cfg: Settings) -> None:
    paths = set(create_app(api_cfg).openapi()["paths"])
    assert {
        "/api/v1/health",
        "/api/v1/meta/schema",
        "/api/v1/overview",
        "/api/v1/decomposition",
        "/api/v1/decomposition/compare",
        "/api/v1/whatif/simulate",
        "/api/v1/whatif/scenarios",
        "/api/v1/audit/pit",
        "/api/v1/audit/release-diff",
        "/api/v1/quality/summary",
        "/api/v1/quality/quarantine",
        "/api/v1/lineage",
        "/api/v1/lineage/blast-radius",
        "/api/v1/whatif/surface",
        "/api/v1/whatif/goal-seek",
        "/api/v1/whatif/backtest",
        "/api/v1/decomposition/concentration",
        "/api/v1/lineage/explain/{key}",
        "/api/v1/benchmarks",
    } <= paths
    # The ingest was Could priority; the human approved it on 2026-12-28 (ADR-0026).
    assert {p for p in paths if "ingest" in p or "workspaces" in p} == {
        "/api/v1/ingest/limits",
        "/api/v1/ingest/sample",
        "/api/v1/ingest/upload",
        "/api/v1/ingest/run",
        "/api/v1/ingest/jobs/{job_id}",
        "/api/v1/workspaces",
        "/api/v1/workspaces/{workspace_id}",
    }
    assert not any("batches" in p for p in paths)  # Could, not approved


def test_a_422_validation_error_has_the_error_shape(client: TestClient) -> None:
    body = client.get("/api/v1/decomposition", params={"zero_mode": "x"}).json()
    assert set(body) == {"code", "message", "trace_id", "details"}
