"""``GET /benchmarks``: stored results of the experiments E1-E6 (KB §5, page 9).

Nothing is computed here: values are read from ``experiments/results/*.json`` and every number
points to the file and the JSON path it was read from.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from kpitree.api.context import AppState, Ctx, ProfileParam, get_state, profile_catalog
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import Explanation
from kpitree.api.keys import KeyMaker, Num
from kpitree.api.visitor import Visitor
from kpitree.metrics.benchmarks import ExperimentResult, list_experiments
from kpitree.metrics.models import Catalog

router = APIRouter(tags=["benchmarks"], responses=ERROR_RESPONSES)


class HeadlineOut(BaseModel):
    """A value read from a result file."""

    label: str
    unit: str
    path: str
    value: Num


class RunOut(BaseModel):
    """One result file."""

    file: str
    run_id: str | None
    data_label: str | None
    run_at: str | None
    modified: datetime
    headlines: list[HeadlineOut]
    payload: dict[str, Any]


class ExperimentOut(BaseModel):
    """An experiment card; ``status`` is ``not_run`` when no result file exists."""

    id: str
    title: str
    priority: str
    status: str
    command: str
    note: str
    runs: list[RunOut]


class BenchmarksResponse(BaseModel):
    """Experiments E1-E6 and the What-If check, as stored."""

    experiments: list[ExperimentOut]


def _experiments(results_dir: Path, catalog: Catalog) -> list[ExperimentResult]:
    real = catalog.profile.ingest is not None
    return list_experiments(results_dir, catalog.profile.id, real=real)


def build_benchmarks(results: list[ExperimentResult], profile: str) -> BenchmarksResponse:
    """API form of the stored results; keys name the file and the headline index."""
    out = []
    for r in results:
        d = r.definition
        runs = []
        for run in r.runs:
            keys = KeyMaker("bench", e=d.id, r=run.stem, p=profile)
            runs.append(
                RunOut(
                    file=run.file,
                    run_id=run.run_id,
                    data_label=run.data_label,
                    run_at=run.run_at,
                    modified=run.modified,
                    headlines=[
                        HeadlineOut(
                            label=h.label,
                            unit=h.unit,
                            path=h.path,
                            value=keys.num(h.value, f"h.{i}"),
                        )
                        for i, h in enumerate(run.headlines)
                    ],
                    payload=run.payload,
                )
            )
        out.append(
            ExperimentOut(
                id=d.id,
                title=d.title,
                priority=d.priority,
                status=r.status,
                command=d.command,
                note=d.note,
                runs=runs,
            )
        )
    return BenchmarksResponse(experiments=out)


@router.get("/benchmarks", operation_id="benchmarks", response_model=BenchmarksResponse)
def get_benchmarks(
    state: Annotated[AppState, Depends(get_state)],
    visitor: Visitor,
    profile: ProfileParam = None,
) -> BenchmarksResponse:
    """Stored results of the experiments that concern the profile (`not_run`: no file yet)."""
    catalog = profile_catalog(state, profile, visitor)
    results = _experiments(state.settings.results_dir, catalog)
    return build_benchmarks(results, catalog.profile.id)


def explain_benchmark(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a headline: the file and the JSON path it was read from."""
    results = _experiments(ctx.settings.results_dir, ctx.catalog)
    exp, stem = params.get("e"), params.get("r")
    run = next(
        (
            (r.definition, x)
            for r in results
            for x in r.runs
            if r.definition.id == exp and x.stem == stem
        ),
        None,
    )
    parts = node.split(".")
    if run is None or len(parts) != 2 or parts[0] != "h" or not parts[1].isdigit():
        raise ApiError(404, "unknown_node", "No stored result for this key.")
    definition, file = run
    index = int(parts[1])
    if index >= len(file.headlines):
        raise ApiError(404, "unknown_node", "No stored result for this key.")
    head = file.headlines[index]
    return Explanation(
        title=f"{definition.title}: {head.label}",
        value=head.value,
        unit=head.unit,
        formula=f"Value stored at `{head.path}` of experiments/results/{file.file}",
        inputs=[
            ("File", file.file),
            ("Run", file.run_id),
            ("Data", file.data_label),
            ("Produced at", file.run_at),
            ("Command", definition.command),
        ],
        queries=[],
        tables=[],
        notes=[definition.note, f"Unit: {head.unit}. Stored, not recomputed by the API."],
    )
