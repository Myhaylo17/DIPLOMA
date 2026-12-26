"""ETL configuration: thresholds and switches with documented defaults (no magic numbers)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from kpitree.common.errors import ConfigError


class EtlConfig(BaseModel):
    """Settings of one ETL run. Unknown keys are errors.

    Attributes:
        r08_max_discount: Largest discount off ``tariff x billing_days`` that is still a normal
            promotion (R08 lower bound). Default 0.15: the promotion range the business allows.
        r08_max_markup: Largest surcharge above the tariff (R08 upper bound). Default 0.
        r08_tolerance: Absolute rounding tolerance in UAH on both bounds. Default 0.01.
        health_sla: Data Health Score SLA line (KB §3.11). Default 0.98.
        materialize_vehicle_days: Write ``vehicle_days`` to silver. ``None`` means: yes for
            tiers T, S and M, no for tier L (ADR-0009).
        gold_batch_rows: Vehicle-days plus rental-days that one batch of vehicles may hold while
            gold is built (ADR-0023). It sets the memory needed, not the result.
        publish_retries: Attempts to replace ``analytic.duckdb`` while a reader holds it
            (Windows refuses to replace an open file; ADR-0014).
        publish_retry_seconds: Pause between attempts.
        row_group_size: Rows per Parquet row group in bronze and silver.
        batch_rows: Rows per Arrow batch when streaming query results.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    r08_max_discount: Decimal = Field(default=Decimal("0.15"), ge=0, lt=1)
    r08_max_markup: Decimal = Field(default=Decimal("0"), ge=0)
    r08_tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)
    health_sla: float = Field(default=0.98, gt=0, le=1)
    materialize_vehicle_days: bool | None = None
    gold_batch_rows: int = Field(default=5_000_000, ge=1)
    publish_retries: int = Field(default=40, ge=1)
    publish_retry_seconds: float = Field(default=0.25, ge=0)
    row_group_size: int = Field(default=100_000, ge=1)
    batch_rows: int = Field(default=65_536, ge=1)

    def vehicle_days_for(self, tier: str) -> bool:
        """Whether ``vehicle_days`` is materialized for ``tier``."""
        if self.materialize_vehicle_days is not None:
            return self.materialize_vehicle_days
        return tier != "L"


def load_config(path: Path | None) -> EtlConfig:
    """Load an :class:`EtlConfig` from YAML, or the defaults when ``path`` is ``None``."""
    if path is None:
        return EtlConfig()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return EtlConfig.model_validate(data)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise ConfigError("invalid ETL config", file=str(path), error=str(exc)) from exc
