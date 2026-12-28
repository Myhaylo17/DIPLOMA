"""Pydantic models of ``metrics/registry.yaml`` and ``profiles/*.yaml`` (ADR-0007).

Unknown keys are errors (``extra="forbid"``). Identifiers that reach SQL (tables, columns) must
be plain lower-case names; together they form the allow-list of the profile. :class:`Catalog`
cross-checks a profile against the registry: every metric, factor and measure exists, every
product metric's factors telescope to its measure, every measure has a column.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    StringConstraints,
    Tag,
    ValidationError,
    model_validator,
)

from kpitree.common.errors import ConfigError, EngineError
from kpitree.contracts.ingest import FlatIngest, flat_tables
from kpitree.contracts.pipeline import DQ_RULES, ERROR_RULE_ORDER, DqRule
from kpitree.contracts.schemas import BOOKINGS
from kpitree.engine.factors import FactorSpec, ProductSpec, Term, check_telescopes

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)]
DataLabel = Literal["Synthetic (calibrated)", "Real data", "Uploaded data"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---- registry -------------------------------------------------------------------------------


class MeasureDef(_Strict):
    """An additive base quantity."""

    label: str
    unit: Literal["money", "days", "count"]
    description: str
    #: Name of the measure in formulas; the id when a profile gives none.
    name: str | None = None


class TermDef(_Strict):
    """A measure summed in the segment or over all segments."""

    measure: Identifier
    scope: Literal["segment", "total"]


class FactorDef(_Strict):
    """``numerator / denominator``."""

    label: str
    symbol: str
    description: str
    numerator: TermDef
    denominator: TermDef | None = None

    @property
    def shared(self) -> bool:
        """One value for the whole selection: every term is a total. The effect of such a factor
        in a segment follows the size of the segment and does not show where it changed (A-053)."""
        terms = (self.numerator, self.denominator)
        return all(t.scope == "total" for t in terms if t is not None)


class MetricDef(_Strict):
    """A metric; ``measure`` is set for product metrics, absent for additive ones."""

    label: str
    unit: Literal["money", "days", "count"]
    measure: Identifier | None = None


class Registry(_Strict):
    """``metrics/registry.yaml``."""

    version: Literal[1]
    measures: dict[Identifier, MeasureDef]
    factors: dict[Identifier, FactorDef]
    metrics: dict[Identifier, MetricDef]

    def measure_name(self, measure: str) -> str:
        """What formulas call a measure: the profile's name for it, or its id."""
        return self.measures[measure].name or measure

    @model_validator(mode="after")
    def _references(self) -> Registry:
        for fid, f in self.factors.items():
            for term in (f.numerator, f.denominator):
                if term is not None and term.measure not in self.measures:
                    raise ValueError(f"factor {fid} uses unknown measure {term.measure}")
        for mid, m in self.metrics.items():
            if m.measure is not None and m.measure not in self.measures:
                raise ValueError(f"metric {mid} uses unknown measure {m.measure}")
        return self


# ---- profile --------------------------------------------------------------------------------


class TableSource(_Strict):
    """A gold table and its time column."""

    table: Identifier
    time_column: Identifier


class Source(_Strict):
    """Where measures are read: complete months and, optionally, days."""

    monthly: TableSource
    daily: TableSource | None = None
    measures: dict[Identifier, Identifier]


class Dimension(_Strict):
    """A segment / filter dimension.

    ``value_labels`` gives values a display name. Data, filters and links keep the value itself,
    so a value without a name is shown as it is. ``kind`` tells units of the organization (who
    answers for a result) from categories of what is sold.
    """

    column: Identifier
    label: str
    kind: Literal["organizational", "category"] = "category"
    value_labels: dict[str, Annotated[str, StringConstraints(min_length=1, max_length=60)]] = {}

    @model_validator(mode="after")
    def _distinct_labels(self) -> Dimension:
        shown = [*self.value_labels.values()]
        if len(set(shown)) != len(shown):
            raise ValueError("value_labels must be distinct: two values would look the same")
        return self

    def value_text(self, value: str) -> str:
        """``Name (value)``, or the value alone when it has no name."""
        name = self.value_labels.get(value)
        return value if name is None else f"{name} ({value})"


