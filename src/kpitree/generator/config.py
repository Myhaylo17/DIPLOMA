"""Generator configuration: strict Pydantic models, YAML loading, deep merge and hashing.

Layers, later wins: ``configs/base.yaml`` < ``configs/tier_<t>.yaml`` < optional user file.
Calibration parameters come from ``configs/calibration.defaults.yaml`` and are replaced by a
``calibration.json`` produced by ``kpitree-gen calibrate``. Unknown keys are errors.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kpitree.common.errors import ConfigError

CONFIG_DIR = Path(__file__).parent / "configs"
Tier = Literal["T", "S", "M", "L"]
BranchType = Literal["airport", "city_center", "station", "suburban"]
BRANCH_TYPES: tuple[BranchType, ...] = ("airport", "city_center", "station", "suburban")


class Strict(BaseModel):
    """Base model: unknown keys are errors, instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --- calibration (with provenance) -----------------------------------------------------------
class Provenance(Strict):
    source: Literal["real", "assumed"]
    dataset: str | None = None
    rows_used: int | None = None
    date: str


class HolidayWindow(Strict):
    from_md: str = Field(pattern=r"^\d{2}-\d{2}$")
    to_md: str = Field(pattern=r"^\d{2}-\d{2}$")
    mult: float = Field(gt=0)


class Seasonality(Provenance):
    value: tuple[float, ...] = Field(min_length=12, max_length=12)


class Weekday(Provenance):
    value: tuple[float, ...] = Field(min_length=7, max_length=7)


class HourlyPickup(Provenance):
    value: tuple[float, ...] = Field(min_length=24, max_length=24)


class Holidays(Provenance):
    value: tuple[HolidayWindow, ...]


class LeadTime(Provenance):
    median_days: float = Field(gt=0)
    sigma: float = Field(gt=0)


class Cancellation(Provenance):
    intercept: float
    slope: float


class Calibration(Strict):
    """Calibrated (or assumed) parameters of the demand, lead-time and cancellation shapes."""

    seasonality: Seasonality
    weekday: Weekday
    hourly_pickup: HourlyPickup
    holidays: Holidays
    lead_time: LeadTime
    cancellation: Cancellation

    def season_index(self) -> NDArray[np.float64]:
        """Monthly index normalised to mean 1."""
        v = np.asarray(self.seasonality.value, dtype=np.float64)
        return v / v.mean()

    def weekday_index(self) -> NDArray[np.float64]:
        """Monday..Sunday index normalised to mean 1."""
        v = np.asarray(self.weekday.value, dtype=np.float64)
        return v / v.mean()

    def hourly_probs(self) -> NDArray[np.float64]:
        """Pickup-hour probabilities summing to 1."""
        v = np.asarray(self.hourly_pickup.value, dtype=np.float64)
        return v / v.sum()

    def provenance(self) -> dict[str, dict[str, Any]]:
        """Provenance of every parameter group, for ground_truth.json and docs."""
        return {
            name: getattr(self, name).model_dump(include={"source", "dataset", "rows_used", "date"})
            for name in (
                "seasonality",
                "weekday",
                "hourly_pickup",
                "holidays",
                "lead_time",
                "cancellation",
            )
        }


# --- domain ------------------------------------------------------------------------------------
class ClassSpec(Strict):
    class_id: str = Field(pattern=r"^[A-Z0-9]{2,8}$")
    name: str
    initial_price: float = Field(gt=0)
    elasticity: float = Field(lt=0)
    fleet_share: float = Field(gt=0)
    dpu_per_day: float = Field(ge=0)
    target_margin: float = Field(lt=1)


class BranchTypeSpec(Strict):
    price_factor: float = Field(gt=0)
    demand_factor: float = Field(gt=0)


class Domain(Strict):
    currency: str
    classes: tuple[ClassSpec, ...] = Field(min_length=1)
    branch_types: dict[BranchType, BranchTypeSpec]
    cities: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _shares_sum_to_one(self) -> Domain:
        total = sum(c.fleet_share for c in self.classes)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"class fleet shares must sum to 1, got {total}")
        if len({c.class_id for c in self.classes}) != len(self.classes):
            raise ValueError("class ids must be unique")
        return self


