"""Application factory (ADR-0005, ADR-0008, ADR-0017)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from kpitree.api.context import AppState, load_catalogs
from kpitree.api.errors import install_error_handlers
from kpitree.api.ingest_service import IngestService
from kpitree.api.routes import (
    audit,
    auth,
    backtest,
    benchmarks,
    blast,
    concentration,
    decomposition,
    goal_seek,
    health,
    ingest,
    lineage,
    meta,
    overview,
    quality,
    releases,
    scenarios,
    surface,
    whatif,
)
from kpitree.api.scenarios import ScenarioStore
from kpitree.api.visitor import install_visitors
from kpitree.auth.diagnose import log_configuration
from kpitree.auth.service import AuthService
from kpitree.auth.settings import AuthSettings
from kpitree.common.logging import configure_logging
from kpitree.common.settings import Settings

API_PREFIX = "/api/v1"
log = logging.getLogger("kpitree.api")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Uploads that a stopped process left behind are cleaned up; ours are stopped at the end."""
    log_configuration(app.state.auth.cfg)
    service: IngestService = app.state.ingest
    await service.start()
    try:
        yield
    finally:
        await service.close()
        app.state.auth.close()


def _operation_id(route: APIRoute) -> str:
    return route.name


def create_app(
    settings: Settings | None = None, auth_service: AuthService | None = None
) -> FastAPI:
    """Build the API: loads and validates every profile now, opens no database.

    Args:
        settings: Settings (defaults to the environment).
        auth_service: The sign-in (defaults to the environment).

    Raises:
        ConfigError: if a profile is invalid or the default profile does not exist.
    """
    cfg = settings or Settings()
    configure_logging(cfg.log_level)
    app = FastAPI(
        title="KPI Tree & What-If Simulator API",
        version="1.0.0",
        description=(
            "Local API of the KPI tree: LMDI decomposition, What-If, SCD2 point-in-time audit "
            "and data quality. Periods are half-open `[from, to)` in business dates "
            "(Europe/Kyiv). Every number is `{value, explain_key}`."
        ),
        generate_unique_id_function=_operation_id,
        lifespan=_lifespan,
    )
    app.state.kpitree = AppState(cfg, load_catalogs(cfg), ScenarioStore(cfg.app_state_db))
    app.state.ingest = IngestService(app.state.kpitree)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id"],
    )

    visitors = auth_service or AuthService(AuthSettings(), cfg.app_state_db)
    install_visitors(app, visitors, cfg.cors_origin_list)

    @app.middleware("http")
    async def trace(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = uuid.uuid4().hex
        request.state.trace_id = trace_id
        response = await call_next(request)
        response.headers["X-Trace-Id"] = trace_id
        return response

    install_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(meta.router, prefix=API_PREFIX)
    app.include_router(decomposition.router, prefix=API_PREFIX)
    app.include_router(concentration.router, prefix=API_PREFIX)
    app.include_router(whatif.router, prefix=API_PREFIX)
    app.include_router(scenarios.router, prefix=API_PREFIX)
    app.include_router(surface.router, prefix=API_PREFIX)
    app.include_router(goal_seek.router, prefix=API_PREFIX)
    app.include_router(backtest.router, prefix=API_PREFIX)
    app.include_router(overview.router, prefix=API_PREFIX)
    app.include_router(audit.router, prefix=API_PREFIX)
    app.include_router(releases.router, prefix=API_PREFIX)
    app.include_router(benchmarks.router, prefix=API_PREFIX)
    app.include_router(quality.router, prefix=API_PREFIX)
    app.include_router(blast.router, prefix=API_PREFIX)
    app.include_router(lineage.router, prefix=API_PREFIX)
    app.include_router(ingest.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    return app