class ProductMetric(_Strict):
    """A metric decomposed by LMDI over this factor chain."""

    factors: list[Identifier]


class SumTerm(_Strict):
    """A signed component of an additive metric."""

    metric: Identifier
    sign: Literal[1, -1]


class SumMetric(_Strict):
    """A metric that is a signed sum of product metrics (profit)."""

    terms: list[SumTerm]


class Currency(_Strict):
    """The single currency of a profile's money measures (display only, no conversion)."""

    code: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    symbol: Annotated[str, StringConstraints(min_length=1, max_length=4, pattern=r'^[^"\\]+$')]


class MeasureText(_Strict):
    """A profile's own wording of a registry measure."""

    label: str | None = None
    description: str | None = None
    name: Identifier | None = None
    #: ``count`` where the quantity of the domain is not a number of days.
    unit: Literal["days", "count"] | None = None


class FactorText(_Strict):
    """A profile's own wording of a registry factor (the definition itself cannot change)."""

    label: str | None = None
    symbol: str | None = None
    description: str | None = None


class LabelOverrides(_Strict):
    """Wording only: what a measure or factor is called in this domain."""

    measures: dict[Identifier, MeasureText] = {}
    factors: dict[Identifier, FactorText] = {}


class CapabilityNotes(_Strict):
    """Why a page is not offered, shown to the user instead of the page."""

    whatif: str | None = None
    scd2_audit: str | None = None


class Capabilities(_Strict):
    """Feature flags that hide pages the data cannot support (KB §1.1)."""

    scd2_audit: bool
    whatif: bool
    capacity_cap: bool


class RowFilter(_Strict):
    """``column = value``; the value is bound, the column is from the allow-list."""

    column: Identifier
    equals: str


class VersionedRateAudit(_Strict):
    """``quantity x rate`` valued at the PIT version (fact column) and at the current version."""

    kind: Literal["versioned_rate"] = "versioned_rate"
    label: str
    #: What the PIT and naive values measure, in lower case, for the page wording.
    value_label: str = "value"
    fact_table: Identifier
    date_column: Identifier
    quantity_column: Identifier
    pit_rate_column: Identifier
    row_filter: RowFilter | None = None
    versions_table: Identifier
    rate_column: Identifier
    current_column: Identifier
    version_column: Identifier
    valid_from_column: Identifier
    valid_to_column: Identifier
    keys: list[Identifier]

    def identifiers(self) -> set[str]:
        """Every table and column the audit puts into SQL, apart from the key dimensions."""
        names = {
            self.fact_table,
            self.date_column,
            self.quantity_column,
            self.pit_rate_column,
            self.versions_table,
            self.rate_column,
            self.current_column,
            self.version_column,
            self.valid_from_column,
            self.valid_to_column,
        }
        if self.row_filter is not None:
            names.add(self.row_filter.column)
        return names


class CostTerm(_Strict):
    """``round(base x (rate + ...), 2)`` per row of the actual table, as the ETL computes it."""

    id: Identifier
    label: str
    base_column: Identifier
    rate_columns: list[Identifier] = Field(min_length=1)
    #: Unit of the summed rate, for the version timeline.
    unit: Literal["money", "share"] = "money"


class CostComponent(_Strict):
    """A cost the actual table stores, and the terms that rebuild it from a rule version."""

    id: Identifier
    label: str
    stored_column: Identifier
    terms: list[CostTerm] = Field(min_length=1)


