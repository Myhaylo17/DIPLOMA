"""Explain Number: what a number is, from which inputs, by which SQL and from which tables.

Each endpoint module provides ``explain(ctx, params, node) -> Explanation`` for its kind of key.
The explanation is recomputed from the key with the same service that produced the number
(ADR-0017), so it cannot drift from the response.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel

from kpitree.api.schemas import QueryOut, query_out
from kpitree.metrics.lineage import LineageGraph
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Query


@dataclass
class Explanation:
    """Content of the Explain drawer for one number.

    Attributes:
        title: What the number is.
        value: The number (or text).
        unit: Unit the page shows the number in: ``money``, ``share``, ``points`` (change of a
            share), ``days``, ``count``, ``microseconds``, ``elasticity``, or ``None`` for a
            plain number.
        formula: Definition with the symbols of the registry.
        inputs: Substituted values, ``(label, value)``.
        queries: Generated SQL, ``(name, query)``.
        tables: Tables the number is read from (lineage starts here).
        notes: Caveats (assumptions, notices).
    """

    title: str
    value: float | str | None
    unit: str | None
    formula: str
    inputs: list[tuple[str, float | str | None]] = field(default_factory=list)
    queries: list[tuple[str, Query]] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class ExplainInput(BaseModel):
    """A substituted value."""

    label: str
    value: float | str | None


class LineageStepOut(BaseModel):
    """A table or step of the path from the raw extract to the number."""

    id: str
    label: str
    layer: str
    description: str


class ExplainResponse(BaseModel):
    """Everything the Explain drawer shows (KB §6.1)."""

    key: str
    kind: str
    node: str
    title: str
    value: float | str | None
    unit: str | None
    formula: str
    inputs: list[ExplainInput]
    queries: list[QueryOut]
    lineage: list[LineageStepOut]
    notes: list[str]
    data_version: str


def own_words(text: str, catalog: Catalog) -> str:
    """A formula with the profile's own name of the quantity in place of "rented" days.

    The formulas of the simulator are written with the words of the pilot domain. A profile that
    names its quantity (``labels.measures``) gets that name; without one the text stays as it is.
    """
    w = catalog.profile.whatif
    name = catalog.registry.measures[w.elasticity.quantity].name if w is not None else None
    if name is None:
        return text
    text = text.replace("of a rented day", f"per one of the {name}").replace("rented0", f"{name}0")
    return re.sub(r"\brented\b", name, text)


def lineage_steps(graph: LineageGraph, tables: list[str]) -> list[LineageStepOut]:
    """Upstream path of ``tables`` (raw first), each node once."""
    seen: dict[str, LineageStepOut] = {}
    for t in tables:
        if not graph.has(t):
            continue
        for n in [*graph.upstream(t), graph.node(t)]:
            seen.setdefault(
                n.id,
                LineageStepOut(id=n.id, label=n.label, layer=n.layer, description=n.description),
            )
    order = {n.id: i for i, n in enumerate(graph.nodes)}
    return sorted(
        seen.values(),
        key=lambda s: (
            ["raw", "bronze", "dq_gate", "silver", "gold", "dq", "metric"].index(s.layer),
            order[s.id],
        ),
    )


def to_response(
    key: str, kind: str, node: str, data_version: str, graph: LineageGraph, e: Explanation
) -> ExplainResponse:
    """API form of an explanation."""
    return ExplainResponse(
        key=key,
        kind=kind,
        node=node,
        title=e.title,
        value=e.value,
        unit=e.unit,
        formula=e.formula,
        inputs=[ExplainInput(label=a, value=b) for a, b in e.inputs],
        queries=[query_out(n, q) for n, q in e.queries],
        lineage=lineage_steps(graph, e.tables),
        notes=e.notes,
        data_version=data_version,
    )