# --- model parameters ----------------------------------------------------------------------------
class Duration(Strict):
    extra_mean: float = Field(gt=0)
    extra_size: float = Field(gt=0)
    min_days: int = Field(ge=1)
    max_days: int = Field(ge=1)


class ReturnDelta(Strict):
    values: tuple[int, ...]
    weights: tuple[float, ...]

    @model_validator(mode="after")
    def _same_length(self) -> ReturnDelta:
        if len(self.values) != len(self.weights) or abs(sum(self.weights) - 1) > 1e-6:
            raise ValueError("return_delta_hours: values/weights must match and weights sum to 1")
        return self


class Maintenance(Strict):
    start_prob_per_idle_day: float = Field(ge=0, le=1)
    min_days: int = Field(ge=1)
    max_days: int = Field(ge=1)
    assumed_share: float = Field(ge=0, lt=1)


class Promo(Strict):
    share_without: float = Field(ge=0, le=1)
    min_pct: int = Field(ge=0, le=100)
    max_pct: int = Field(ge=0, le=100)


class Overrides(Strict):
    share: float = Field(ge=0, le=1)
    min_pct: int = Field(ge=1, le=99)
    max_pct: int = Field(ge=1, le=99)


class FleetDynamics(Strict):
    removal_rate_per_year: float = Field(ge=0)
    transfer_rate_per_year: float = Field(ge=0)
    reclassify_rate_per_year: float = Field(ge=0)
    replacement_prob: float = Field(ge=0, le=1)
    replacement_delay_days: int = Field(ge=0)


class TariffDynamics(Strict):
    interval_months_min: int = Field(ge=1)
    interval_months_max: int = Field(ge=1)
    change_pct_min: float = Field(ge=0)
    change_pct_max: float = Field(ge=0)
    positive_share: float = Field(ge=0, le=1)


class CostParams(Strict):
    variable_cost_per_rental: float = Field(ge=0)
    maintenance_pct: float = Field(ge=0, lt=1)
    annual_inflation: float = Field(ge=0)


class Solver(Strict):
    tolerance: float = Field(gt=0)
    max_iter: int = Field(ge=1)


class ModelParams(Strict):
    dispersion: float = Field(gt=0)
    fleet_branch_weight_exponent: float
    duration: Duration
    return_delta_hours: ReturnDelta
    turnaround_hours: int = Field(ge=0)
    maintenance: Maintenance
    promo: Promo
    overrides: Overrides
    no_show_rate: float = Field(ge=0, lt=1)
    max_lead_days: int = Field(ge=1)
    trend_annual_growth: float
    fleet: FleetDynamics
    tariff: TariffDynamics
    costs: CostParams
    solver: Solver


# --- events ---------------------------------------------------------------------------------------
class G1(Strict):
    month: int = Field(ge=1)
    class_id: str
    city_branches: int = Field(ge=0)
    price_factor: float = Field(gt=0)


class G2(Strict):
    month: int = Field(ge=1)
    fleet_fraction: float = Field(ge=0)


class G3(Strict):
    month_from: int = Field(ge=1)
    month_to: int = Field(ge=1)
    demand_mult: float = Field(gt=0)


class G4(Strict):
    month: int = Field(ge=1)
    demand_mult: dict[str, float]


class G6(Strict):
    month_from: int = Field(ge=1)
    month_to: int = Field(ge=1)
    class_id: str
    n_branches: int = Field(ge=1)
    price_factor: float = Field(gt=0, lt=1)
    min_price_factor: float = Field(gt=0, lt=1)


class G7(Strict):
    month: int = Field(ge=1)
    maintenance_pct_add: float = Field(ge=0)


class Events(Strict):
    G1: G1
    G2: G2
    G3: G3
    G4: G4
    G6: G6
    G7: G7