class VersionedCostAudit(_Strict):
    """``revenue - costs``: stored costs (PIT) against costs at the current rule version."""

    kind: Literal["versioned_cost"]
    label: str
    value_label: str
    actual_table: Identifier
    date_column: Identifier
    revenue_column: Identifier
    #: Quantity of the page (e.g. available days) and the records of the version timeline.
    quantity_column: Identifier
    count_column: Identifier
    components: list[CostComponent] = Field(min_length=1)
    versions_table: Identifier
    current_column: Identifier
    version_column: Identifier
    valid_from_column: Identifier
    valid_to_column: Identifier
    keys: list[Identifier]

    @model_validator(mode="after")
    def _unique_ids(self) -> VersionedCostAudit:
        components = [c.id for c in self.components]
        terms = [term.id for c in self.components for term in c.terms]
        for ids in (components, terms):
            if len(set(ids)) != len(ids):
                raise ValueError(f"cost audit ids must be unique: {ids}")
        return self

    @property
    def terms(self) -> list[CostTerm]:
        """Every term, in component order."""
        return [term for c in self.components for term in c.terms]

    def identifiers(self) -> set[str]:
        """Every table and column the audit puts into SQL, apart from the key dimensions."""
        names = {
            self.actual_table,
            self.date_column,
            self.revenue_column,
            self.quantity_column,
            self.count_column,
            self.versions_table,
            self.current_column,
            self.version_column,
            self.valid_from_column,
            self.valid_to_column,
        }
        names |= {c.stored_column for c in self.components}
        for term in self.terms:
            names |= {term.base_column, *term.rate_columns}
        return names


class VersionedAttributionAudit(_Strict):
    """Facts by the keys they carry (PIT) against the keys of the entity's last version.

    "Last" is the highest version number: an entity that has left has no version flagged
    current, so its last known keys are its current ones (ADR-0020).
    """

    kind: Literal["versioned_attribution"]
    label: str
    value_label: str
    fact_table: Identifier
    date_column: Identifier
    value_column: Identifier
    quantity_column: Identifier
    entity_column: Identifier
    #: What the entity is called on the page (e.g. "Vehicle").
    entity_label: str
    row_filter: RowFilter | None = None
    versions_table: Identifier
    version_column: Identifier
    keys: list[Identifier]

    def identifiers(self) -> set[str]:
        """Every table and column the audit puts into SQL, apart from the key dimensions."""
        names = {
            self.fact_table,
            self.date_column,
            self.value_column,
            self.quantity_column,
            self.entity_column,
            self.versions_table,
            self.version_column,
        }
        if self.row_filter is not None:
            names.add(self.row_filter.column)
        return names


def _audit_kind(value: object) -> object:
    """The ``kind`` of an audit entry; without one it is a versioned rate."""
    if isinstance(value, dict):
        return value.get("kind", "versioned_rate")
    return getattr(value, "kind", None)


AuditDef = Annotated[
    Annotated[VersionedRateAudit, Tag("versioned_rate")]
    | Annotated[VersionedCostAudit, Tag("versioned_cost")]
    | Annotated[VersionedAttributionAudit, Tag("versioned_attribution")],
    Discriminator(_audit_kind),
]


class VersionedRate(_Strict):
    """A rate in a versioned (SCD2) table, averaged over the days of a month."""

    table: Identifier
    rate_column: Identifier
    valid_from_column: Identifier
    valid_to_column: Identifier
    keys: list[Identifier]


class WhatIfCosts(_Strict):
    """Cost measures of the What-If; all optional, so a revenue-only profile needs none.

    ``variable`` is split into a part per rented day and ``revenue_share`` x revenue (the
    maintenance share of the car-rental profile); ``fixed`` is charged per available day.
    """

    variable: Identifier | None = None
    revenue_share: VersionedRate | None = None
    fixed: Identifier | None = None

    @property
    def any(self) -> bool:
        """At least one cost measure, so profit can be simulated."""
        return self.variable is not None or self.fixed is not None


class ElasticityModel(_Strict):
    """Log-log fixed-effects demand model (KB §4.3): quantity on price = revenue / quantity."""

    quantity: Identifier
    revenue: Identifier
    group_by: Identifier
    window_months: int | None = Field(default=None, ge=12)
    # "serial" for data with few segments per group, where "cluster" is far too narrow (ADR-0026)
    standard_errors: Literal["cluster", "serial"] = "cluster"


LeverKind = Literal["price", "capacity", "demand", "cost"]


class Lever(_Strict):
    """A What-If slider. Values are fractions (0.10 = +10 %) per value of ``by`` (or global)."""

    label: str
    kind: LeverKind
    by: Identifier | None = None
    min: float = Field(gt=-1)
    max: float
    step: float = Field(gt=0)
    affects: list[Literal["revenue", "profit"]]

    @model_validator(mode="after")
    def _range(self) -> Lever:
        if not self.min <= 0 <= self.max or self.min == self.max:
            raise ValueError(f"lever range [{self.min}, {self.max}] must contain 0")
        return self


