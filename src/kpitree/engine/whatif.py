"""What-If simulation with elasticity, a capacity cap and Monte Carlo uncertainty (KB §4.3).

The baseline is a segment x month table of history (``s`` segment, ``t`` horizon month). A
scenario applies levers as fractions (``0.10`` is +10 %) per segment:

* price ``p_s``: the price per rented day becomes ``P0 (1 + p_s)`` and demand responds with the
  elasticity of the segment's group, ``(1 + p_s)^eps_g``;
* demand ``d_s``: demand is multiplied by ``1 + d_s`` (an assumption lever, no estimate);
* capacity ``f_s``: available days become ``A0 (1 + f_s)``;
* cost ``k_s``: every cost is multiplied by ``1 + k_s``; it moves profit, never revenue.

For one Monte Carlo draw ``j``:

    D = R0 * (1 + p)^eps_j * (1 + d)                     (expected demand, scenario)
    cap = max(u_cap, R0 / A0)                             (utilisation cap)
    R_b = R0 * n               R_s = min(D, cap * A0 * (1 + f)) * n       (rented days)
    Rev = R * P0 (1 + p)
    VC  = (c * R + m * Rev + o) (1 + k)       FC = r * A (1 + k)
    Profit = Rev - VC - FC

``n = exp(u - sigma^2 / 2)`` with ``u ~ N(0, sigma^2)`` independent per draw, segment and month
(the residual of the elasticity model is at that level), so ``E[n] = 1``. The noise multiplies
the capped expectation: the model's residual is measured on realised rented days, and a noise
draw applied before the cap would let extra fleet "release" demand that only the noise pushed
over the cap (reviewer, Phase 4). ``eps_j`` is drawn from the multivariate normal
``N(eps_hat, Sigma)`` of the fit. The baseline (no levers) and the scenario of a draw share
``n``, so the reported ``delta = scenario - baseline`` is exactly zero without levers and zero
for revenue when only the fleet grows; the baseline's mean is the history.
``c`` is the variable cost per rented day without the revenue-share part,
``m`` the revenue share (maintenance), ``o`` cost in cells without rentals or fleet, ``r``
fixed cost per available day.

The cap uses the larger of ``u_cap`` and the baseline utilisation, the same for baseline and
scenario: a month that historically ran above ``u_cap`` is not cut back by the model itself.
With ``u_cap = None`` there is no cap. Demand in a cell without rentals stays zero (the model
is multiplicative).

The Monte Carlo seed comes from a hash of the lever values (KB §4.3, ADR-0006), so the same
scenario always gives the same draws and the fan chart does not flicker.

Units: days for ``A`` and ``R``, money (UAH) for revenue, costs and profit.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kpitree.common.errors import EngineError

Array = NDArray[np.float64]
IntArray = NDArray[np.int64]

# KB §4.3: 50 % = [P25, P75], 90 % = [P5, P95] (dumbbell), 95 % = [P2.5, P97.5].
QUANTILES: tuple[float, ...] = (0.025, 0.05, 0.25, 0.5, 0.75, 0.95, 0.975)
_INTERVALS: Mapping[float, tuple[float, float]] = {
    0.50: (0.25, 0.75),
    0.90: (0.05, 0.95),
    0.95: (0.025, 0.975),
}
# Lever values are rounded before hashing so that 0.1 and 0.1 + 1e-15 are one scenario.
_SEED_DECIMALS = 9


@dataclass(frozen=True)
class Baseline:
    """History repeated as the horizon: arrays of shape (segments, months) unless noted.

    Attributes:
        group: Elasticity group of each segment, shape (segments,).
        available: Available days ``A0``.
        rented: Rented days ``R0``.
        revenue: Revenue ``Rev0`` (UAH).
        unit_cost: Variable cost per rented day without the revenue share, ``c`` (UAH/day).
        revenue_share: Share of revenue charged as variable cost, ``m`` (fraction).
        fixed_rate: Fixed cost per available day, ``r`` (UAH/day).
        other_cost: Cost that scales with neither rentals nor fleet, ``o`` (UAH): variable cost
            of cells without rentals, fixed cost of cells without available days.

    The four cost arrays are all given or all ``None`` (a revenue-only profile has no profit).
    """

    group: IntArray
    available: Array
    rented: Array
    revenue: Array
    unit_cost: Array | None = None
    revenue_share: Array | None = None
    fixed_rate: Array | None = None
    other_cost: Array | None = None

    def __post_init__(self) -> None:
        shape = self.available.shape
        if len(shape) != 2 or self.rented.shape != shape or self.revenue.shape != shape:
            raise EngineError("baseline arrays must share one (segments, months) shape")
        if self.group.shape != (shape[0],):
            raise EngineError("group must have one entry per segment")
        costs = (self.unit_cost, self.revenue_share, self.fixed_rate, self.other_cost)
        given = [c is not None for c in costs]
        if any(given) and not all(given):
            raise EngineError("cost arrays must be all given or all omitted")
        if any(c is not None and c.shape != shape for c in costs):
            raise EngineError("cost arrays must have the baseline shape")
        if np.any(self.available < 0) or np.any(self.rented < 0):
            raise EngineError("available and rented days must be non-negative")
        if np.any((self.rented > 0) & (self.available <= 0)):
            raise EngineError("rented days without available days")

    @property
    def has_costs(self) -> bool:
        """Profit can be computed."""
        return self.unit_cost is not None

    @property
    def price(self) -> Array:
        """Revenue per rented day ``P0`` (0 where nothing was rented)."""
        return np.divide(
            self.revenue, self.rented, out=np.zeros_like(self.revenue), where=self.rented > 0
        )

    @property
    def cap_utilization(self) -> Array:
        """Baseline utilisation ``R0 / A0`` (0 where nothing was available)."""
        return np.divide(
            self.rented, self.available, out=np.zeros_like(self.rented), where=self.available > 0
        )


@dataclass(frozen=True)
class Levers:
    """Lever values per segment as fractions (each > -1)."""

    price: Array
    capacity: Array
    demand: Array
    cost: Array

    def __post_init__(self) -> None:
        arrays = (self.price, self.capacity, self.demand, self.cost)
        if any(a.ndim != 1 or a.shape != self.price.shape for a in arrays):
            raise EngineError("lever arrays must be one-dimensional with one value per segment")
        if any(not np.all(np.isfinite(a)) or np.any(a <= -1) for a in arrays):
            raise EngineError("lever values must be finite and greater than -1 (-100 %)")

    @classmethod
    def zeros(cls, n_segments: int) -> Levers:
        """No change."""
        z = np.zeros(n_segments)
        return cls(z, z.copy(), z.copy(), z.copy())


@dataclass(frozen=True)
class Model:
    """Demand response and uncertainty.

    Attributes:
        elasticity: Point estimate per group.
        cov: Covariance of the estimates (groups x groups).
        sigma: Residual standard deviation of log demand per segment-month.
        u_cap: Practical utilisation cap (KB §4.3, default 0.92), or ``None`` for no cap.
    """

    elasticity: Array
    cov: Array
    sigma: float
    u_cap: float | None

    def __post_init__(self) -> None:
        g = self.elasticity.shape[0]
        if self.elasticity.ndim != 1 or self.cov.shape != (g, g):
            raise EngineError("elasticity and covariance shapes do not match")
        if self.sigma < 0 or (self.u_cap is not None and not 0 < self.u_cap <= 1):
            raise EngineError("sigma must be >= 0 and u_cap in (0, 1]")


@dataclass(frozen=True)
class Outcome:
    """Totals over the segments per draw and horizon month, shape (draws, months)."""

    baseline: Array
    scenario: Array
    delta: Array

    @property
    def total_delta(self) -> Array:
        """Change over the whole horizon per draw."""
        return self.delta.sum(axis=1)


@dataclass(frozen=True)
class Simulation:
    """Monte Carlo result.

    Attributes:
        seed: Seed used.
        n_draws: Number of draws.
        revenue: Revenue outcome.
        profit: Profit outcome, ``None`` without costs.
        rented: Scenario rented days per draw and month, summed over segments.
        elasticity_draws: Elasticity per draw and group.
    """

    seed: int
    n_draws: int
    revenue: Outcome
    profit: Outcome | None
    rented: Array
    elasticity_draws: Array


@dataclass(frozen=True)
class Summary:
    """Distribution summary of a change.

    Attributes:
        mean: Mean over the draws.
        quantiles: Value per probability in :data:`QUANTILES`.
        probability_positive: Share of draws with a change above 0.
    """

    mean: float
    quantiles: Mapping[float, float]
    probability_positive: float

    @property
    def median(self) -> float:
        """P50."""
        return self.quantiles[0.5]

    def interval(self, level: float) -> tuple[float, float]:
        """Central interval: 0.50 = [P25, P75], 0.90 = [P5, P95], 0.95 = [P2.5, P97.5].

        Raises:
            EngineError: for another coverage level.
        """
        if level not in _INTERVALS:
            raise EngineError("supported interval levels are 0.50, 0.90 and 0.95", level=level)
        lo, hi = _INTERVALS[level]
        return self.quantiles[lo], self.quantiles[hi]


def summarize(draws: Array) -> Summary:
    """Mean, quantiles (linear interpolation, ``numpy.quantile``) and ``P(x > 0)``."""
    if draws.ndim != 1 or draws.shape[0] == 0:
        raise EngineError("draws must be a non-empty vector")
    q = np.quantile(draws, QUANTILES)
    return Summary(
        mean=float(draws.mean()),
        quantiles={p: float(v) for p, v in zip(QUANTILES, q, strict=True)},
        probability_positive=float((draws > 0).mean()),
    )


def scenario_seed(levers: Levers, *, n_draws: int, use_elasticity: bool, salt: str) -> int:
    """Seed from a SHA-256 hash of the rounded lever values and the run options.

    ``salt`` separates contexts (profile, data version) that should not share draws.
    Returns a non-negative integer below ``2**63``.
    """
    h = hashlib.sha256()
    h.update(salt.encode())
    h.update(f"|{n_draws}|{int(use_elasticity)}|".encode())
    for a in (levers.price, levers.capacity, levers.demand, levers.cost):
        rounded = np.round(a, _SEED_DECIMALS) + 0.0  # + 0.0 turns -0.0 into 0.0
        h.update(rounded.astype("<f8").tobytes())
    return int.from_bytes(h.digest()[:8], "little") >> 1


def _check(base: Baseline, levers: Levers, model: Model) -> None:
    if levers.price.shape[0] != base.available.shape[0]:
        raise EngineError("levers must have one value per baseline segment")
    if base.group.size and (base.group.min() < 0 or base.group.max() >= model.elasticity.size):
        raise EngineError("segment group outside the model's groups")


def _evaluate(
    base: Baseline, levers: Levers, eps: Array, noise: Array | None, cap_on: bool, u_cap: float
) -> tuple[Outcome, Outcome | None, Array]:
    """Baseline and scenario totals for draws of elasticity ``eps`` (draws x segments).

    ``noise`` has shape (draws, segments, months) or is ``None`` (point estimate, n = 1).
    """
    a0, r0 = base.available[None], base.rented[None]
    mult = ((1 + levers.price)[None, :] ** eps * (1 + levers.demand)[None, :])[:, :, None]
    demand = r0 * mult
    a1 = a0 * (1 + levers.capacity)[None, :, None]
    if cap_on:
        cap = np.maximum(u_cap, base.cap_utilization)[None]
        expected = np.minimum(demand, cap * a1)
    else:
        expected = demand
    n = np.ones_like(expected) if noise is None else noise
    r_b, r_s = r0 * n, expected * n
    price0 = base.price[None]
    rev_b = r_b * price0
    rev_s = r_s * price0 * (1 + levers.price)[None, :, None]
    revenue = Outcome(rev_b.sum(axis=1), rev_s.sum(axis=1), (rev_s - rev_b).sum(axis=1))
    profit = None
    if base.has_costs:
        assert base.unit_cost is not None and base.revenue_share is not None
        assert base.fixed_rate is not None and base.other_cost is not None
        k = (1 + levers.cost)[None, :, None]
        c, m = base.unit_cost[None], base.revenue_share[None]
        o, r = base.other_cost[None], base.fixed_rate[None]
        pr_b = rev_b - (c * r_b + m * rev_b + o) - r * a0
        pr_s = rev_s - (c * r_s + m * rev_s + o) * k - r * a1 * k
        profit = Outcome(pr_b.sum(axis=1), pr_s.sum(axis=1), (pr_s - pr_b).sum(axis=1))
    return revenue, profit, r_s.sum(axis=1)


def simulate(
    base: Baseline,
    levers: Levers,
    model: Model,
    *,
    n_draws: int,
    seed: int,
    use_elasticity: bool = True,
) -> Simulation:
    """Vectorised Monte Carlo of a scenario against the baseline (formulas in the module doc).

    Two named streams are spawned from ``SeedSequence(seed)`` (ADR-0006): elasticity draws and
    demand noise. With ``use_elasticity=False`` demand does not respond to price.

    Raises:
        EngineError: on mismatched shapes, invalid levers or ``n_draws < 1``.
    """
    if n_draws < 1:
        raise EngineError("n_draws must be at least 1", n_draws=n_draws)
    _check(base, levers, model)
    s_eps, s_noise = np.random.SeedSequence(seed).spawn(2)
    n_seg, n_month = base.available.shape
    if use_elasticity:
        rng = np.random.Generator(np.random.PCG64(s_eps))
        eps_g = rng.multivariate_normal(model.elasticity, model.cov, size=n_draws, method="eigh")
    else:
        eps_g = np.zeros((n_draws, model.elasticity.size))
    eps = eps_g[:, base.group]
    z = np.random.Generator(np.random.PCG64(s_noise)).standard_normal((n_draws, n_seg, n_month))
    noise = np.exp(model.sigma * z - model.sigma**2 / 2)
    u_cap = model.u_cap if model.u_cap is not None else 1.0
    revenue, profit, rented = _evaluate(base, levers, eps, noise, model.u_cap is not None, u_cap)
    return Simulation(seed, n_draws, revenue, profit, rented, eps_g)


def point_delta(
    base: Baseline, levers: Levers, model: Model, *, use_elasticity: bool = True
) -> tuple[float, float | None]:
    """Change in revenue and profit over the horizon at the point estimate, without noise.

    Used for the tornado chart (KB §4.3). Returns ``(d_revenue, d_profit)``; ``d_profit`` is
    ``None`` without costs.
    """
    _check(base, levers, model)
    eps_g = model.elasticity if use_elasticity else np.zeros_like(model.elasticity)
    eps = eps_g[base.group][None, :]
    u_cap = model.u_cap if model.u_cap is not None else 1.0
    revenue, profit, _ = _evaluate(base, levers, eps, None, model.u_cap is not None, u_cap)
    d_profit = None if profit is None else float(profit.delta.sum())
    return float(revenue.delta.sum()), d_profit
