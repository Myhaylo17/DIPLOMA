"""Goal seek service: which value of one lever gives a wanted change of revenue (ADR-0024).

The scenario of the request stays in force; the value of one ``(lever, key)`` is replaced by the
search (:func:`kpitree.engine.goal_seek.goal_seek`). The change is the point estimate of
``/whatif/simulate`` against the baseline, so the answer fed back into the simulator gives the
target. The key ``"*"`` moves the values that have no key of their own in the request, exactly as in
:func:`kpitree.metrics.whatif.lever_values`: an explicit key wins and stays in force.

The service refuses instead of guessing:

* ``metric_unsupported``: only the revenue measure of the What-If section can be a target;
  experiment E4 shows that the forecast of profit is too inaccurate to search with it, and no
  experiment tested the forecast of a single cost;
* ``reaction_not_measured``: a price lever that moves a group whose 95 % interval of the elasticity
  contains 0 (``reaction_unmeasured``), also with the elasticity off;
* ``lever_no_effect``: a cost lever, a lever that applies to no segment of the selection, or one
  that leaves revenue unchanged on its whole range.

Units: money for the target, the baseline and the changes; lever values are fractions.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import duckdb
import numpy as np

from kpitree.common.errors import RequestError
from kpitree.engine.goal_seek import Reach, Search, capped_cells, goal_seek
from kpitree.engine.whatif import Levers, point_delta
from kpitree.metrics.decomposition import Notice
from kpitree.metrics.models import Catalog, Lever, SumMetric, WhatIf
from kpitree.metrics.sql import Query
from kpitree.metrics.whatif import (
    ALL,
    ExtrapolationCheck,
    FittedModel,
    LeverItem,
    Prepared,
    WhatIfRequest,
    extrapolation_checks,
    lever_values,
    prepare_scenario,
    profile_notices,
    reach_notices,
    unmeasured_groups,
    whatif_def,
)

Status = Literal["solved", "unreachable", "refused"]
Reason = Literal["metric_unsupported", "reaction_not_measured", "lever_no_effect"]
LeverMap = dict[str, dict[str, float]]
_DECIMALS = 9  # of a slider position


@dataclass(frozen=True)
class GoalRequest:
    """What to reach and with which lever.

    Attributes:
        metric: Metric of the target (a metric of the profile).
        lever: Lever id.
        key: Value of the lever's dimension, or ``"*"``.
        scenario: Levers in force, filters and the elasticity switch. A value for
            ``(lever, key)`` in it is replaced by the search.
        delta: Wanted change (money), or ``None``.
        share: Wanted change as a fraction of the baseline revenue, or ``None``. Exactly one of the
            two is given.
    """

    metric: str
    lever: str
    key: str
    scenario: WhatIfRequest
    delta: float | None = None
    share: float | None = None

    def __post_init__(self) -> None:
        given = [t for t in (self.delta, self.share) if t is not None]
        if len(given) != 1:
            raise RequestError("give exactly one target: an amount or a share of the baseline")
        if not math.isfinite(given[0]):
            raise RequestError("the target must be a finite number")

    def amount(self, baseline: float) -> float:
        """The wanted change in money.

        Raises:
            RequestError: if a share is so large that the amount is not finite.
        """
        value = self.delta if self.delta is not None else (self.share or 0.0) * baseline
        if not math.isfinite(value):
            raise RequestError("the target must be a finite number")
        return value


@dataclass(frozen=True)
class Setting:
    """A lever value (fraction) with the revenue change it gives (money) and its lever map."""

    value: float
    achieved: float
    levers: LeverMap


@dataclass(frozen=True)
class GoalResult:
    """Answer to a :class:`GoalRequest`.

    Attributes:
        status: ``solved``, ``unreachable`` (no value inside the slider limits) or ``refused``.
        reason: Why the search was refused.
        message: One plain sentence.
        request: The request without the replaced value.
        lever: Definition of the lever.
        target: Wanted change of revenue (money); ``None`` for another metric.
        baseline: Revenue of the baseline months (money); ``None`` for another metric.
        u_cap: Utilisation cap of the model, ``None`` without one.
        observed: Price lever with the elasticity on: the range of price changes the model was
            estimated on, and whether the solution lies outside it.
        solution: The value nearest to 0 that reaches the target.
        on_step: The solution moved to the nearest slider position.
        cells_capped: Segment-months of the lever in which the cap cuts demand at the solution.
        cells: Segment-months of the lever with a quantity in the baseline.
        lowest: Smallest reachable change and where it occurs (``unreachable`` only).
        highest: Largest reachable change (``unreachable`` only).
        tolerance: Largest miss of the solution (money).
    """

    status: Status
    reason: Reason | None
    message: str
    request: GoalRequest
    lever: Lever
    target: float | None
    baseline: float | None
    u_cap: float | None
    observed: ExtrapolationCheck | None
    notices: tuple[Notice, ...]
    queries: tuple[Query, ...]
    solution: Setting | None = None
    on_step: Setting | None = None
    cells_capped: int = 0
    cells: int = 0
    lowest: Reach | None = None
    highest: Reach | None = None
    tolerance: float | None = None

    @property
    def extrapolation(self) -> bool:
        """The solution is a price change outside the observed range."""
        return self.solution is not None and (
            self.observed is not None and self.observed.extrapolation
        )


@dataclass(frozen=True)
class _Seeker:
    """A checked request with its data: what the steps of the search share.

    ``prepared`` holds the searched lever at 0; ``mask`` marks the segments it applies to.
    """

    catalog: Catalog
    w: WhatIf
    request: GoalRequest
    model: FittedModel
    prepared: Prepared
    mask: np.ndarray = field(repr=False)

    @property
    def lever(self) -> Lever:
        """Definition of the searched lever."""
        return self.w.levers[self.request.lever]

    @property
    def use_elasticity(self) -> bool:
        """Demand reacts to the price."""
        return self.request.scenario.use_elasticity

    @property
    def name(self) -> str:
        """The lever as the page shows it: label and value of its dimension."""
        by = self.lever.by
        if by is None or self.request.key == ALL:
            return f"'{self.lever.label}'"
        text = self.catalog.profile.dimensions[by].value_text(self.request.key)
        return f"'{self.lever.label}' of {text}"

    def group_text(self, groups: Sequence[str]) -> str:
        """Display names of elasticity groups."""
        dim = self.catalog.profile.dimensions[self.w.elasticity.group_by]
        return ", ".join(dim.value_text(g) for g in groups)

    def levers_at(self, value: float) -> tuple[LeverMap, Levers]:
        """The full lever map with the searched value, and its engine form."""
        levers = with_lever(self.request.scenario.levers, self.request, value)
        scenario = replace(self.request.scenario, levers=levers)
        arrays, _ = lever_values(
            self.catalog, self.w, scenario, self.prepared.segments, self.model.segments
        )
        return levers, arrays

    def setting(self, value: float) -> Setting:
        """The scenario with the searched value, evaluated as the simulator does."""
        levers, arrays = self.levers_at(value)
        p = self.prepared
        change, _ = point_delta(p.base, arrays, p.model, use_elasticity=self.use_elasticity)
        return Setting(value, change, levers)

    def observed(self, value: float) -> ExtrapolationCheck | None:
        """``value`` against the price range the model knows (price levers only).

        ``None`` with the elasticity off, as in the simulator: the model is not used then.
        """
        if not self.use_elasticity:
            return None
        item: LeverItem = (self.request.lever, self.request.key, value, self.mask)
        checks = extrapolation_checks(self.w, self.prepared.base, self.model.fit, [item])
        return checks[0] if checks else None

    def unmeasured(self, mask: np.ndarray) -> list[str]:
        """Groups with a quantity in these segments whose reaction to price is not measured."""
        base, fit = self.prepared.base, self.model.fit
        unknown = unmeasured_groups(fit)
        moved = np.unique(base.group[mask & (base.rented.sum(axis=1) > 0)])
        return [fit.groups[g] for g in moved if fit.groups[g] in unknown]


def with_lever(
    levers: Mapping[str, Mapping[str, float]], request: GoalRequest, value: float
) -> LeverMap:
    """A copy of the lever map with the searched ``(lever, key)`` set to ``value``."""
    out = {lid: dict(values) for lid, values in levers.items()}
    out.setdefault(request.lever, {})[request.key] = value
    return out


def without_searched(request: GoalRequest) -> GoalRequest:
    """The request without a value for the searched lever and key, and without empty levers."""
    levers = {
        lid: {k: v for k, v in values.items() if (lid, k) != (request.lever, request.key)}
        for lid, values in request.scenario.levers.items()
    }
    kept = {lid: v for lid, v in levers.items() if v}
    return replace(request, scenario=replace(request.scenario, levers=kept))


def step_value(lever: Lever, value: float) -> float:
    """The slider position nearest to ``value``.

    ``min + k x step`` with a whole ``k``, inside the limits of the lever and rounded to 9
    decimals.
    """
    top = math.floor((lever.max - lever.min) / lever.step + 1e-9)
    k = min(max(round((value - lever.min) / lever.step), 0), top)
    return round(lever.min + k * lever.step, _DECIMALS) + 0.0


def _prepare(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: GoalRequest, model: FittedModel
) -> _Seeker:
    w = whatif_def(catalog)
    if request.lever not in w.levers:
        raise RequestError("unknown lever", lever=request.lever)
    clean = without_searched(request)
    levers = with_lever(clean.scenario.levers, clean, 0.0)
    p = prepare_scenario(con, catalog, replace(clean.scenario, levers=levers), model)
    mask = next(m for lid, k, _, m in p.items if (lid, k) == (clean.lever, clean.key))
    return _Seeker(catalog, w, clean, model, p, mask)


def _unsupported_metric(catalog: Catalog, w: WhatIf, metric_id: str) -> str | None:
    """Why the metric cannot be a target; ``None`` for the revenue of the What-If section."""
    metric = catalog.registry.metrics[metric_id]
    if metric.measure == w.elasticity.revenue:
        return None
    if isinstance(catalog.metric(metric_id), SumMetric):  # revenue minus costs
        return (
            f"A target can be set for revenue only: the forecast of '{metric.label}' is too "
            "inaccurate to search for a lever value with it (experiment E4)."
        )
    return (
        f"A target can be set for revenue only: no experiment has tested a forecast of "
        f"'{metric.label}'."
    )


def _refusal(s: _Seeker) -> tuple[Reason, str] | None:
    """The reason not to search, when it is known before the search."""
    if s.lever.kind == "cost":
        return "lever_no_effect", f"{s.name} changes costs only, so it cannot change revenue."
    if not s.mask.any():
        return "lever_no_effect", (
            f"{s.name} applies to no segment here: the filters or the values that are set one by "
            "one leave it nothing to change."
        )
    groups = s.unmeasured(s.mask) if s.lever.kind == "price" else []
    if groups:
        return "reaction_not_measured", (
            f"The data do not show how demand of {s.group_text(groups)} reacts to price, so no "
            f"value of {s.name} can be recommended."
        )
    return None


def seek(
    con: duckdb.DuckDBPyConnection, catalog: Catalog, request: GoalRequest, model: FittedModel
) -> GoalResult:
    """Search the value of one lever that gives the wanted change of revenue (module doc).

    Raises:
        ConfigError: if the metric is not in the profile.
        RequestError: for a profile without What-If, an unknown lever or key, a value in force
            out of range, a bad filter, or a target that is not finite as an amount.
    """
    catalog.metric(request.metric)
    s = _prepare(con, catalog, request, model)
    baseline = float(s.prepared.base.revenue.sum())
    amount = request.amount(baseline)
    refused = GoalResult(
        status="refused",
        reason=None,
        message="",
        request=s.request,
        lever=s.lever,
        target=amount,
        baseline=baseline,
        u_cap=s.prepared.model.u_cap,
        observed=s.observed(0.0),
        notices=_notices(s, 0.0),
        queries=(model.query, *s.prepared.queries),
    )
    unsupported = _unsupported_metric(catalog, s.w, request.metric)
    if unsupported is not None:
        # An amount of revenue next to the name of another metric would mislead.
        return replace(
            refused, reason="metric_unsupported", message=unsupported, target=None, baseline=None
        )
    refusal = _refusal(s)
    if refusal is not None:
        return replace(refused, reason=refusal[0], message=refusal[1])
    return _search(s, refused, amount)


def _search(s: _Seeker, refused: GoalResult, target: float) -> GoalResult:
    p, lever = s.prepared, s.lever
    assert lever.kind != "cost"  # refused before
    found = goal_seek(
        p.base,
        p.levers,
        p.model,
        Search(lever.kind, s.mask, lever.min, lever.max),
        target,
        use_elasticity=s.use_elasticity,
    )
    if not found.moves:
        return replace(
            refused,
            reason="lever_no_effect",
            message=f"No value of {s.name} changes the revenue of this selection.",
        )
    if found.value is None:
        return replace(
            refused,
            status="unreachable",
            message=f"No value of {s.name} within its limits gives this change of revenue.",
            lowest=found.lowest,
            highest=found.highest,
            tolerance=found.tolerance,
        )
    _, arrays = s.levers_at(found.value)
    cut, cells = capped_cells(p.base, arrays, p.model, s.mask, use_elasticity=s.use_elasticity)
    return replace(
        refused,
        status="solved",
        message=f"This value of {s.name} gives the wanted change of revenue.",
        observed=s.observed(found.value),
        notices=_notices(s, found.value),
        solution=s.setting(found.value),
        on_step=s.setting(step_value(lever, found.value)),
        cells_capped=cut,
        cells=cells,
        tolerance=found.tolerance,
    )


def _notices(s: _Seeker, value: float) -> tuple[Notice, ...]:
    """What a reader must know about the answer when the searched lever stands at ``value``."""
    own = (s.request.lever, s.request.key)
    others = [i for i in s.prepared.items if (i[0], i[1]) != own]
    active = [i for i in others if i[2] != 0 and i[3].any()]
    out: list[Notice] = []
    if active:
        out.append(
            Notice(
                "other_levers_in_force",
                "The target is the change of the whole scenario: the other levers stay in force.",
                {"levers": [f"{lid}:{key}" for lid, key, _, _ in active]},
            )
        )
    kept = [key for lid, key, _, _ in others if lid == own[0] and own[1] == ALL]
    if kept:
        out.append(
            Notice(
                "explicit_keys_kept",
                "Values that are set one by one stay as they are; the search moves the rest.",
                {"keys": kept},
            )
        )
    priced = [mask for lid, _, _, mask in active if s.w.levers[lid].kind == "price"]
    unmeasured = s.unmeasured(np.any(priced, axis=0)) if priced else []
    if unmeasured:
        out.append(
            Notice(
                "unmeasured_in_force",
                "Another price lever in force moves groups whose reaction to price the data do "
                "not show; its part of the change is not reliable.",
                {"groups": unmeasured},
            )
        )
    if not s.use_elasticity:
        out.append(Notice("elasticity_off", "Demand does not respond to price."))
    check = s.observed(value)
    if check is not None and check.extrapolation:
        out.append(
            Notice(
                "extrapolation_risk",
                "The price change is outside the price changes the model was estimated on.",
                {"levers": [f"{check.lever}:{check.key}"]},
            )
        )
    idle = [f"{lid}:{key}" for lid, key, _, mask in s.prepared.items if not mask.any()]
    if idle:
        out.append(
            Notice(
                "lever_outside_filter",
                "Lever values that apply to no segment of the selection have no effect.",
                {"levers": idle},
            )
        )
    kinds = {s.lever.kind, *(s.w.levers[i[0]].kind for i in active)}
    out.extend(reach_notices(kinds, capped=s.prepared.model.u_cap is not None))
    if s.use_elasticity:
        out.extend(profile_notices(s.w))
    return (*out, *s.prepared.notices)