class WhatIf(_Strict):
    """What-If section of a profile (KB §4.3)."""

    capacity: Identifier | None = None
    u_cap: float = Field(default=0.92, gt=0, le=1)
    baseline_months: int = Field(default=12, ge=1, le=12)
    n_draws: int = Field(default=1000, ge=100, le=20000)
    tornado_step: float = Field(default=0.10, gt=0, lt=1)
    elasticity: ElasticityModel
    costs: WhatIfCosts = WhatIfCosts()
    levers: dict[Identifier, Lever]
    #: A caveat on the estimated reaction to the price, shown with every result.
    notice: str | None = None


KpiUnit = Literal["money", "share", "days", "count"]


class KpiDef(_Strict):
    """An Overview card: a signed sum of measures, or a ratio of two such sums.

    Terms are measure ids; a leading ``-`` subtracts (``-variable_costs``).
    """

    id: Identifier
    label: str
    unit: KpiUnit
    numerator: list[str] = Field(min_length=1)
    denominator: list[str] | None = None
    higher_is_better: bool = True


class Quadrants(_Strict):
    """Names of the four quadrants of the matrix (x, y high or low against the medians)."""

    high_high: str
    high_low: str
    low_high: str
    low_low: str


class AxisFormat(_Strict):
    """Axis of the matrix: tick step in units of the KPI (``None``: from the data) and digits."""

    step: float | None = Field(default=None, gt=0)
    digits: int = Field(default=0, ge=0, le=4)


class MatrixDef(_Strict):
    """Overview bubble matrix: KPI ids on the axes and for the bubble size."""

    x: Identifier
    y: Identifier
    size: Identifier
    quadrants: Quadrants
    x_axis: AxisFormat = AxisFormat()
    y_axis: AxisFormat = AxisFormat()


class Overview(_Strict):
    """Overview page (KB §6.4): cards, headline metric and the matrix."""

    kpis: list[KpiDef] = Field(min_length=1, max_length=6)
    matrix: MatrixDef | None = None


def split_term(term: str) -> tuple[int, str]:
    """``"-fixed_costs"`` becomes ``(-1, "fixed_costs")``; ``"revenue"`` becomes ``(1, ...)``."""
    return (-1, term[1:]) if term.startswith("-") else (1, term)


class CountedDef(_Strict):
    """Payload values that make a record count in the KPI (a cancelled one earns nothing)."""

    field: Identifier
    values: list[Annotated[str, StringConstraints(min_length=1)]] = Field(min_length=1)


class ImpactDef(_Strict):
    """What a leaked row would change: `measure` by its amount, `moves` by an unknown size."""

    measure: Identifier
    moves: list[Identifier] = []
    #: Without it every row counts.
    counted: CountedDef | None = None

    @property
    def measures(self) -> list[str]:
        """Every measure a leaked row would change."""
        return [self.measure, *self.moves]

    @model_validator(mode="after")
    def _distinct_measures(self) -> ImpactDef:
        if len(set(self.measures)) != len(self.measures):
            raise ValueError(f"impact measures must be distinct: {self.measures}")
        return self


class QualityDef(_Strict):
    """Which payload fields carry the value of a rejected row (ADR-0021).

    Value of a row = ``amount_field`` x the sum of ``quantity_fields`` (1 when none). The fields
    are keys of the raw payload, not SQL identifiers. A ``currency_field`` marks rows in another
    currency than the profile's, which are counted but never summed.
    """

    amount_field: Identifier
    currency_field: Identifier | None = None
    quantity_fields: list[Identifier] = []
    #: What a rejected row would change in the KPIs if its rule were off (ADR-0022).
    impact: ImpactDef | None = None

    @property
    def fields(self) -> list[str]:
        """Every payload field the block reads."""
        return [
            self.amount_field,
            *([self.currency_field] if self.currency_field else []),
            *self.quantity_fields,
        ]

    @model_validator(mode="after")
    def _distinct(self) -> QualityDef:
        if len(set(self.fields)) != len(self.fields):
            raise ValueError(f"quality fields must be distinct: {self.fields}")
        return self