class Defects(Strict):
    rate: float = Field(ge=0, le=0.2)
    shares: dict[str, float]

    @field_validator("shares")
    @classmethod
    def _valid_shares(cls, v: dict[str, float]) -> dict[str, float]:
        expected = {f"R0{i}" for i in range(1, 8)}
        if set(v) != expected:
            raise ValueError(f"defect shares must cover exactly {sorted(expected)}")
        if abs(sum(v.values()) - 1.0) > 1e-6:
            raise ValueError("defect shares must sum to 1")
        return v


# --- top level ---------------------------------------------------------------------------
class GeneratorConfig(Strict):
    """Everything that determines a generator run (besides the seed)."""

    tier: Tier
    start_date: date = date(2023, 1, 1)
    months: int = Field(ge=2)
    n_vehicles: int = Field(ge=1)
    branch_counts: dict[BranchType, int]
    target_bookings: int = Field(ge=1)
    target_utilization: float = Field(gt=0, lt=1)
    utilization_tolerance: float = Field(gt=0)
    bookings_tolerance: float = Field(gt=0)
    baseline_months: int = Field(ge=1)
    partition: Literal["year", "month"]
    row_group_size: int = Field(ge=1000)
    domain: Domain
    model: ModelParams
    events: Events
    defects: Defects
    calibration: Calibration

    @model_validator(mode="after")
    def _consistent(self) -> GeneratorConfig:
        if not any(self.branch_counts.values()):
            raise ValueError("at least one branch is required")
        class_ids = {c.class_id for c in self.domain.classes}
        for ref in (self.events.G1.class_id, self.events.G6.class_id, *self.events.G4.demand_mult):
            if ref not in class_ids:
                raise ValueError(f"event references unknown class {ref!r}")
        if self.events.G3.month_to < self.events.G3.month_from:
            raise ValueError("G3: month_to before month_from")
        if self.events.G6.month_to < self.events.G6.month_from:
            raise ValueError("G6: month_to before month_from")
        if self.baseline_months >= self.months:
            raise ValueError("baseline_months must be shorter than the simulated window")
        if self.model.duration.max_days < self.model.duration.min_days:
            raise ValueError("duration: max_days < min_days")
        return self

    def canonical_json(self) -> str:
        """Canonical JSON of the full configuration (stable key order)."""
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    @property
    def sha256(self) -> str:
        """SHA-256 of the canonical configuration."""
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError("cannot read config file", file=str(path), error=str(exc)) from exc
    if not isinstance(data, dict):
        raise ConfigError("config file must contain a mapping", file=str(path))
    return data


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return ``base`` with ``override`` merged in recursively (mappings merge, rest replaces)."""
    out = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = deepcopy(value)
    return out


def load_calibration(path: Path | None = None) -> dict[str, Any]:
    """Load calibration parameters: defaults, replaced group by group by ``path`` if given."""
    params = _read_yaml(CONFIG_DIR / "calibration.defaults.yaml")
    if path is not None:
        try:
            real = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(
                "cannot read calibration file", file=str(path), error=str(exc)
            ) from exc
        if not isinstance(real, dict):
            raise ConfigError("calibration file must contain a JSON object", file=str(path))
        params = deep_merge(params, real)
    return params


def load_config(
    tier: Tier,
    config_path: Path | None = None,
    calibration_path: Path | None = None,
) -> GeneratorConfig:
    """Build and validate the configuration for a tier.

    Args:
        tier: ``T``, ``S``, ``M`` or ``L``.
        config_path: Optional YAML file merged on top of the tier file.
        calibration_path: Optional ``calibration.json`` replacing assumed parameter groups.

    Raises:
        ConfigError: unreadable file, unknown key or invalid value.
    """
    merged = _read_yaml(CONFIG_DIR / "base.yaml")
    merged = deep_merge(merged, _read_yaml(CONFIG_DIR / f"tier_{tier.lower()}.yaml"))
    if config_path is not None:
        merged = deep_merge(merged, _read_yaml(config_path))
    merged["calibration"] = load_calibration(calibration_path)
    try:
        return GeneratorConfig.model_validate(merged)
    except ValueError as exc:
        raise ConfigError("invalid generator configuration", tier=tier, error=str(exc)) from exc
