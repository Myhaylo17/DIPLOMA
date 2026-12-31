"""``GET /api/v1/meta/schema``: the active profile for the shell (KB §5).

Every label and domain name the UI shows comes from here; nothing in the UI hard-codes a class
or branch name (master prompt, frontend standards).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from kpitree.api.context import CtxDep, analytic_path
from kpitree.api.errors import ERROR_RESPONSES
from kpitree.metrics.meta import (
    data_span,
    dimension_values,
    factor_formula,
    left_out_months,
    metric_tree,
)
from kpitree.metrics.models import ProductMetric

router = APIRouter(tags=["meta"], responses=ERROR_RESPONSES)

ZERO_MODES = (
    (
        "entry_exit",
        "Entry/Exit",
        "A segment that is zero in one of the periods goes into a bar of its own, Entry/Exit.",
    ),
    (
        "delta",
        "δ = 1e-10",
        "Zeros are replaced by 1e-10, so the change of such a segment is spread over the factors.",
    ),
)


class ProfileRef(BaseModel):
    """Profile id with its labels."""

    id: str
    label: str
    data_label: str


class DimensionOut(BaseModel):
    """A filter dimension and its values; ``value_labels`` names some of them for display."""

    id: str
    label: str
    values: list[str]
    value_labels: dict[str, str]


class FactorOut(BaseModel):
    """A factor of the KPI tree. `shared`: one value for the whole selection, so its effect cannot
    be located in a segment."""

    id: str
    label: str
    symbol: str
    description: str
    formula: str
    shared: bool


class TermOut(BaseModel):
    """A signed term of an additive metric."""

    metric: str
    sign: int


class MetricOut(BaseModel):
    """A metric of the profile."""

    id: str
    label: str
    unit: str
    kind: Literal["product", "sum"]
    factors: list[str]
    terms: list[TermOut]


class TreeNodeOut(BaseModel):
    """A node of the KPI tree."""

    id: str
    label: str
    parent: str | None
    kind: Literal["metric", "factor"]
    metric: str
    sign: int
    formula: str


class LeverOut(BaseModel):
    """A What-If slider (values are fractions; 0.10 is +10 %)."""

    id: str
    label: str
    kind: str
    by: str | None
    min: float
    max: float
    step: float
    affects: list[str]


class WhatIfMeta(BaseModel):
    """What-If settings of the profile."""

    levers: list[LeverOut]
    u_cap: float
    n_draws: int
    tornado_step: float
    baseline_months: int
    has_costs: bool


class AuditMeta(BaseModel):
    """A point-in-time audit of the profile."""

    id: str
    label: str
    keys: list[str]


class KpiMeta(BaseModel):
    """An Overview card."""

    id: str
    label: str
    unit: str
    higher_is_better: bool


class CapabilitiesOut(BaseModel):
    """What the profile supports (pages are disabled when a flag is false)."""

    whatif: bool
    capacity_cap: bool
    scd2_audit: bool
    whatif_note: str | None
    scd2_audit_note: str | None


class CurrencyOut(BaseModel):
    """The currency of every money number of the profile."""

    code: str
    symbol: str


class AxisOut(BaseModel):
    """Tick step (``None``: from the data) and digits of an axis of the matrix."""

    step: float | None
    digits: int


class MatrixAxesOut(BaseModel):
    """KPI ids of the Overview matrix and how its axes are drawn."""

    x: str
    y: str
    size: str
    x_axis: AxisOut
    y_axis: AxisOut


class LeftOutMonthOut(BaseModel):
    """An incomplete month: its accepted rows are in no monthly total, and so on no page that
    compares months."""

    month: date
    first_day: date
    last_day: date
    rows: int


class DataSpanOut(BaseModel):
    """Dates covered by the data (periods are half-open)."""

    first_month: date
    last_month: date
    months_end: date
    first_day: date | None
    last_day: date | None
    left_out_months: list[LeftOutMonthOut]


class ZeroModeOut(BaseModel):
    """An LMDI zero-handling mode."""

    id: str
    label: str
    description: str


class MetaSchema(BaseModel):
    """Everything the shell needs to render the active profile."""

    profile: ProfileRef
    profiles: list[ProfileRef]
    currency: CurrencyOut
    data_version: str
    dimensions: list[DimensionOut]
    segment_by: list[str]
    default_metric: str
    metrics: list[MetricOut]
    factors: list[FactorOut]
    tree: list[TreeNodeOut]
    capabilities: CapabilitiesOut
    whatif: WhatIfMeta | None
    audits: list[AuditMeta]
    kpis: list[KpiMeta]
    matrix_axes: MatrixAxesOut | None
    zero_modes: list[ZeroModeOut]
    data_span: DataSpanOut


@router.get("/meta/schema", operation_id="meta_schema", response_model=MetaSchema)
def meta_schema(ctx: CtxDep) -> MetaSchema:
    """The active profile: dimensions, filters, factors, tree nodes, levers and capabilities."""
    cat = ctx.catalog
    p, reg = cat.profile, cat.registry
    values = dimension_values(ctx.con, cat)
    span = data_span(ctx.con, cat)
    used = {f for m in p.metrics.values() if isinstance(m, ProductMetric) for f in m.factors}
    w = p.whatif
    o = p.overview
    return MetaSchema(
        profile=ProfileRef(id=p.id, label=p.label, data_label=p.data_label),
        profiles=[
            ProfileRef(id=c.profile.id, label=c.profile.label, data_label=c.profile.data_label)
            for c in ctx.state.catalogs.values()
            if analytic_path(ctx.settings, c.profile.id).exists()
        ],
        currency=CurrencyOut(code=p.currency.code, symbol=p.currency.symbol),
        data_version=ctx.data_version,
        dimensions=[
            DimensionOut(
                id=d,
                label=dim.label,
                values=values[d],
                value_labels={v: n for v, n in dim.value_labels.items() if v in values[d]},
            )
            for d, dim in p.dimensions.items()
        ],
        segment_by=list(p.segment_by),
        default_metric=p.default_metric,
        metrics=[
            MetricOut(
                id=mid,
                label=reg.metrics[mid].label,
                unit=reg.metrics[mid].unit,
                kind="product" if isinstance(m, ProductMetric) else "sum",
                factors=list(m.factors) if isinstance(m, ProductMetric) else [],
                terms=[]
                if isinstance(m, ProductMetric)
                else [TermOut(metric=t.metric, sign=t.sign) for t in m.terms],
            )
            for mid, m in p.metrics.items()
        ],
        factors=[
            FactorOut(
                id=fid,
                label=f.label,
                symbol=f.symbol,
                description=f.description,
                formula=factor_formula(cat, fid),
                shared=f.shared,
            )
            for fid, f in reg.factors.items()
            if fid in used
        ],
        tree=[TreeNodeOut(**vars(n)) for n in metric_tree(cat)],
        capabilities=CapabilitiesOut(
            whatif=p.capabilities.whatif,
            capacity_cap=p.capabilities.capacity_cap,
            scd2_audit=p.capabilities.scd2_audit,
            whatif_note=p.notes.whatif,
            scd2_audit_note=p.notes.scd2_audit,
        ),
        whatif=None
        if w is None
        else WhatIfMeta(
            levers=[
                LeverOut(
                    id=lid,
                    label=lv.label,
                    kind=lv.kind,
                    by=lv.by,
                    min=lv.min,
                    max=lv.max,
                    step=lv.step,
                    affects=list(lv.affects),
                )
                for lid, lv in w.levers.items()
            ],
            u_cap=w.u_cap,
            n_draws=w.n_draws,
            tornado_step=w.tornado_step,
            baseline_months=w.baseline_months,
            has_costs=w.costs.any,
        ),
        audits=[AuditMeta(id=aid, label=a.label, keys=list(a.keys)) for aid, a in p.audit.items()],
        kpis=[]
        if o is None
        else [
            KpiMeta(id=k.id, label=k.label, unit=k.unit, higher_is_better=k.higher_is_better)
            for k in o.kpis
        ],
        matrix_axes=None
        if o is None or o.matrix is None
        else MatrixAxesOut(
            x=o.matrix.x,
            y=o.matrix.y,
            size=o.matrix.size,
            x_axis=AxisOut(**o.matrix.x_axis.model_dump()),
            y_axis=AxisOut(**o.matrix.y_axis.model_dump()),
        ),
        zero_modes=[ZeroModeOut(id=i, label=lbl, description=d) for i, lbl, d in ZERO_MODES],
        data_span=DataSpanOut(
            first_month=span.first_month,
            last_month=span.last_month,
            months_end=span.months_end,
            first_day=span.first_day,
            last_day=span.last_day,
            left_out_months=[
                LeftOutMonthOut(**vars(m)) for m in left_out_months(ctx.con, cat, span)
            ],
        ),
    )