class Profile(_Strict):
    """``profiles/<id>.yaml``."""

    id: Identifier
    label: str
    data_label: DataLabel
    currency: Currency
    labels: LabelOverrides = LabelOverrides()
    notes: CapabilityNotes = CapabilityNotes()
    ingest: FlatIngest | None = None
    source: Source
    dimensions: dict[Identifier, Dimension]
    segment_by: list[Identifier]
    default_metric: Identifier
    metrics: dict[Identifier, ProductMetric | SumMetric]
    capabilities: Capabilities
    audit: dict[Identifier, AuditDef] = {}
    whatif: WhatIf | None = None
    overview: Overview | None = None
    quality: QualityDef | None = None

    @model_validator(mode="after")
    def _internal(self) -> Profile:
        unknown = [d for d in self.segment_by if d not in self.dimensions]
        if unknown or not self.segment_by or len(set(self.segment_by)) != len(self.segment_by):
            raise ValueError(f"segment_by must list distinct known dimensions: {self.segment_by}")
        if self.default_metric not in self.metrics:
            raise ValueError(f"default_metric {self.default_metric} is not a profile metric")
        for mid, m in self.metrics.items():
            if isinstance(m, SumMetric):
                for t in m.terms:
                    if not isinstance(self.metrics.get(t.metric), ProductMetric):
                        raise ValueError(f"{mid}: term {t.metric} must be a product metric")
        for aid, a in self.audit.items():
            if any(k not in self.dimensions for k in a.keys):
                raise ValueError(f"audit {aid}: keys must be dimensions")
        if self.capabilities.scd2_audit and not self.audit:
            raise ValueError("scd2_audit needs an audit section")
        if self.capabilities.whatif and self.whatif is None:
            raise ValueError("whatif capability needs a whatif section")
        if self.whatif is not None:
            self._check_whatif(self.whatif)
        if self.overview is not None:
            self._check_overview(self.overview)
        if self.ingest is not None:
            self._check_ingest(self.ingest)
        if self.quality is not None:
            self._check_quality(self.quality)
        return self

    def _check_quality(self, quality: QualityDef) -> None:
        """The payload of a rejected row has the columns the profile's pipeline reads."""
        payload = (
            set(self.ingest.source_columns)
            if self.ingest is not None
            else set(BOOKINGS.schema.names)
        )
        impact = quality.impact
        read = [*quality.fields]
        if impact is not None and impact.counted is not None:
            read.append(impact.counted.field)
        unknown = [f for f in read if f not in payload]
        if unknown:
            raise ValueError(f"quality: fields {unknown} are not in the payload of a rejected row")
        if impact is not None:
            missing = [m for m in impact.measures if m not in self.source.measures]
            if missing:
                raise ValueError(f"quality impact: measures without a column: {missing}")

    def _check_ingest(self, ingest: FlatIngest) -> None:
        """The profile reads exactly the tables its own pipeline writes."""
        tables = flat_tables(ingest)
        read = [(self.source.monthly, tables.monthly)]
        if self.source.daily is not None:
            read.append((self.source.daily, tables.daily))
        for source, spec in read:
            columns = set(spec.schema.names)
            wanted = {source.time_column, *self.source.measures.values()}
            wanted |= {d.column for d in self.dimensions.values()}
            if source.table != spec.name or not wanted <= columns:
                raise ValueError(f"ingest writes {spec.name}{sorted(columns)}, not {source.table}")

    def _check_overview(self, o: Overview) -> None:
        ids = [k.id for k in o.kpis]
        if len(set(ids)) != len(ids):
            raise ValueError("overview: KPI ids must be distinct")
        for k in o.kpis:
            terms = [*k.numerator, *(k.denominator or [])]
            unknown = [t for t in terms if split_term(t)[1] not in self.source.measures]
            if unknown:
                raise ValueError(f"overview KPI {k.id}: measures without a column: {unknown}")
        if o.matrix is not None:
            missing = [m for m in (o.matrix.x, o.matrix.y, o.matrix.size) if m not in ids]
            if missing:
                raise ValueError(f"overview matrix: unknown KPI ids {missing}")

    def _check_whatif(self, w: WhatIf) -> None:
        e, c = w.elasticity, w.costs
        measures = [e.quantity, e.revenue, w.capacity, c.variable, c.fixed]
        unknown = [m for m in measures if m is not None and m not in self.source.measures]
        if unknown:
            raise ValueError(f"whatif: measures without a column: {unknown}")
        if e.group_by not in self.segment_by:
            raise ValueError("whatif: elasticity group_by must be a segment dimension")
        if c.revenue_share is not None:
            if c.variable is None:
                raise ValueError("whatif: revenue_share needs variable costs")
            if any(k not in self.segment_by for k in c.revenue_share.keys):
                raise ValueError("whatif: revenue_share keys must be segment dimensions")
        if c.fixed is not None and w.capacity is None:
            raise ValueError("whatif: fixed costs are per available day and need capacity")
        if self.capabilities.capacity_cap and w.capacity is None:
            raise ValueError("whatif: capacity_cap needs a capacity measure")
        for lid, lever in w.levers.items():
            if lever.by is not None and lever.by not in self.segment_by:
                raise ValueError(f"whatif lever {lid}: by must be a segment dimension")
            if lever.kind == "capacity" and w.capacity is None:
                raise ValueError(f"whatif lever {lid}: capacity lever needs a capacity measure")
            if lever.kind == "cost" and not c.any:
                raise ValueError(f"whatif lever {lid}: cost lever needs cost measures")
            if "profit" in lever.affects and not c.any:
                raise ValueError(f"whatif lever {lid}: affects profit but there are no costs")


