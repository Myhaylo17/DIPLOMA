"""Golden hashes, ordered reference rule checkers and seed-wise invariants for tier T."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from kpitree.common.hashing import ContentHasher
from kpitree.contracts import schemas
from kpitree.generator.arrow_utils import decimal_from_int, int_from_decimal
from kpitree.generator.config import load_config
from kpitree.generator.fluid import Model, expected_gold_table, solve_model
from kpitree.generator.run import RunResult, generate
from kpitree.generator.verify import verify_run

pytestmark = pytest.mark.slow

# Content hashes of tier T, seed 1 (see ``ContentHasher``). They change whenever the generator
# logic, the configuration or the contracts change; update them deliberately in that case.
GOLDEN_NUMPY = "2.5"
GOLDEN = {
    "bookings": "28774399d038606500e43f7822c0df5d437b3133d5334809d25ea81568eb6ae7",
    "bookings_clean": "abc542807eef0547fb64f33d96e6a0edba6899b068991d317dd966c436e33b62",
    "defects": "6a6ea783d86ca9c8aad4eab3e4b9f2c8642260c8ab7455d84a7284d1a4d1914e",
    "expected_gold": "17588f8ee2e166bb2dbe833a4cfb08c0367b59adc373eb2d8f370d3d3ed50c9f",
    "fleet_versions_true": "5b07d8ba8a118ec229d14a4c41c71825c60d2eb6c1ff00262740202e58cd89a5",
    "tariff_versions_true": "748a027160b2629754c02b83774d8cddfbe2ebf190efa404c5aba37f12ef63ed",
}

# First rule that fires wins, in the order the DQ gate applies them (see the generator spec).
FIRST_RULE_SQL = """
WITH b AS (
  SELECT r.*, d.rule_code AS injected,
         (SELECT min(valid_from) FROM tariffs t
           WHERE t.class_id = r.class_id AND t.branch_id = r.branch_id) AS first_tariff
  FROM raw r LEFT JOIN defects d USING (extract_seq)
)
SELECT extract_seq, injected,
  CASE
    WHEN vehicle_id IS NULL OR start_ts IS NULL OR end_ts IS NULL OR price_total IS NULL THEN 'R07'
    WHEN price_total < 0 THEN 'R10'
    WHEN end_ts <= start_ts THEN 'R02'
    WHEN currency <> 'UAH' THEN 'R05'
    WHEN CAST(timezone('Europe/Kyiv', booking_ts) AS DATE) < first_tariff THEN 'R04'
    WHEN NOT EXISTS (SELECT 1 FROM fleet f WHERE f.vehicle_id = b.vehicle_id
                       AND f.valid_from <= b.start_ts AND b.start_ts < f.valid_to) THEN 'R06'
    WHEN EXISTS (SELECT 1 FROM raw o WHERE o.booking_id = b.booking_id
                   AND o.extract_seq < b.extract_seq) THEN 'R01'
    WHEN status = 'completed' AND EXISTS (
           SELECT 1 FROM raw o WHERE o.vehicle_id = b.vehicle_id AND o.status = 'completed'
             AND o.booking_id <> b.booking_id AND o.booking_ts < b.booking_ts
             AND o.start_ts < b.end_ts AND o.end_ts > b.start_ts
             AND o.end_ts > o.start_ts) THEN 'R03'
  END AS fired
FROM b
"""


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> tuple[RunResult, Path]:
    out = tmp_path_factory.mktemp("golden")
    return generate("T", 1, out=out), out


def test_golden_content_hashes(run: tuple[RunResult, Path]) -> None:
    if not np.__version__.startswith(GOLDEN_NUMPY):
        pytest.skip(f"golden hashes were recorded with numpy {GOLDEN_NUMPY}.x")
    result, _ = run
    tables = {**result.manifest_raw["tables"], **result.manifest_truth["tables"]}
    got = {name: tables[name]["content_hash"] for name in GOLDEN}
    assert got == GOLDEN


def _with_noise(model: Model, rng: np.random.Generator) -> Model:
    """The same model on another machine: every float is off by a few units in the last place."""

    def noisy(part: object) -> dict[str, np.ndarray]:
        arrays = {k: v for k, v in vars(part).items() if isinstance(v, np.ndarray)}
        ulps = {k: rng.integers(-8, 9, v.shape) for k, v in arrays.items()}
        return {k: v + ulps[k] * np.spacing(v) for k, v in arrays.items()}

    return replace(
        model,
        vol=replace(model.vol, **noisy(model.vol)),
        cash=replace(model.cash, **noisy(model.cash)),
    )


def test_expected_gold_does_not_depend_on_the_last_bits_of_a_float() -> None:
    """Another CPU or math library must not change the content hash (ADR-0006)."""

    def digest(model: Model) -> str:
        hasher = ContentHasher(schemas.EXPECTED_GOLD.schema)
        hasher.update(expected_gold_table(model))
        return hasher.hexdigest()

    model = solve_model(load_config("T"), 1)
    rng = np.random.default_rng(0)
    other = _with_noise(model, rng)
    assert not np.array_equal(other.vol.rented, model.vol.rented)
    assert {digest(_with_noise(model, rng)) for _ in range(5)} == {digest(model)}


def test_every_defect_row_fires_exactly_its_rule_first_and_clean_rows_fire_none(
    run: tuple[RunResult, Path],
) -> None:
    result, out = run
    raw, truth = out / "raw" / result.run_id, out / "ground_truth" / result.run_id
    con = duckdb.connect()
    for name, path in {
        "raw": raw / "bookings" / "**" / "*.parquet",
        "tariffs": truth / "tariff_versions_true.parquet",
        "fleet": truth / "fleet_versions_true.parquet",
        "defects": truth / "defects.parquet",
    }.items():
        extra = ", hive_partitioning=false" if name == "raw" else ""
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path.as_posix()}'{extra})")
    rows = con.execute(FIRST_RULE_SQL).fetchall()
    wrong = [(seq, injected, fired) for seq, injected, fired in rows if injected != fired]
    assert not wrong, wrong[:5]
    assert {injected for _, injected, _ in rows if injected} == set(schemas.RULE_CODES)


@settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(seed=st.integers(min_value=1, max_value=10_000))
def test_structural_checks_hold_for_any_seed(
    seed: int, tmp_path_factory: pytest.TempPathFactory
) -> None:
    out = tmp_path_factory.mktemp("prop")
    result = generate("T", seed, out=out)
    report = verify_run(result.run_id, out)
    structural = {"V1", "V2", "V3", "V4", "V5", "V6", "V8", "V10", "V11"}
    failed = [
        f"{c.code}: {c.detail}" for c in report.checks if c.code in structural and not c.passed
    ]
    assert not failed, failed


def test_money_round_trips_through_decimal128() -> None:
    cents = np.array([0, 1, 99, 100, 12_345_678, -250], dtype=np.int64)
    arr = decimal_from_int(cents, schemas.MONEY)
    assert arr.type == pa.decimal128(12, 2)
    assert arr.to_pylist() == [Decimal(int(c)).scaleb(-2) for c in cents]
    assert int_from_decimal(arr).tolist() == cents.tolist()


def test_integer_cents_rounding_is_half_up() -> None:
    # price = round_half_up(tariff x days x (100 - promo) / 100), as in simulate.py
    tariff, days, promo = np.int64(1_005), np.int64(1), np.int64(50)
    assert int((tariff * days * (100 - promo) + 50) // 100) == 503
