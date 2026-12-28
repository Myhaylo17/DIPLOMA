"""``GET /lineage`` (graph, impact analysis) and ``GET /lineage/explain/{key}`` (KB §5, §6.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from kpitree.api.context import AppState, Ctx, CtxDep, get_state, open_ctx
from kpitree.api.errors import ERROR_RESPONSES, ApiError
from kpitree.api.explain import ExplainResponse, Explanation, own_words, to_response
from kpitree.api.keys import parse_key
from kpitree.api.routes import (
    audit,
    backtest,
    benchmarks,
    blast,
    concentration,
    decomposition,
    goal_seek,
    overview,
    quality,
    releases,
    surface,
    whatif,
)
from kpitree.api.visitor import Visitor
from kpitree.metrics.lineage import LAYER_ORDER, build_graph

router = APIRouter(tags=["lineage"], responses=ERROR_RESPONSES)

Handler = Callable[[Ctx, Mapping[str, str], str], Explanation]
# One handler per kind of explain key; endpoints register theirs here (ADR-0017).
HANDLERS: dict[str, Handler] = {
    "decomp": decomposition.explain_decomposition,
    "compare": decomposition.explain_compare,
    "bridge": decomposition.explain_bridge,
    "conc": concentration.explain_concentration,
    "whatif": whatif.explain_whatif,
    "surface": surface.explain_surface,
    "goal": goal_seek.explain_goal_seek,
    "backtest": backtest.explain_backtest,
    "pit": audit.explain_pit,
    "dq": quality.explain_quality,
    "blast": blast.explain_blast,
    "bench": benchmarks.explain_benchmark,
    "overview": overview.explain_overview,
    "release": releases.explain_release,
}


def register(kind: str, handler: Handler) -> None:
    """Add the explain handler of a kind of key (called by endpoint modules at import)."""
    HANDLERS[kind] = handler


class LineageColumnOut(BaseModel):
    """A column of a table contract."""

    name: str
    type: str
    nullable: bool
    description: str


class LineageNodeOut(BaseModel):
    """A table, the DQ gate or a metric."""

    id: str
    label: str
    layer: str
    description: str
    columns: list[LineageColumnOut]
    key: list[str]


class LineageEdgeOut(BaseModel):
    """``source`` is read to build ``target``."""

    source: str
    target: str
    note: str


class LineageResponse(BaseModel):
    """Pipeline graph; with ``impact`` also the nodes that depend on one node."""

    profile: str
    layers: list[str]
    nodes: list[LineageNodeOut]
    edges: list[LineageEdgeOut]
    impact_of: str | None
    impacted: list[str]
    upstream: list[str]
    profile_yaml: str


@router.get("/lineage", operation_id="lineage", response_model=LineageResponse)
def get_lineage(
    ctx: CtxDep,
    impact: Annotated[
        str | None, Query(description="Node id: list the nodes that depend on it (Impact Mode).")
    ] = None,
) -> LineageResponse:
    """Graph Raw → Bronze → DQ Gate → Silver → Gold → Metrics from the contracts and the profile."""
    graph = build_graph(ctx.catalog)
    if impact is not None and not graph.has(impact):
        raise ApiError(404, "unknown_node", "No such lineage node.", details={"node": impact})
    return LineageResponse(
        profile=ctx.catalog.profile.id,
        layers=list(LAYER_ORDER),
        nodes=[
            LineageNodeOut(
                id=n.id,
                label=n.label,
                layer=n.layer,
                description=n.description,
                columns=[LineageColumnOut(**vars(c)) for c in n.columns],
                key=list(n.key),
            )
            for n in graph.nodes
        ],
        edges=[LineageEdgeOut(source=e.source, target=e.target, note=e.note) for e in graph.edges],
        impact_of=impact,
        impacted=[n.id for n in graph.downstream(impact)] if impact else [],
        upstream=[n.id for n in graph.upstream(impact)] if impact else [],
        profile_yaml=ctx.catalog.profile_yaml,
    )


@router.get("/lineage/explain/{key}", operation_id="explain", response_model=ExplainResponse)
def explain(
    key: str, state: Annotated[AppState, Depends(get_state)], visitor: Visitor
) -> ExplainResponse:
    """Formula, substituted values, generated SQL and Bronze → Silver → Gold path of a number.

    ``key`` is the `explain_key` of a number from any other response. It is recomputed with
    the same service; nothing is looked up in server state.
    """
    parsed = parse_key(key)
    handler = HANDLERS.get(parsed.kind)
    if handler is None:
        raise ApiError(
            404, "unknown_kind", "No such kind of explain key.", details={"kind": parsed.kind}
        )
    with open_ctx(state, parsed.params.get("p"), visitor) as ctx:
        explanation = handler(ctx, parsed.params, parsed.node)
        explanation.formula = own_words(explanation.formula, ctx.catalog)
        graph = build_graph(ctx.catalog)
        return to_response(key, parsed.kind, parsed.node, ctx.data_version, graph, explanation)
