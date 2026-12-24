"""``GET /lineage/blast-radius``: what a disabled quality rule would let through (ADR-0022 F1)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from kpitree.api.context import Ctx, CtxDep
from kpitree.api.errors import ERROR_RESPONSES
from kpitree.api.explain import Explanation
from kpitree.api.keys import Num
from kpitree.api.schemas import NoticeOut

router = APIRouter(tags=["lineage"], responses=ERROR_RESPONSES)


class BlastRuleOut(BaseModel):
    """An error rule with the rows it holds back."""

    code: str
    title: str
    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastTotalsOut(BaseModel):
    """The selected rules together."""

    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastHealthOut(BaseModel):
    """Health Score now and with the selected rules off; the second one looks better."""

    now: Num | None
    open: Num | None
    change: Num | None
    sla: Num


class BlastNodeOut(BaseModel):
    """A lineage node; `id` is that of `GET /lineage`."""

    id: str
    label: str
    layer: str
    status: Literal["origin", "quantified", "reached", "unaffected"]
    rows: Num | None
    value: Num | None
    partial: bool
    reason: str


class BlastEdgeOut(BaseModel):
    """A lineage edge, in the order of `GET /lineage`."""

    source: str
    target: str
    affected: bool
    rows: Num | None
    value: Num | None


class BlastMetricOut(BaseModel):
    """A metric of the profile over all complete months."""

    id: str
    label: str
    unit: str
    effect: Literal["direct", "partial", "reached", "unaffected"]
    base: Num
    value: Num | None
    share: Num | None
    reason: str


class BlastOut(BaseModel):
    """Impact of the selected rules."""

    totals: BlastTotalsOut
    health: BlastHealthOut
    nodes: list[BlastNodeOut]
    edges: list[BlastEdgeOut]
    metrics: list[BlastMetricOut]


class BlastResponse(BaseModel):
    """Catalogue of the error rules and, with a selection, what they hold back."""

    profile: str
    data_version: str
    measure: str | None
    measure_label: str | None
    rules: list[BlastRuleOut]  # every error rule in Catalog.error_rule_order, also with 0 rows
    selected: list[str]  # same order, without repeats
    blast: BlastOut | None  # None without a selection
    notices: list[NoticeOut]


@router.get(
    "/lineage/blast-radius", operation_id="lineage_blast_radius", response_model=BlastResponse
)
def get_blast_radius(
    ctx: CtxDep,
    rules: Annotated[
        list[str] | None,
        Query(description="Codes of error rules to switch off; repeat the parameter for several."),
    ] = None,
) -> BlastResponse:
    """Rows and value that the selected error rules hold back, along the lineage graph.

    The amount is a phantom value that would enter the KPI, not lost revenue. Without `rules` only
    the catalogue of the rules is returned.
    """
    raise NotImplementedError


def explain_blast(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation:
    """Explain a number of ``/lineage/blast-radius`` by recomputing it."""
    raise NotImplementedError
