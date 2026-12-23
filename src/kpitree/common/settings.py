"""Application settings read from environment / `.env` (see `.env.example`)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. All variables use the ``KPITREE_`` prefix."""

    model_config = SettingsConfigDict(
        env_prefix="KPITREE_", env_file=".env", extra="ignore", frozen=True
    )

    data_dir: Path = Path("data")
    analytic_db: Path = Path("data/gold/analytic.duckdb")
    app_state_db: Path = Path("app_state/app_state.sqlite")
    duckdb_memory_limit: str = "4GB"
    duckdb_threads: int = Field(default=4, ge=1)
    duckdb_temp_dir: Path = Path("data/tmp")
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"
    registry_path: Path = Path("metrics/registry.yaml")
    profiles_dir: Path = Path("profiles")
    profile: str = "car_rental"
    results_dir: Path = Path("experiments/results")

    def analytic_path(self, profile_id: str) -> Path:
        """Published database of a profile: the configured file for the default profile, and
        ``analytic_<profile>.duckdb`` next to it for every other one."""
        if profile_id == self.profile:
            return self.analytic_db
        return self.analytic_db.with_name(f"analytic_{profile_id}.duckdb")

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS origins as a list (localhost only by design)."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]
