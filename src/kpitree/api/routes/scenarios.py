"""Saved scenarios: ``/whatif/scenarios`` lists, saves, renames and deletes them (KB §5, A-030).

A saved scenario keeps the result the user saw. Renaming changes only the name; a scenario of
another profile is an unknown one.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES, ApiError, ErrorResponse
from kpitree.api.routes.whatif import (
    SimulateRequest,
    WhatIfResponse,
    build_whatif,
    run_whatif,
    whatif_maker,
)
from kpitree.api.scenarios import DuplicateScenarioError, StoredScenario, TooManyScenariosError

router = APIRouter(tags=["whatif"], responses=ERROR_RESPONSES)

NAME_TAKEN: dict[int | str, dict[str, Any]] = {
    409: {"model": ErrorResponse, "description": "The profile has a scenario with this name"}
}
# Control characters and the line and paragraph separators: a name is one printable line.
_NOT_IN_A_NAME = frozenset({"Cc", "Zl", "Zp"})


# ---- models ----------------------------------------------------------------------------------

ScenarioName = Annotated[str, Field(min_length=1, max_length=80)]


class ScenarioIn(SimulateRequest):
    """A scenario to save: the request plus a name (unique within the profile)."""

    name: ScenarioName


class ScenarioRename(BaseModel):
    """The new name of a saved scenario (unique within the profile)."""

    name: ScenarioName


class ScenarioOut(BaseModel):
    """A saved scenario with the result stored at the time of saving.

    ``stale`` is true when other data were published since; the stored result is then the old one.
    """

    id: str
    name: str
    profile: str
    created_at: datetime
    data_version: str
    stale: bool
    levers: dict[str, dict[str, float]]
    use_elasticity: bool
    filters: dict[str, list[str]]
    result: WhatIfResponse | None


class ScenarioList(BaseModel):
    """Saved scenarios of a profile, oldest first."""

    scenarios: list[ScenarioOut]


# ---- helpers ---------------------------------------------------------------------------------


def clean_name(text: str) -> str:
    """The name as it is stored: without spaces around it.

    Raises:
        ApiError: 422 ``invalid_request`` for a blank name or one with control characters.
    """
    if any(unicodedata.category(c) in _NOT_IN_A_NAME for c in text):
        raise ApiError(422, "invalid_request", "A scenario name cannot contain control characters.")
    name = text.strip()
    if not name:
        raise ApiError(422, "invalid_request", "A scenario needs a name.")
    return name


def _name_taken(name: str) -> ApiError:
    return ApiError(
        409,
        "scenario_name_exists",
        "A scenario with this name already exists.",
        details={"name": name},
    )


def _too_many(most: int) -> ApiError:
    return ApiError(
        409,
        "too_many_scenarios",
        f"This data set already has {most} saved scenarios. Delete one first.",
        details={"max_scenarios": most},
    )


def _unknown_scenario(scenario_id: str) -> ApiError:
    return ApiError(
        404,
        "unknown_scenario",
        "The profile has no such scenario.",
        details={"scenario_id": scenario_id},
    )


def _scenario_out(ctx: Ctx, s: StoredScenario) -> ScenarioOut:
    try:
        # Results saved before robustness existed stay readable; nothing is computed for them.
        stored = {"robustness": [], **json.loads(s.results_json)}
        result: WhatIfResponse | None = WhatIfResponse.model_validate(stored)
    except ValidationError:
        result = None  # written by an older version of the API
    return ScenarioOut(
        id=s.scenario_id,
        name=s.name,
        profile=s.profile,
        created_at=s.created_at,
        data_version=s.data_version,
        stale=not ctx.is_current(s.data_version),
        levers=json.loads(s.levers_json),
        use_elasticity=s.use_elasticity,
        filters=json.loads(s.filters_json),
        result=result,
    )


# ---- routes ----------------------------------------------------------------------------------


@router.get("/whatif/scenarios", operation_id="scenarios_list", response_model=ScenarioList)
def list_scenarios(ctx: CtxDep) -> ScenarioList:
    """Saved scenarios of the profile with their stored results."""
    rows = ctx.state.scenarios.list(ctx.catalog.profile.id)
    return ScenarioList(scenarios=[_scenario_out(ctx, s) for s in rows])


@router.post(
    "/whatif/scenarios",
    operation_id="scenarios_save",
    response_model=ScenarioOut,
    status_code=201,
    responses=NAME_TAKEN,
)
def save_scenario(ctx: CtxDep, body: ScenarioIn) -> ScenarioOut:
    """Simulate the levers and save the scenario under a name (409 if the name is taken)."""
    name = clean_name(body.name)
    # Asked before the simulation, which is slow; the unique key decides between two at once.
    if ctx.state.scenarios.exists(ctx.catalog.profile.id, name):
        raise _name_taken(name)
    most = ctx.state.settings.max_scenarios
    if ctx.state.scenarios.count(ctx.catalog.profile.id) >= most:
        raise _too_many(most)
    # A value that is repeated a thousand times means the same and would be stored as it came.
    filters = {k: list(dict.fromkeys(values)) for k, values in body.filters.items()}
    req = SimulateRequest(levers=body.levers, use_elasticity=body.use_elasticity, filters=filters)
    res = run_whatif(ctx, req)
    out = build_whatif(ctx, res, whatif_maker(ctx.catalog.profile.id, req))
    try:
        stored = ctx.state.scenarios.add(
            name=name,
            profile=ctx.catalog.profile.id,
            data_version=ctx.data_version,
            levers_json=json.dumps(req.levers, sort_keys=True),
            use_elasticity=req.use_elasticity,
            filters_json=json.dumps(req.filters, sort_keys=True),
            results_json=out.model_dump_json(),
            most=most,
        )
    except DuplicateScenarioError as exc:
        raise _name_taken(name) from exc
    except TooManyScenariosError as exc:
        raise _too_many(most) from exc
    return _scenario_out(ctx, stored)


@router.patch(
    "/whatif/scenarios/{scenario_id}",
    operation_id="scenarios_rename",
    response_model=ScenarioOut,
    responses=NAME_TAKEN,
)
def rename_scenario(ctx: CtxDep, scenario_id: str, body: ScenarioRename) -> ScenarioOut:
    """Rename a saved scenario; its stored result, data version and place in the list stay
    (404 for an unknown id, 409 if another scenario has the name)."""
    name = clean_name(body.name)
    try:
        stored = ctx.state.scenarios.rename(ctx.catalog.profile.id, scenario_id, name)
    except DuplicateScenarioError as exc:
        raise _name_taken(name) from exc
    if stored is None:
        raise _unknown_scenario(scenario_id)
    return _scenario_out(ctx, stored)


@router.delete("/whatif/scenarios/{scenario_id}", operation_id="scenarios_delete", status_code=204)
def delete_scenario(ctx: CtxDep, scenario_id: str) -> None:
    """Delete a saved scenario for good (404 for an unknown id, also on a second delete)."""
    if not ctx.state.scenarios.delete(ctx.catalog.profile.id, scenario_id):
        raise _unknown_scenario(scenario_id)
