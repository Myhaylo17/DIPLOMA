"""Helpers shared by test packages (imported as ``_support``; tests/ is on sys.path)."""

from __future__ import annotations

from pathlib import Path

from kpitree.common.settings import Settings


def make_settings(root: Path) -> Settings:
    """Settings that keep every file of a test under ``root``."""
    return Settings(
        data_dir=root,
        analytic_db=root / "gold" / "analytic.duckdb",
        app_state_db=root / "app_state" / "app_state.sqlite",
        duckdb_temp_dir=root / "tmp",
        duckdb_memory_limit="1GB",
        duckdb_threads=2,
    )


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "metrics" / "registry.yaml"
PROFILES = ROOT / "profiles"
FLAT_CSV = ROOT / "tests" / "fixtures" / "flat_bookings.csv"
FLAT_PROFILE = "hotel_bookings"
