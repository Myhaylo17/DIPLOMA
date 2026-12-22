"""Cost-rule series per segment (KB 3.9 ``dim_cost_rules``), versioned yearly plus event G7.

``dpu_per_day`` is depreciation per available vehicle-day (assumption A-001).
``fixed_daily_overhead`` is per available vehicle-day and solved per class so that the baseline
margin of the class matches its target; within a class it scales with the branch price factor
(rent and staffing cost more where tariffs are higher). Money is integer cents, shares are
basis points.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kpitree.generator.world import BP, World, _mul_bp

IntArray = NDArray[np.int64]


@dataclass(frozen=True)
class CostSeries:
    """Cost rules per segment over ``PAD + n_days`` days (shape ``(S, T)``)."""

    variable_cents: IntArray
    dpu_cents: IntArray
    overhead_cents: IntArray
    maintenance_bp: IntArray


def _year_index(world: World) -> IntArray:
    """Simulation year (0-based) of each padded day; pre-window days belong to year 0."""
    months = np.concatenate([np.zeros(world.pad, dtype=np.int64), world.month_of_day])
    return np.asarray(months // 12, dtype=np.int64)


def build_costs(world: World, overhead_year0_cents: IntArray) -> CostSeries:
    """Cost series for every segment.

    Args:
        world: The structural world.
        overhead_year0_cents: Overhead per available vehicle-day in year 0, per segment.
    """
    cfg = world.cfg
    costs = cfg.model.costs
    year = _year_index(world)
    n_years = int(year.max()) + 1
    infl_bp = np.array(
        [round((1.0 + costs.annual_inflation) ** k * BP) for k in range(n_years)], dtype=np.int64
    )
    total = world.pad + world.n_days
    s_count = world.n_segments
    var0 = round(costs.variable_cost_per_rental * 100)
    mp0 = round(costs.maintenance_pct * BP)
    g7_bp = round(cfg.events.G7.maintenance_pct_add * BP)
    month_idx = np.concatenate([np.full(world.pad, -1, dtype=np.int64), world.month_of_day])
    g7_mask = month_idx >= cfg.events.G7.month - 1

    variable = np.empty((s_count, total), dtype=np.int64)
    dpu = np.empty((s_count, total), dtype=np.int64)
    overhead = np.empty((s_count, total), dtype=np.int64)
    maint = np.empty((s_count, total), dtype=np.int64)
    for s in range(s_count):
        spec = cfg.domain.classes[int(world.seg_class[s])]
        dpu0 = round(spec.dpu_per_day * 100)
        for k in range(n_years):
            sel = year == k
            variable[s, sel] = _mul_bp(var0, int(infl_bp[k]))
            dpu[s, sel] = _mul_bp(dpu0, int(infl_bp[k]))
            overhead[s, sel] = _mul_bp(int(overhead_year0_cents[s]), int(infl_bp[k]))
        maint[s, :] = mp0
        maint[s, g7_mask] += g7_bp
    return CostSeries(variable, dpu, overhead, maint)
