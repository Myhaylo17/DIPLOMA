"""Directory layout of one generated run inside the data directory."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from kpitree.common.errors import ConfigError

RUN_ID_RE = re.compile(r"^(?P<tier>[TSML])-(?P<seed>\d+)-(?P<cfg>[0-9a-f]{8})$")


@dataclass(frozen=True)
class RunPaths:
    """Paths of one run.

    Attributes:
        run_id: ``{tier}-{seed}-{config_sha256[:8]}``.
        data_dir: Root data directory.
        analytic_db: Live gold database (published atomically).
    """

    run_id: str
    data_dir: Path
    analytic_db: Path

    @property
    def tier(self) -> str:
        """Tier letter of the run."""
        match = RUN_ID_RE.match(self.run_id)
        if match is None:  # pragma: no cover - validated in resolve_run
            raise ConfigError("malformed run id", run_id=self.run_id)
        return match["tier"]

    @property
    def raw(self) -> Path:
        """Raw extracts written by the generator."""
        return self.data_dir / "raw" / self.run_id

    @property
    def truth(self) -> Path:
        """Ground-truth bundle (read only by ``verify``, never by the pipeline)."""
        return self.data_dir / "ground_truth" / self.run_id

    @property
    def bronze(self) -> Path:
        """Append-only bronze layer."""
        return self.data_dir / "bronze" / self.run_id

    @property
    def silver(self) -> Path:
        """Silver layer and DQ outputs (rebuilt on every run)."""
        return self.data_dir / "silver" / self.run_id

    @property
    def next_db(self) -> Path:
        """Database being built; replaces ``analytic_db`` after validation."""
        return self.analytic_db.with_name(self.analytic_db.stem + ".next.duckdb")


def resolve_run(
    data_dir: Path,
    analytic_db: Path,
    *,
    run_id: str | None = None,
    tier: str | None = None,
    seed: int | None = None,
) -> RunPaths:
    """Find the run by id, or by tier and seed (the only raw run with that prefix).

    Raises:
        ConfigError: if the run does not exist or the tier and seed match several runs.
    """
    if run_id is None:
        if tier is None or seed is None:
            raise ConfigError("give either run_id or tier and seed")
        candidates = sorted(
            p.name
            for p in (data_dir / "raw").glob(f"{tier}-{seed}-*")
            if p.is_dir() and RUN_ID_RE.match(p.name)
        )
        if len(candidates) != 1:
            raise ConfigError(
                "expected exactly one raw run for tier and seed",
                tier=tier,
                seed=seed,
                found=candidates,
            )
        run_id = candidates[0]
    if RUN_ID_RE.match(run_id) is None:
        raise ConfigError("malformed run id", run_id=run_id)
    paths = RunPaths(run_id, data_dir, analytic_db)
    if not (paths.raw / "manifest.json").is_file():
        raise ConfigError("raw run not found (run `make data` first)", path=str(paths.raw))
    return paths
