"""One error format for the whole API (KB §5): ``{code, message, trace_id, details}``.

Handlers never put SQL text, file paths or stack traces into a response; those go to the log
together with the same ``trace_id``.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from kpitree.api.early_answer import AnswerBeforeBody
from kpitree.common.errors import EngineError, KpiTreeError, RequestError

log = logging.getLogger("kpitree.api")
MAX_PROBLEMS = 20  # of a request that is not valid; the answer says how many there are in all
MAX_PROBLEM_TEXT = 200


class ErrorResponse(BaseModel):
    """Body of every non-2xx response."""

    code: str
    message: str
    trace_id: str
    details: dict[str, Any] | None = None


class ApiError(Exception):
    """An error with an HTTP status, a stable machine code and a message safe to show."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.unread_body = False  # the client may still be sending (see early_answer)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


# Documented on every route so the OpenAPI snapshot shows the error model.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Unknown profile, scenario or explain key"},
    422: {"model": ErrorResponse, "description": "Invalid request"},
    503: {"model": ErrorResponse, "description": "Analytic data not available (retry shortly)"},
}

_HTTP_CODES = {
    400: "bad_request",
    401: "sign_in_required",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    429: "too_many_requests",
}


def trace_id_of(request: Request) -> str:
    """Trace id set by the middleware (a fresh one outside it)."""
    value = getattr(request.state, "trace_id", None)
    return str(value) if value else "untraced"


def _json(
    request: Request,
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    trace = trace_id_of(request)
    body = ErrorResponse(code=code, message=message, trace_id=trace, details=details)
    out = {"X-Trace-Id": trace, **(headers or {})}
    if status >= 500:  # raised outside CORSMiddleware: add what a browser needs to read the body
        origin = request.headers.get("origin")
        state = getattr(request.app.state, "kpitree", None)
        if origin and state is not None and origin in state.settings.cors_origin_list:
            out |= {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=out)


def error_response(request: Request, exc: ApiError) -> Response:
    """The answer for an error, also where no handler runs (in a middleware)."""
    response = _json(request, exc.status, exc.code, exc.message, exc.details, exc.headers)
    return AnswerBeforeBody(response) if exc.unread_body else response


def _safe_context(context: dict[str, object]) -> dict[str, Any]:
    """Context of a project error as JSON-safe values (no paths: they are dropped)."""
    drop = {"file", "path", "dir", "errors"}
    return {
        k: v if isinstance(v, int | float | bool | str) else str(v)
        for k, v in context.items()
        if k not in drop
    }


def _clipped(text: str) -> str:
    return text if len(text) <= MAX_PROBLEM_TEXT else f"{text[:MAX_PROBLEM_TEXT]}…"


def validation_details(exc: RequestValidationError) -> dict[str, Any]:
    """The first problems of a request and their number.

    What was sent is never repeated (``input`` and ``ctx`` of Pydantic), and a name in ``where``,
    which the client can choose, is cut: the size of the answer does not depend on the request.
    """
    errors = exc.errors()
    return {
        "errors": [
            {
                "where": _clipped(".".join(_clipped(str(p)) for p in e["loc"][:10])),
                "problem": _clipped(str(e["msg"])),
            }
            for e in errors[:MAX_PROBLEMS]
        ],
        "total": len(errors),
    }


def install_error_handlers(app: FastAPI) -> None:
    """Register handlers that turn every failure into :class:`ErrorResponse`."""

    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError) -> Response:
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = validation_details(exc)
        return _json(request, 422, "validation_error", "The request is not valid.", details)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return _json(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestError)
    async def _request(request: Request, exc: RequestError) -> JSONResponse:
        return _json(request, 422, "invalid_request", exc.message, _safe_context(exc.context))

    @app.exception_handler(EngineError)
    async def _engine(request: Request, exc: EngineError) -> JSONResponse:
        log.warning("engine error", extra={"trace_id": trace_id_of(request), "error": str(exc)})
        return _json(request, 422, "engine_error", exc.message, _safe_context(exc.context))

    @app.exception_handler(KpiTreeError)
    async def _project(request: Request, exc: KpiTreeError) -> JSONResponse:
        log.error("project error", extra={"trace_id": trace_id_of(request), "error": str(exc)})
        return _json(request, 500, "internal_error", "The server could not serve the request.")

    @app.exception_handler(duckdb.Error)
    async def _duckdb(request: Request, exc: duckdb.Error) -> JSONResponse:
        log.error("duckdb error", extra={"trace_id": trace_id_of(request), "error": str(exc)})
        return _json(request, 500, "internal_error", "The server could not serve the request.")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"trace_id": trace_id_of(request)})
        return _json(request, 500, "internal_error", "The server could not serve the request.")
