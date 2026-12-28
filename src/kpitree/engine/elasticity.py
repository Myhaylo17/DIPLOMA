"""Price elasticity of demand from a segment x month panel (KB §4.3).

Log-log regression with segment and month fixed effects and one slope per elasticity group
(the car-rental profile groups segments by class):

    ln R_{s,m} = alpha_s + gamma_m + eps_{g(s)} ln P_{s,m} + u_{s,m}

``R`` is the quantity (rented days), ``P`` the price (revenue per rented day), ``s`` a segment,
``m`` a month and ``g(s)`` the group of segment ``s``. Standard errors are cluster-robust by
segment (Liang & Zeger 1986, as implemented by statsmodels ``cov_type="cluster"``, with its
default small-sample correction). The fixed effects are dummy columns; the panel is small
(segments x months, a few thousand cells), so the dense design is cheap and exact.

Cells with a zero quantity or price have no logarithm and are left out (and counted).

The fit also records, per group, the range of price variation the slopes are estimated from:
``ln P`` net of the segment and month effects (the residual of ``ln P`` regressed on the same
dummies), its minimum and maximum over the group's cells. Raw ``ln P`` would include the level
of each segment and the common drift (inflation), which the fixed effects absorb. A price lever
with ``ln(1 + p)`` outside that range asks the model for a deviation it has never seen: the
What-If flags it as extrapolation (KB §4.3).

statsmodels needs pandas internally; it is used here on NumPy arrays only, which keeps this
module free of I/O (ADR-0003).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist
from typing import Literal

import numpy as np
import statsmodels.api as sm
from numpy.typing import NDArray

from kpitree.common.errors import EngineError

Array = NDArray[np.float64]
IntArray = NDArray[np.int64]
TimeEffects = Literal["period", "group_period"]
StandardErrors = Literal["cluster", "serial"]


@dataclass(frozen=True)
class Panel:
    """One row per segment x month cell.

    Attributes:
        segment: Segment index of each cell (0..n_segments-1).
        period: Month index of each cell.
        group: Elasticity group index of each cell's segment (0..len(groups)-1).
        quantity: Quantity, e.g. rented days (> 0 to enter the fit).
        price: Price per unit, e.g. UAH per rented day (> 0 to enter the fit).
        groups: Group labels, e.g. class ids.
    """

    segment: IntArray
    period: IntArray
    group: IntArray
    quantity: Array
    price: Array
    groups: tuple[str, ...]


@dataclass(frozen=True)
class ElasticityFit:
    """Estimated elasticities and what the What-If needs from the fit.

    Attributes:
        groups: Group labels, the order of every per-group array.
        estimate: Elasticity per group (dimensionless, d ln R / d ln P).
        cov: Covariance of the estimates (groups x groups), see :data:`StandardErrors`.
        sigma: Residual standard deviation of ``ln R`` (segment x month level), from the
            residual sum of squares over the residual degrees of freedom.
        log_price_low: Per group, the smallest ``ln P`` net of segment and month effects.
        log_price_high: Per group, the largest ``ln P`` net of segment and month effects.
        n_cells: Cells in the fit.
        n_dropped: Cells left out (zero quantity or price).
        n_clusters: Segments in the fit (clusters of the standard errors).
        n_periods: Months in the fit.
        residual_lag1: Correlation of residuals of the same segment in consecutive months.
        residual_cross: Mean pairwise correlation of residual series between segments (over
            segments with every month present). Both check the Monte Carlo's assumption of
            independent noise per segment and month (ADR-0016); NaN when undefined.
    """

    groups: tuple[str, ...]
    estimate: Array
    cov: Array
    sigma: float
    log_price_low: Array
    log_price_high: Array
    n_cells: int
    n_dropped: int
    n_clusters: int
    n_periods: int
    residual_lag1: float = float("nan")
    residual_cross: float = float("nan")

    @property
    def se(self) -> Array:
        """Standard errors of the estimates."""
        return np.sqrt(np.diag(self.cov))

    def interval(self, level: float = 0.95) -> tuple[Array, Array]:
        """Normal-approximation interval ``estimate -/+ z * se`` for the given coverage."""
        if not 0 < level < 1:
            raise EngineError("coverage level must be in (0, 1)", level=level)
        z = NormalDist().inv_cdf(0.5 + level / 2)
        return self.estimate - z * self.se, self.estimate + z * self.se


def _check(panel: Panel) -> None:
    n = panel.quantity.shape[0]
    arrays = (panel.segment, panel.period, panel.group, panel.price)
    if any(a.ndim != 1 or a.shape[0] != n for a in (*arrays, panel.quantity)):
        raise EngineError("panel arrays must be one-dimensional and of equal length")
    if not panel.groups:
        raise EngineError("panel needs at least one group")
    if n and (panel.group.min() < 0 or panel.group.max() >= len(panel.groups)):
        raise EngineError("group index out of range", groups=len(panel.groups))
    if not (np.all(np.isfinite(panel.quantity)) and np.all(np.isfinite(panel.price))):
        raise EngineError("quantity and price must be finite")


def _dummies(codes: IntArray, drop_first: bool) -> tuple[Array, int]:
    levels, idx = np.unique(codes, return_inverse=True)
    out = np.zeros((codes.shape[0], levels.shape[0]), dtype=np.float64)
    out[np.arange(codes.shape[0]), idx] = 1.0
    return (out[:, 1:] if drop_first else out), int(levels.shape[0])


def _price_range(
    fe: Array, group: IntArray, log_price: Array, n_groups: int
) -> tuple[Array, Array]:
    """Min and max per group of ``ln P`` net of the fixed effects ``fe`` (least squares)."""
    coef, *_ = np.linalg.lstsq(fe, log_price, rcond=None)
    net = log_price - fe @ coef
    low = np.array([net[group == g].min() for g in range(n_groups)])
    high = np.array([net[group == g].max() for g in range(n_groups)])
    return low, high


def _residual_correlations(seg: IntArray, per: IntArray, resid: Array) -> tuple[float, float]:
    """Lag-1 correlation within segments and mean correlation between segments."""
    segs, si = np.unique(seg, return_inverse=True)
    pers, pi = np.unique(per, return_inverse=True)
    grid = np.full((segs.size, pers.size), np.nan)
    grid[si, pi] = resid
    a, b = grid[:, :-1].ravel(), grid[:, 1:].ravel()
    ok = ~(np.isnan(a) | np.isnan(b))
    lag1 = float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() > 2 else float("nan")
    full = grid[~np.isnan(grid).any(axis=1)]
    if full.shape[0] < 2 or full.shape[1] < 3:
        return lag1, float("nan")
    c = np.corrcoef(full)
    cross = float(c[np.triu_indices(full.shape[0], 1)].mean())
    return lag1, cross


def _serial_factor(resid_lag1: float, price_lag1: float, n_periods: int) -> float:
    """How much serial correlation widens a classical variance: ``(1 + ab) / (1 - ab)``.

    ``a`` and ``b`` are the lag-1 correlations of the residuals and of the net log price, each
    raised by ``1/T`` against the downward bias of a short series and kept in ``[0, 0.95]``
    (undefined counts as 0). The factor is at least 1. Reference: the variance of a least-squares
    slope with AR(1) errors and an AR(1) regressor, e.g. Wooldridge, Introductory Econometrics,
    ch. 12.
    """
    a, b = (
        min(max(r + 1 / n_periods, 0.0), 0.95) if np.isfinite(r) else 0.0
        for r in (resid_lag1, price_lag1)
    )
    return (1 + a * b) / (1 - a * b)


def _group_period_dummies(grp: IntArray, per: IntArray) -> tuple[Array, int]:
    """One dummy per (group, period), without each group's first period.

    The segment dummies already give each group its level, so one period per group is left
    out to keep the design of full rank.
    """
    pairs = sorted(set(zip(grp.tolist(), per.tolist(), strict=True)))
    first = {g: min(p for gg, p in pairs if gg == g) for g, _ in pairs}
    cols = {pair: j for j, pair in enumerate(pr for pr in pairs if pr[1] != first[pr[0]])}
    out = np.zeros((grp.shape[0], len(cols)))
    for i, pair in enumerate(zip(grp.tolist(), per.tolist(), strict=True)):
        if pair in cols:
            out[i, cols[pair]] = 1.0
    return out, len({p for _, p in pairs})


def estimate_elasticity(
    panel: Panel,
    time_effects: TimeEffects = "period",
    standard_errors: StandardErrors = "cluster",
) -> ElasticityFit:
    """Fixed-effects log-log regression with one elasticity per group (KB §4.3).

    ``time_effects="period"`` is the KB model (``gamma_m`` shared by all groups).
    ``"group_period"`` replaces it with one effect per group and month (``gamma_{g,m}``), which
    absorbs demand shifts specific to a group at the cost of identifying each slope only from
    price differences between the segments of a group in the same month; it exists for the
    sensitivity comparison of the What-If check (ADR-0016), not as the service default.

    ``standard_errors="cluster"`` (KB) is robust within a segment, but needs many segments per
    group: with one segment per group its variance is close to zero whatever the noise.
    ``"serial"`` is the classical variance ``s^2 (X'X)^-1`` times :func:`_serial_factor`; it does
    not depend on the number of segments and is used for uploaded data (ADR-0026).

    Raises:
        EngineError: on malformed input, a segment in more than one group, or a design that
            does not identify every group's elasticity (e.g. no price change inside any
            segment of a group).
    """
    _check(panel)
    keep = (panel.quantity > 0) & (panel.price > 0)
    seg, per, grp = panel.segment[keep], panel.period[keep], panel.group[keep]
    ln_r, ln_p = np.log(panel.quantity[keep]), np.log(panel.price[keep])
    n_groups = len(panel.groups)
    for s in np.unique(seg):
        if np.unique(grp[seg == s]).shape[0] != 1:
            raise EngineError("a segment must belong to exactly one group", segment=int(s))
    present = np.unique(grp)
    if present.shape[0] != n_groups:
        missing = [panel.groups[g] for g in range(n_groups) if g not in set(present.tolist())]
        raise EngineError("groups without usable cells", groups=missing)
    seg_d, n_seg = _dummies(seg, drop_first=False)
    if time_effects == "period":
        per_d, n_per = _dummies(per, drop_first=True)
    else:
        per_d, n_per = _group_period_dummies(grp, per)
    slopes = np.zeros((ln_p.shape[0], n_groups))
    slopes[np.arange(ln_p.shape[0]), grp] = ln_p
    x = np.hstack([slopes, seg_d, per_d])
    if np.linalg.matrix_rank(x) < x.shape[1]:
        raise EngineError(
            "elasticities are not identified (no price variation within segments?)",
            columns=int(x.shape[1]),
        )
    if x.shape[0] <= x.shape[1]:
        raise EngineError("not enough cells for the fixed effects", cells=int(x.shape[0]))
    if standard_errors == "cluster":
        fit = sm.OLS(ln_r, x).fit(cov_type="cluster", cov_kwds={"groups": seg})
    else:
        fit = sm.OLS(ln_r, x).fit()
    params = np.asarray(fit.params, dtype=np.float64)
    cov = np.asarray(fit.cov_params(), dtype=np.float64)[:n_groups, :n_groups]
    cov = (cov + cov.T) / 2  # exact symmetry for the multivariate normal draws
    resid = ln_r - x @ params
    sigma = float(np.sqrt(resid @ resid / (x.shape[0] - x.shape[1])))
    low, high = _price_range(x[:, n_groups:], grp, ln_p, n_groups)
    lag1, cross = _residual_correlations(seg, per, resid)
    if standard_errors == "serial":
        effects = x[:, n_groups:]
        coef, *_ = np.linalg.lstsq(effects, ln_p, rcond=None)
        price_lag1, _ = _residual_correlations(seg, per, ln_p - effects @ coef)
        cov = cov * _serial_factor(lag1, price_lag1, n_per)
    return ElasticityFit(
        groups=panel.groups,
        estimate=params[:n_groups].copy(),
        cov=cov,
        sigma=sigma,
        log_price_low=low,
        log_price_high=high,
        n_cells=int(keep.sum()),
        n_dropped=int((~keep).sum()),
        n_clusters=n_seg,
        n_periods=n_per,
        residual_lag1=lag1,
        residual_cross=cross,
    )


def group_index(labels: Sequence[str], groups: Sequence[str]) -> IntArray:
    """Index of each label in ``groups``.

    Raises:
        EngineError: for a label that is not a group.
    """
    pos = {g: i for i, g in enumerate(groups)}
    unknown = sorted({lab for lab in labels if lab not in pos})
    if unknown:
        raise EngineError("unknown group", labels=unknown)
    return np.array([pos[lab] for lab in labels], dtype=np.int64)
