"""Application settings read from environment / `.env` (see `.env.example`)."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from kpitree.common.env_file import ENV_ENCODING, ENV_FILE

_WORKSPACE_ID = re.compile(r"ws_[0-9a-f]{12}")


def is_workspace_id(text: str) -> bool:
    """Whether ``text`` has the form of a workspace id (made by the server only, ADR-0026)."""
    return _WORKSPACE_ID.fullmatch(text) is not None


def _hosted(field: str, name: str) -> AliasChoices:
    """``KPITREE_<FIELD>`` and the short ``name`` a host sets; the long one wins, because the
    worker process gets its limits through it."""
    return AliasChoices(f"KPITREE_{field.upper()}", name)


class Settings(BaseSettings):
    """Runtime settings. Variables use the ``KPITREE_`` prefix; the limits of an upload also have
    the short names of ``.env.example`` (ADR-0027)."""

    model_config = SettingsConfigDict(
        env_prefix="KPITREE_",
        env_file=ENV_FILE,
        env_file_encoding=ENV_ENCODING,
        extra="ignore",
        frozen=True,
        populate_by_name=True,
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

    # Data ingest and workspaces (ADR-0026, ADR-0027). The memory limit and the threads are those
    # of the child process that reads an uploaded file, not of the API.
    ingest_max_mb: float = Field(
        default=2048, gt=0, validation_alias=_hosted("ingest_max_mb", "INGEST_MAX_MB")
    )
    ingest_max_unpacked_mb: float = Field(
        default=8192,
        gt=0,
        validation_alias=_hosted("ingest_max_unpacked_mb", "INGEST_MAX_UNPACKED_MB"),
    )
    ingest_max_rows: int = Field(
        default=15_000_000, ge=1, validation_alias=_hosted("ingest_max_rows", "INGEST_MAX_ROWS")
    )
    ingest_max_columns: int = Field(default=100, ge=1)
    ingest_max_segment_values: int = Field(default=50, ge=1)
    ingest_min_months: int = Field(default=2, ge=2)
    ingest_max_workspaces: int = Field(default=20, ge=1)  # of one person
    ingest_max_workspaces_total: int = Field(default=200, ge=1)
    ingest_max_uploads: int = Field(default=5, ge=1)  # of one person
    ingest_max_uploads_total: int = Field(default=20, ge=1)
    ingest_upload_ttl_seconds: int = Field(default=3600, ge=1)
    ingest_max_waiting_jobs: int = Field(default=5, ge=1)  # of one person
    ingest_max_waiting_jobs_total: int = Field(default=20, ge=1)
    ingest_receive_idle_seconds: float = Field(default=60, gt=0)  # without a byte
    ingest_receive_timeout_seconds: float = Field(default=7200, gt=0)
    max_scenarios: int = Field(default=50, ge=1)  # of one data set
    ingest_memory_limit: str = Field(
        default="1GB", validation_alias=_hosted("ingest_memory_limit", "DUCKDB_MEMORY_LIMIT")
    )
    ingest_threads: int = Field(
        default=4, ge=1, validation_alias=_hosted("ingest_threads", "DUCKDB_THREADS")
    )
    ingest_job_timeout_seconds: float = Field(
        default=600,
        gt=0,
        validation_alias=_hosted("ingest_job_timeout_seconds", "INGEST_TIMEOUT_SEC"),
    )
    ingest_inspect_timeout_seconds: float = Field(default=300, gt=0)

    @property
    def ingest_max_bytes(self) -> int:
        """Largest file that is accepted, in bytes."""
        return int(self.ingest_max_mb * 2**20)

    @property
    def ingest_max_unpacked_bytes(self) -> int:
        """Largest text that a packed file may unpack to, in bytes."""
        return int(self.ingest_max_unpacked_mb * 2**20)

    @property
    def workspaces_dir(self) -> Path:
        """Directory of the uploaded workspaces."""
        return self.data_dir / "workspaces"

    @property
    def uploads_dir(self) -> Path:
        """Directory of the files that were uploaded and not used yet."""
        return self.workspaces_dir / "_uploads"

    def workspace_dir(self, workspace_id: str) -> Path:
        """Directory of one workspace.

        Raises:
            ValueError: if ``workspace_id`` is not a workspace id, so no other text can name a path.
        """
        if not is_workspace_id(workspace_id):
            raise ValueError("not a workspace id")
        return self.workspaces_dir / workspace_id

    def analytic_path(self, profile_id: str) -> Path:
        """Published database of a profile: the configured file for the default profile,
        ``analytic.duckdb`` in its own directory for a workspace, and
        ``analytic_<profile>.duckdb`` next to the configured file for every other one."""
        if profile_id == self.profile:
            return self.analytic_db
        if is_workspace_id(profile_id):
            return self.workspace_dir(profile_id) / "analytic.duckdb"
        return self.analytic_db.with_name(f"analytic_{profile_id}.duckdb")

    def profile_path(self, profile_id: str) -> Path:
        """Profile file: in its own directory for a workspace, else in ``profiles_dir``."""
        if is_workspace_id(profile_id):
            return self.workspace_dir(profile_id) / "profile.yaml"
        return self.profiles_dir / f"{profile_id}.yaml"

    def layer_dir(self, layer: str, profile_id: str) -> Path:
        """Parquet files of a layer (``bronze`` or ``silver``) of a flat profile."""
        if is_workspace_id(profile_id):
            return self.workspace_dir(profile_id) / layer
        return self.data_dir / layer / profile_id

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS origins as a list (localhost only by design)."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]