# ---- loading and cross-checks ---------------------------------------------------------------


def _read_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError("file not found", file=str(path)) from exc
    except yaml.YAMLError as exc:
        raise ConfigError("invalid YAML", file=str(path), error=str(exc)) from exc


def load_registry(path: Path) -> Registry:
    """Read and validate the registry.

    Raises:
        ConfigError: on a missing file, bad YAML or a schema violation.
    """
    try:
        return Registry.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError("invalid registry", file=str(path), errors=exc.errors()) from exc


def load_profile(path: Path) -> Profile:
    """Read and validate one profile.

    Raises:
        ConfigError: on a missing file, bad YAML or a schema violation.
    """
    try:
        return Profile.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError("invalid profile", file=str(path), errors=exc.errors()) from exc


def _reworded(registry: Registry, profile: Profile) -> Registry:
    """The registry with the profile's labels on measures and factors.

    Raises:
        ConfigError: if a label names a measure or factor the registry does not have.
    """
    unknown = sorted(set(profile.labels.measures) - set(registry.measures)) + sorted(
        set(profile.labels.factors) - set(registry.factors)
    )
    if unknown:
        raise ConfigError("labels for unknown measures or factors", names=unknown)
    measures = {
        k: v.model_copy(update=profile.labels.measures[k].model_dump(exclude_none=True))
        if k in profile.labels.measures
        else v
        for k, v in registry.measures.items()
    }
    factors = {
        k: v.model_copy(update=profile.labels.factors[k].model_dump(exclude_none=True))
        if k in profile.labels.factors
        else v
        for k, v in registry.factors.items()
    }
    return registry.model_copy(update={"measures": measures, "factors": factors})


