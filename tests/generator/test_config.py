"""Config loading: defaults validate, unknown keys fail, provenance is recorded."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kpitree.common.errors import ConfigError
from kpitree.generator.config import load_config


@pytest.mark.parametrize("tier", ["T", "S", "M", "L"])
def test_all_tiers_validate(tier: str) -> None:
    cfg = load_config(tier)  # type: ignore[arg-type]
    assert cfg.tier == tier
    assert len(cfg.sha256) == 64


def test_branch_counts_match_spec() -> None:
    assert sum(load_config("S").branch_counts.values()) == 9
    assert sum(load_config("M").branch_counts.values()) == 25
    assert sum(load_config("L").branch_counts.values()) == 60
    assert sum(load_config("T").branch_counts.values()) == 3


def test_unknown_key_is_an_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("model:\n  dispersion: 8\n  nonsense: 1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config("T", bad)


def test_user_override_changes_hash(tmp_path: Path) -> None:
    override = tmp_path / "o.yaml"
    override.write_text("model:\n  dispersion: 5.0\n", encoding="utf-8")
    assert load_config("T").sha256 != load_config("T", override).sha256


def test_all_calibration_groups_are_assumed_by_default() -> None:
    prov = load_config("T").calibration.provenance()
    assert {p["source"] for p in prov.values()} == {"assumed"}


def test_indexes_are_normalised() -> None:
    cal = load_config("T").calibration
    assert np.isclose(cal.season_index().mean(), 1.0)
    assert np.isclose(cal.weekday_index().mean(), 1.0)
    assert np.isclose(cal.hourly_probs().sum(), 1.0)


def test_calibration_file_replaces_group(tmp_path: Path) -> None:
    cal = tmp_path / "calibration.json"
    cal.write_text(
        '{"lead_time": {"source": "real", "dataset": "hotel", "rows_used": 10, '
        '"date": "2026-12-22", "median_days": 20.0, "sigma": 1.2}}',
        encoding="utf-8",
    )
    cfg = load_config("T", calibration_path=cal)
    assert cfg.calibration.lead_time.source == "real"
    assert cfg.calibration.lead_time.median_days == 20.0
    assert cfg.calibration.seasonality.source == "assumed"


def test_invalid_class_share_sum_fails(tmp_path: Path) -> None:
    override = tmp_path / "o.yaml"
    override.write_text(
        "domain:\n  classes:\n    - {class_id: ECON, name: E, initial_price: 1, elasticity: -1, "
        "fleet_share: 0.5, dpu_per_day: 1, target_margin: 0.1}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config("T", override)
