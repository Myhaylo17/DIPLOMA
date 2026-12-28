"""Safe operating zone: the What-If point estimate over a grid of two levers (ADR-0022 F2).

Two lever values (an *axis* is one ``(lever, key)``) take ``size`` values each. Every cell of the
grid is the scenario of the request with the two axis values set, evaluated by the engine at the
point estimate without noise, so a cell equals ``point`` of ``/whatif/simulate`` for the same
levers. The levers of one kind combine as in the simulator: per segment
``1 + a_kind = Π_levers (1 + Σ_keys v_key · mask_key)``, built for all cells at once.

Reliability of a cell (first match wins), with ``p_s`` the combined price change of segment
``s``:

1. ``unidentified_elasticity``: elasticity on, and a segment with rented days and ``p_s != 0``
   belongs to a group whose 95 % interval ``estimate ± 1.96 · se`` contains 0 (``verdict_of``);
2. ``extrapolated``: ``p_s != 0`` and ``ln(1 + p_s)`` outside the range of price deviations the
   group was estimated on, also with elasticity off;
3. ``reaction_ignored``: elasticity off and any ``p_s != 0``;
4. ``in_observed_range``.

A cell is *safe* when the output (profit, or revenue without costs) does not fall below the
baseline and the cell is ``in_observed_range``. Only the sign of the output is looked at after
:func:`kpitree.engine.whatif.sign_tolerance`; the values are not changed.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

import duckdb
import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import RequestError
from kpitree.engine.elasticity import ElasticityFit
from kpitree.engine.whatif import (
    Baseline,
    LeverGrid,
    sign_tolerance,
    surface_deltas,
    zero_contour,
)
from kpitree.metrics.decomposition import Notice
from kpitree.metrics.models import Catalog, Lever, LeverKind, WhatIf
from kpitree.metrics.sql import Query
from kpitree.metrics.whatif import (
    FittedModel,
    LeverItem,
    WhatIfRequest,
    months_of,
    prepare_scenario,
    profile_notices,
    reach_notices,
    unmeasured_groups,
    whatif_def,
)

Array = NDArray[np.float64]
Output = Literal["revenue", "profit"]
Line = tuple[float, float, float, float]
KINDS: tuple[LeverKind, ...] = ("price", "capacity", "demand", "cost")
RELIABILITY = ("unidentified_elasticity", "extrapolated", "reaction_ignored", "in_observed_range")
_DECIMALS = 9


@dataclass(frozen=True)
class AxisSpec:
    """The lever value an axis varies: a lever id and a value of its dimension (or ``"*"``)."""

    lever: str
    key: str


@dataclass(frozen=True)
class AxisResult:
    """An axis with its values (fractions, ascending, 0 included)."""

    lever: str
    label: str
    kind: LeverKind
    dimension: str | None
    key: str
    values: tuple[float, ...]


@dataclass(frozen=True)
class Surface:
    """A grid of changes against the baseline; arrays have shape ``(len(y), len(x))``.

    Attributes:
        output: ``profit`` with costs, else ``revenue``; ``safe`` and ``borders`` refer to it.
        d_revenue: Change of revenue over the horizon (UAH).
        d_profit: Change of profit (UAH), ``None`` without costs.
        reliability: One of :data:`RELIABILITY` per cell.
        borders: A horizontal or vertical neighbour is on the other side of the break-even.
        safe: Output not below 0 and ``in_observed_range``.
        contours: Break-even line per output, in lever units.
        unidentified_groups: Groups that meet the first test in at least one cell.
        u_cap: Utilisation cap of the model, ``None`` without one.
        request: The request without the axis values, as it was evaluated.
    """

    output: Output
    use_elasticity: bool
    baseline_months: tuple[date, ...]
    x: AxisResult
    y: AxisResult
    d_revenue: Array
    d_profit: Array | None
    reliability: NDArray[np.str_]
    borders: NDArray[np.bool_]
    safe: NDArray[np.bool_]
    contours: Mapping[Output, tuple[Line, ...]]
    unidentified_groups: tuple[str, ...]
    notices: tuple[Notice, ...]
    u_cap: float | None
    request: WhatIfRequest
    queries: tuple[Query, ...]


def axis_values(lever: Lever, size: int) -> tuple[float, ...]:
    """Values of an axis: ``size`` points of the lever's range on the lever's step, with 0.

    ``linspace(min, max, size)``, each point moved to ``min + k · step`` (``k`` rounded, at most
    ``floor((max - min) / step + 1e-9)``, rounded to 9 decimals, so ``3 x 0.1`` does not exceed
    ``max``); the value nearest to 0 (the lower one on a tie) becomes 0; then distinct and
    ascending. A lever with few steps gives fewer points.

    Raises:
        RequestError: if fewer than two values remain.
    """
    top = math.floor((lever.max - lever.min) / lever.step + 1e-9)
    raw = np.linspace(lever.min, lever.max, size)
    k = np.minimum(np.rint((raw - lever.min) / lever.step), top)
    values = np.round(lever.min + k * lever.step, _DECIMALS)
    values[int(np.argmin(np.abs(values)))] = 0.0
    out = tuple(sorted({float(v) + 0.0 for v in values}))
    if len(out) < 2:
        raise RequestError("the lever has fewer than two values to vary", min=lever.min)
    return out


def _axis_result(catalog: Catalog, spec: AxisSpec, size: int) -> AxisResult:
    w = whatif_def(catalog)
    if spec.lever not in w.levers:
        raise RequestError("unknown lever", lever=spec.lever)
    lever = w.levers[spec.lever]
    return AxisResult(
        lever=spec.lever,
        label=lever.label,
        kind=lever.kind,
        dimension=lever.by,
        key=spec.key,
        values=axis_values(lever, size),
    )


def request_without_axes(request: WhatIfRequest, *axes: AxisSpec) -> WhatIfRequest:
    """The request with the axis pairs and empty levers removed."""
    drop = {(a.lever, a.key) for a in axes}
    levers = {
        lid: {k: v for k, v in values.items() if (lid, k) not in drop}
        for lid, values in request.levers.items()
    }
    return WhatIfRequest(
        levers={lid: v for lid, v in levers.items() if v},
        use_elasticity=request.use_elasticity,
        filters=request.filters,
    )


def _snapped(z: Array, tolerance: float) -> Array:
    """``z`` with the values within the sign tolerance set to 0 (for signs only)."""
    return np.where(np.abs(z) <= tolerance, 0.0, z)


def _borders(inside: NDArray[np.bool_]) -> NDArray[np.bool_]:
    out = np.zeros_like(inside)
    for axis in (0, 1):
        differs = np.diff(inside.astype(np.int8), axis=axis) != 0
        low = [slice(None), slice(None)]
        high = [slice(None), slice(None)]
        low[axis], high[axis] = slice(None, -1), slice(1, None)
        out[tuple(low)] |= differs
        out[tuple(high)] |= differs
    return out


def compute_surface(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    request: WhatIfRequest,
    x: AxisSpec,
    y: AxisSpec,
    size: int,
    model: FittedModel,
) -> Surface:
    """Evaluate the grid of two levers on top of the levers of the request.

    The axis values replace the same ``(lever, key)`` of ``request``.

    Raises:
        RequestError: for the same lever value on both axes, a profile without What-If, an
            unknown lever or key, a value out of range, a bad filter, or an axis with fewer than
            two values.
    """
    w = whatif_def(catalog)
    if x == y:
        raise RequestError("the two axes are the same lever value", lever=x.lever, key=x.key)
    ax, ay = _axis_result(catalog, x, size), _axis_result(catalog, y, size)
    clean = request_without_axes(request, x, y)
    levers = {lid: dict(values) for lid, values in clean.levers.items()}
    for spec in (x, y):
        levers.setdefault(spec.lever, {})[spec.key] = 0.0
    p = prepare_scenario(
        con,
        catalog,
        WhatIfRequest(
            levers=levers, use_elasticity=request.use_elasticity, filters=request.filters
        ),
        model,
    )
    base, fit = p.base, model.fit
    n_seg = len(p.segments)
    nx, ny = len(ax.values), len(ay.values)

    cell_value = {
        (x.lever, x.key): np.tile(ax.values, ny),
        (y.lever, y.key): np.repeat(ay.values, nx),
    }
    fixed = {lid: np.zeros(n_seg) for lid, _, _, _ in p.items}
    masks: dict[tuple[str, str], np.ndarray] = {}
    for lid, key, value, mask in p.items:
        if (lid, key) in cell_value:
            masks[(lid, key)] = mask
        else:
            fixed[lid][mask] = value
    factors = {kind: np.ones((nx * ny, n_seg)) for kind in KINDS}
    for lid in sorted(fixed):
        per_seg = np.tile(fixed[lid], (nx * ny, 1))
        for (axis_lid, key), values in cell_value.items():
            if axis_lid == lid:
                per_seg += values[:, None] * masks[(axis_lid, key)][None, :]
        factors[w.levers[lid].kind] *= 1 + per_seg
    grid = LeverGrid(*(factors[kind] - 1 for kind in KINDS))

    d_rev, d_profit = surface_deltas(base, grid, p.model, use_elasticity=request.use_elasticity)
    tol = sign_tolerance(base)
    z_revenue = _snapped(d_rev, tol).reshape(ny, nx)
    z_profit = None if d_profit is None else _snapped(d_profit, tol).reshape(ny, nx)
    output: Output = "revenue" if z_profit is None else "profit"
    z = z_revenue if z_profit is None else z_profit
    inside = z >= 0

    reliability, unmeasured_groups = reliability_of(base, grid.price, fit, request.use_elasticity)
    reliability = reliability.reshape(ny, nx)
    unidentified = tuple(fit.groups[g] for g in unmeasured_groups)
    line_x, line_y = np.array(ax.values), np.array(ay.values)
    contours: dict[Output, tuple[Line, ...]] = {"revenue": zero_contour(line_x, line_y, z_revenue)}
    if z_profit is not None:
        contours["profit"] = zero_contour(line_x, line_y, z_profit)
    return Surface(
        output=output,
        use_elasticity=request.use_elasticity,
        baseline_months=tuple(months_of(p.period)),
        x=ax,
        y=ay,
        d_revenue=d_rev.reshape(ny, nx),
        d_profit=None if d_profit is None else d_profit.reshape(ny, nx),
        reliability=reliability,
        borders=_borders(inside),
        safe=inside & (reliability == "in_observed_range"),
        contours=contours,
        unidentified_groups=unidentified,
        notices=_notices(
            w,
            request.use_elasticity,
            p.items,
            (ax, ay),
            unidentified,
            p.notices,
            capped=p.model.u_cap is not None,
        ),
        u_cap=p.model.u_cap,
        request=clean,
        queries=(model.query, *p.queries),
    )


def reliability_of(
    base: Baseline, price: Array, fit: ElasticityFit, use_elasticity: bool
) -> tuple[NDArray[np.str_], list[int]]:
    """Reliability class per cell, and the groups that meet the first test in some cell.

    ``price`` is the combined price change per cell and segment, shape (cells, segments).
    """
    changed = price != 0
    group = base.group
    unknown = unmeasured_groups(fit)
    no_signal = np.array([g in unknown for g in fit.groups], dtype=bool)
    rented = (base.rented.sum(axis=1) > 0)[None, :]
    unmeasured = changed & rented & no_signal[group][None, :] & use_elasticity
    log_price = np.log1p(price)
    outside = (log_price < fit.log_price_low[group][None, :]) | (
        log_price > fit.log_price_high[group][None, :]
    )
    labels = np.select(
        [
            unmeasured.any(axis=1),
            (changed & outside).any(axis=1),
            changed.any(axis=1) & (not use_elasticity),
        ],
        RELIABILITY[:3],
        default=RELIABILITY[3],
    )
    return labels, sorted({int(g) for g in group[unmeasured.any(axis=0)]})


def _notices(
    w: WhatIf,
    use_elasticity: bool,
    items: tuple[LeverItem, ...],
    axes: tuple[AxisResult, AxisResult],
    unidentified: tuple[str, ...],
    prepared: tuple[Notice, ...],
    *,
    capped: bool,
) -> tuple[Notice, ...]:
    out = [
        Notice(
            "point_estimate",
            "Every cell is a point estimate, not a probability. "
            "Open a cell in the simulator to run the Monte Carlo.",
        ),
        Notice("interpolated_line", "The break-even line is interpolated between grid points."),
    ]
    kinds = {a.kind for a in axes} | {w.levers[lid].kind for lid, _, v, mask in items if v != 0}
    out.extend(reach_notices(kinds, capped=capped))
    if unidentified:
        out.append(
            Notice(
                "unidentified_elasticity",
                "The data do not show how demand of these groups reacts to price; cells that "
                "change their price are not counted as free of a loss.",
                {"groups": list(unidentified)},
            )
        )
    if not use_elasticity:
        out.append(Notice("elasticity_off", "Demand does not respond to price."))
    else:
        out.extend(profile_notices(w))
    idle = [f"{lid}:{key}" for lid, key, _, mask in items if not mask.any()]
    if idle:
        out.append(
            Notice(
                "lever_outside_filter",
                "Lever values that apply to no segment of the selection have no effect.",
                {"levers": idle},
            )
        )
    return (*out, *prepared)