class Catalog:
    """A profile checked against the registry, with engine specs and the SQL allow-list.

    ``registry`` carries the profile's own wording (``labels``), so every consumer shows it.
    """

    #: Text of the profile file, when the catalog was loaded from one.
    profile_yaml: str = ""

    def __init__(self, registry: Registry, profile: Profile) -> None:
        self.registry = _reworded(registry, profile)
        self.profile = profile
        registry = self.registry
        self._products: dict[str, ProductSpec] = {}
        for mid, m in profile.metrics.items():
            if mid not in registry.metrics:
                raise ConfigError(
                    "profile metric is not in the registry", profile=profile.id, metric=mid
                )
            definition = registry.metrics[mid]
            if isinstance(m, ProductMetric):
                if definition.measure is None:
                    raise ConfigError("product metric needs a measure in the registry", metric=mid)
                self._products[mid] = self._product(mid, definition.measure, m)
            elif definition.measure is not None:
                raise ConfigError("additive metric must not have a measure", metric=mid)
        used = {name for spec in self._products.values() for name in spec.measures}
        missing = sorted(used - set(profile.source.measures))
        if missing:
            raise ConfigError("measures without a column", profile=profile.id, measures=missing)
        impact = profile.quality.impact if profile.quality is not None else None
        if impact is not None and registry.measures[impact.measure].unit != "money":
            raise ConfigError(
                "quality impact needs a money measure", profile=profile.id, measure=impact.measure
            )

    def _product(self, mid: str, measure: str, m: ProductMetric) -> ProductSpec:
        specs = []
        for fid in m.factors:
            if fid not in self.registry.factors:
                raise ConfigError("unknown factor", metric=mid, factor=fid)
            f = self.registry.factors[fid]
            den = f.denominator
            specs.append(
                FactorSpec(
                    fid,
                    Term(f.numerator.measure, f.numerator.scope),
                    Term(den.measure, den.scope) if den is not None else None,
                )
            )
        spec = ProductSpec(mid, measure, tuple(specs))
        try:
            check_telescopes(spec)
        except EngineError as exc:
            raise ConfigError(exc.message, profile=self.profile.id, **exc.context) from exc
        return spec

    @property
    def shared_factors(self) -> frozenset[str]:
        """Factors with one value for the whole selection (:attr:`FactorDef.shared`)."""
        return frozenset(fid for fid, f in self.registry.factors.items() if f.shared)

    @property
    def dq_rules(self) -> tuple[DqRule, ...]:
        """Data-quality rules of the profile's pipeline, in the order error rules apply."""
        ingest = self.profile.ingest
        return DQ_RULES if ingest is None else ingest.dq_rules

    @property
    def error_rule_order(self) -> tuple[str, ...]:
        """Order in which the error rules claim a row."""
        if self.profile.ingest is None:
            return ERROR_RULE_ORDER
        return tuple(r.code for r in self.profile.ingest.rules if r.severity == "error")

    @classmethod
    def load(cls, registry_path: Path, profile_path: Path) -> Catalog:
        """Load, validate and cross-check a registry and a profile."""
        catalog = cls(load_registry(registry_path), load_profile(profile_path))
        catalog.profile_yaml = profile_path.read_text(encoding="utf-8")
        return catalog

    def metric(self, metric_id: str) -> ProductMetric | SumMetric:
        """A metric of the profile.

        Raises:
            ConfigError: if the profile has no such metric.
        """
        if metric_id not in self.profile.metrics:
            raise ConfigError("unknown metric", profile=self.profile.id, metric=metric_id)
        return self.profile.metrics[metric_id]

    def product(self, metric_id: str) -> ProductSpec:
        """Engine spec of a product metric."""
        if metric_id not in self._products:
            raise ConfigError("not a product metric", metric=metric_id)
        return self._products[metric_id]

    def components(self, metric_id: str) -> list[tuple[ProductSpec, Literal[1, -1]]]:
        """Product specs and signs of a metric (one ``(spec, 1)`` for a product metric)."""
        m = self.metric(metric_id)
        if isinstance(m, ProductMetric):
            return [(self.product(metric_id), 1)]
        return [(self.product(t.metric), t.sign) for t in m.terms]

    def measures_of(self, metric_id: str) -> list[str]:
        """Measures needed to decompose a metric, in registry order."""
        needed = {name for spec, _ in self.components(metric_id) for name in spec.measures}
        return [name for name in self.registry.measures if name in needed]

    @property
    def allow_list(self) -> frozenset[str]:
        """Every identifier the profile may put into SQL."""
        p = self.profile
        names = {p.source.monthly.table, p.source.monthly.time_column}
        if p.source.daily is not None:
            names |= {p.source.daily.table, p.source.daily.time_column}
        names |= set(p.source.measures.values())
        names |= {d.column for d in p.dimensions.values()}
        for a in p.audit.values():
            names |= a.identifiers()
        share = p.whatif.costs.revenue_share if p.whatif is not None else None
        if share is not None:
            names |= {share.table, share.rate_column, share.valid_from_column}
            names.add(share.valid_to_column)
        return frozenset(names)
