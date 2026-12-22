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
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, model_validator

from kpitree.common.errors import ConfigError, EngineError
from kpitree.engine.factors import FactorSpec, ProductSpec, Term, check_telescopes

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)]
DataLabel = Literal["Synthetic (calibrated)", "Real data"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---- registry -------------------------------------------------------------------------------


class MeasureDef(_Strict):
    """An additive base quantity."""

    label: str
    unit: Literal["money", "days", "count"]
    description: str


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
    """A segment / filter dimension."""

    column: Identifier
    label: str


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

    label: str
    fact_table: Identifier
    date_column: Identifier
    quantity_column: Identifier
    pit_rate_column: Identifier
    row_filter: RowFilter | None = None
    versions_table: Identifier
    rate_column: Identifier
    current_column: Identifier
    keys: list[Identifier]


class Profile(_Strict):
    """``profiles/<id>.yaml``."""

    id: Identifier
    label: str
    data_label: DataLabel
    source: Source
    dimensions: dict[Identifier, Dimension]
    segment_by: list[Identifier]
    default_metric: Identifier
    metrics: dict[Identifier, ProductMetric | SumMetric]
    capabilities: Capabilities
    audit: dict[Identifier, VersionedRateAudit] = {}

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
        return self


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


class Catalog:
    """A profile checked against the registry, with engine specs and the SQL allow-list."""

    def __init__(self, registry: Registry, profile: Profile) -> None:
        self.registry = registry
        self.profile = profile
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

    @classmethod
    def load(cls, registry_path: Path, profile_path: Path) -> Catalog:
        """Load, validate and cross-check a registry and a profile."""
        return cls(load_registry(registry_path), load_profile(profile_path))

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
            names |= {
                a.fact_table,
                a.date_column,
                a.quantity_column,
                a.pit_rate_column,
                a.versions_table,
                a.rate_column,
                a.current_column,
            }
            if a.row_filter is not None:
                names.add(a.row_filter.column)
        return frozenset(names)
