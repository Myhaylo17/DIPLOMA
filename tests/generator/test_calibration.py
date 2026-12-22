"""Calibration reads local files only; these tests use small synthetic stand-ins."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from kpitree.common.errors import ConfigError
from kpitree.generator.calibration import calibrate

pytestmark = pytest.mark.slow


def _trips(path: Path, rows: int = 4_000) -> None:
    rng = np.random.default_rng(0)
    start = np.datetime64("2022-01-01T00:00:00") + rng.integers(0, 365 * 24 * 3600, rows).astype(
        "timedelta64[s]"
    )
    pq.write_table(pa.table({"starttime": pa.array(start, type=pa.timestamp("s"))}), path)


def _hotel(path: Path, rows: int = 3_000) -> None:
    rng = np.random.default_rng(1)
    lead = rng.lognormal(3.0, 1.0, rows).astype(int)
    cancelled = (rng.random(rows) < 1 / (1 + np.exp(-(-1.5 + 0.5 * np.log1p(lead))))).astype(int)
    months = rng.choice(
        ["January", "February", "March", "April", "May", "June", "July", "August", "September",
         "October", "November", "December"],
        rows,
    )  # fmt: skip
    lines = ["lead_time,is_canceled,arrival_date_month"] + [
        f"{a},{b},{c}" for a, b, c in zip(lead, cancelled, months, strict=True)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_calibrate_records_real_provenance(tmp_path: Path) -> None:
    munich, hotel, out = tmp_path / "trips.parquet", tmp_path / "hotel.csv", tmp_path / "c.json"
    _trips(munich)
    _hotel(hotel)
    written = calibrate(munich=munich, hotel=hotel, cornell=None, out=out)
    assert set(written) >= {"hourly_pickup", "weekday", "seasonality", "lead_time", "cancellation"}
    assert set(written.values()) == {"real"}
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["seasonality"]["value"]) == 12
    assert sum(data["seasonality"]["value"]) == pytest.approx(12.0, abs=1e-2)
    assert data["lead_time"]["dataset"] == "hotel.csv"


def test_calibrate_rejects_missing_and_malformed_files(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        calibrate(munich=tmp_path / "missing.parquet", hotel=None, cornell=None, out=tmp_path / "o")
    bad = tmp_path / "bad.parquet"
    bad.write_bytes(b"not parquet")
    with pytest.raises(ConfigError):
        calibrate(munich=bad, hotel=None, cornell=None, out=tmp_path / "o")
    with pytest.raises(ConfigError):
        calibrate(munich=None, hotel=None, cornell=None, out=tmp_path / "o")
