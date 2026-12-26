"""Concentration of a change: where a decomposition sits in the segments (ADR-0022 F3).

``concentrate`` takes a finished :class:`DecompositionResult` and adds a hierarchy (total, factor
or entry/exit, then the segment dimensions in the chosen order) and one verdict per scope: the total
change and each factor. Nothing is recomputed from the data; the formulas live in
``engine.concentration``. The effects are an accounting split of the change, not evidence of a
cause.

Size of a segment is ``sum_c |V0_c|`` over the components of the metric (revenue plus costs for a
profit, ``|V0|`` for a product metric); its weight in the concentration is ``sum_c (|V0_c| +
|V1_c|)``. A segment with no value in either period is not a segment of the selection; one with
size 0 (it entered) counts in the concentration and in the tree but has no area to draw.

A factor with one value for the whole selection (capacity, utilization, volume) has no place: its
node is not split and its scope says ``shared_factor`` instead of a verdict (A-053). ``analyse``
adds the measures behind such factors per value of one dimension (``metrics.shared_breakdown``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import duckdb
import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import RequestError
from kpitree.engine.concentration import Concentration, Level, concentration, hierarchy
from kpitree.engine.lmdi import Array
from kpitree.metrics.decomposition import (
    DecompositionRequest,
    DecompositionResult,
    Notice,
    decompose,
)
from kpitree.metrics.drivers import NOISE_RTOL
from kpitree.metrics.models import Catalog
from kpitree.metrics.shared_breakdown import SharedBreakdown, shared_breakdown

TOTAL = "total"
# An effect below this share of the decomposed magnitude is not a movement. Stored money is rounded
# to 0.01, so a factor that cannot move (a flat rate) still gets an effect of a few cents from the
# rounding of the amounts it is computed from. Measured on runs S-42 and T (1-12 month windows):
# that noise stays below 1.8e-9 of the scale on tier S and 1.3e-8 on tier T, the smallest real
# factor effect is 8e-6. Only the concentration measure uses it; the hierarchy stays exact.
ROUNDING_RTOL = 1e-7
ENTRY_EXIT_LABEL = "Entry/Exit"


@dataclass(frozen=True)
class NodeView:
    """A node of the hierarchy with its labels (see ``engine.concentration.Node``)."""

    id: str
    parent: str | None
    level: Level
    factor: str | None
    dimension: str | None
    label: str
    path: dict[str, str]
    base: float
    comparison: float
    effect: float
    share: float | None
    size: float


@dataclass(frozen=True)
class SegmentShare:
    """One of the segments with the largest absolute effect of a scope."""

    key: dict[str, str]
    effect: float
    share: float
    size_share: float


@dataclass(frozen=True)
class Scope:
    """Concentration of the total change or of one factor over the segments.

    Attributes:
        id: ``total`` or a factor id.
        effect: ``sum E_i`` over the segments of the selection.
        top_count: ``K``, the number of segments in the top part (0 when nothing moved).
        concentration: Verdict and indices (``top`` indexes the selected segments).
        top: The ``K`` largest segments by ``|E_i|``.
    """

    id: str
    label: str
    effect: float
    top_count: int
    concentration: Concentration
    top: tuple[SegmentShare, ...]


@dataclass(frozen=True)
class ConcentrationResult:
    """Hierarchy and scopes over one decomposition.

    Attributes:
        decomposition: The decomposition it describes (its queries explain every number).
        dims: Dimension ids in the order of the levels.
        change: Change of the metric.
        residual: Residual of the decomposition (change minus effects and entry/exit).
        segments: Segments of the selection (``n``).
        not_drawn: Segments of the selection with size 0 (entrants): in the scopes, not drawn.
        scopes: Total first, then the factors in the metric's order.
        nodes: Parents before children.
        notices: Those of the decomposition and of the concentration.
        shared: Measures of the shared factors per value of one dimension, from ``analyse``;
            empty when no factor is shared (a selection of one segment locates every factor).
    """

    decomposition: DecompositionResult
    dims: tuple[str, ...]
    change: float
    residual: float
    segments: int
    not_drawn: int
    scopes: tuple[Scope, ...]
    nodes: tuple[NodeView, ...]
    notices: tuple[Notice, ...]
    shared: tuple[SharedBreakdown, ...] = ()


def resolve_dims(catalog: Catalog, dims: Sequence[str] | None) -> tuple[str, ...]:
    """The order of the levels: ``dims`` or, without it, the profile's ``segment_by``.

    Raises:
        RequestError: if ``dims`` is not a permutation of ``segment_by``.
    """
    segment_by = tuple(catalog.profile.segment_by)
    if not dims:
        return segment_by
    if sorted(dims) != sorted(segment_by):
        raise RequestError(
            "dims must name every segment dimension once", dims=tuple(dims), expected=segment_by
        )
    return tuple(dims)


def _sizes(res: DecompositionResult) -> tuple[Array, Array]:
    """``(size, weight)`` per segment: ``sum_c |V0_c|`` and ``sum_c (|V0_c| + |V1_c|)``."""
    comps = [c.decomposition for c in res.result.components]
    size: Array = np.sum([np.abs(d.v0) for d in comps], axis=0)
    weight: Array = size + np.sum([np.abs(d.v1) for d in comps], axis=0)
    return size, weight


def _scope(
    scope_id: str,
    label: str,
    effects: Array,
    weight: Array,
    chosen: NDArray[np.bool_],
    res: DecompositionResult,
    tolerance: float,
    *,
    shared: bool = False,
) -> Scope:
    e, w = effects[chosen], weight[chosen]
    found = concentration(e, w, tolerance, shared=shared)
    positions = np.flatnonzero(chosen)
    total_weight = float(w.sum())
    top = tuple(
        SegmentShare(
            key=dict(zip(res.dimensions, res.segments[int(positions[i])], strict=True)),
            effect=float(e[i]),
            share=abs(float(e[i])) / found.gross,
            size_share=float(w[i]) / total_weight,
        )
        for i in found.top
    )
    return Scope(scope_id, label, float(e.sum()), len(top), found, top)


def concentrate(
    catalog: Catalog, res: DecompositionResult, dims: Sequence[str] | None = None
) -> ConcentrationResult:
    """Hierarchy and concentration scopes of a finished decomposition.

    Raises:
        RequestError: if ``dims`` is not a permutation of ``segment_by``.
    """
    order = resolve_dims(catalog, dims)
    r = res.result
    reg = catalog.registry
    size, weight = _sizes(res)
    exact = NOISE_RTOL * r.scale
    tolerance = ROUNDING_RTOL * r.scale
    chosen = weight > 0
    entered = chosen & (size <= 0)
    columns = [res.dimensions.index(d) for d in order]
    nodes = hierarchy(
        segments=res.segments,
        order=columns,
        factors=r.factors,
        effects=r.effects,
        entry_exit=r.entry_exit,
        v0=r.v0,
        v1=r.v1,
        size=size,
        tolerance=exact,
        whole=catalog.shared_factors,
    )
    dimensions = catalog.profile.dimensions
    views = []
    for n in nodes:
        dim = order[n.depth - 1] if n.depth else None
        if n.level == "total":
            label = reg.metrics[res.request.metric].label
        elif n.level == "factor":
            assert n.factor is not None
            label = reg.factors[n.factor].label
        elif n.level == "entry_exit":
            label = ENTRY_EXIT_LABEL
        else:
            assert dim is not None
            label = dimensions[dim].value_labels.get(n.values[-1], n.values[-1])
        views.append(
            NodeView(
                id=n.id,
                parent=n.parent,
                level=n.level,
                factor=n.factor,
                dimension=dim,
                label=label,
                path=dict(zip(order, n.values, strict=False)),
                base=n.base,
                comparison=n.comparison,
                effect=n.effect,
                share=n.share,
                size=n.size,
            )
        )
    scopes = [
        _scope(
            TOTAL,
            reg.metrics[res.request.metric].label,
            r.v1 - r.v0,
            weight,
            chosen,
            res,
            tolerance,
        )
    ]
    for k, f in enumerate(r.factors):
        scopes.append(
            _scope(
                f,
                reg.factors[f].label,
                r.effects[:, k],
                weight,
                chosen,
                res,
                tolerance,
                shared=reg.factors[f].shared,
            )
        )
    shared = [s.label for s in scopes if s.concentration.verdict == "shared_factor"]
    not_drawn = int(entered.sum())
    notices = [
        *res.notices,
        Notice("accounting_split", "An accounting split of the change, not evidence of a cause."),
        Notice(
            "conventions",
            "Localized means: the top fifth of the segments carries at least half of the "
            "movement and at least 10 points more than its size. The limits are conventions, "
            "not a test.",
        ),
    ]
    if shared:
        notices.append(
            Notice(
                "shared_factors",
                f"One value for the whole selection: {', '.join(shared)}. The decomposition cannot "
                "say in which segment such a factor changed. Filter by a value to see it there.",
                {"factors": shared},
            )
        )
    if not_drawn:
        notices.append(
            Notice(
                "segments_not_drawn",
                f"Segments with no value in the base period: {not_drawn}. They have no size, so "
                "they have no area in the chart; the table and all sums include them.",
                {"not_drawn": not_drawn},
            )
        )
    return ConcentrationResult(
        decomposition=res,
        dims=order,
        change=r.total_change,
        residual=r.residual,
        segments=int(chosen.sum()),
        not_drawn=not_drawn,
        scopes=tuple(scopes),
        nodes=tuple(views),
        notices=tuple(notices),
    )


def analyse(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    request: DecompositionRequest,
    dims: Sequence[str] | None = None,
) -> ConcentrationResult:
    """Decompose ``request`` and describe where the change sits.

    Raises:
        RequestError: for a bad ``dims``, an unknown filter or a period outside the data.
        EngineError: if the data do not satisfy the factor identities.
    """
    order = resolve_dims(catalog, dims)
    found = concentrate(catalog, decompose(con, catalog, request), order)
    if found.segments < 2:
        return found
    return replace(found, shared=shared_breakdown(catalog, found.decomposition))
