"""End-to-end tests of the generator on tier T (generate, verify, determinism, defects)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from kpitree.generator import simulate
from kpitree.generator.clock import US_PER_HOUR
from kpitree.generator.fluid import erlang_b
from kpitree.generator.run import RunResult, generate
from kpitree.generator.verify import Report, verify_run

pytestmark = pytest.mark.slow


def _hashes(result: RunResult) -> dict[str, str]:
    tables = {**result.manifest_raw["tables"], **result.manifest_truth["tables"]}
    return {name: info["content_hash"] for name, info in tables.items()}


@pytest.fixture(scope="module")
def run_a(tmp_path_factory: pytest.TempPathFactory) -> tuple[RunResult, Path]:
    out = tmp_path_factory.mktemp("a")
    return generate("T", 1, out=out), out


@pytest.fixture(scope="module")
def run_b(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    return generate("T", 1, out=tmp_path_factory.mktemp("b"))


@pytest.fixture(scope="module")
def run_other_seed(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    return generate("T", 2, out=tmp_path_factory.mktemp("c"))


@pytest.fixture(scope="module")
def report(run_a: tuple[RunResult, Path]) -> Report:
    result, out = run_a
    return verify_run(result.run_id, out)


def test_verify_passes_on_tier_t(report: Report) -> None:
    failed = [f"{c.code}: {c.detail}" for c in report.checks if not c.passed]
    assert not failed, failed
    assert {c.code for c in report.checks} == {f"V{i}" for i in range(1, 12)}


def test_same_seed_gives_identical_content(run_a: tuple[RunResult, Path], run_b: RunResult) -> None:
    assert _hashes(run_a[0]) == _hashes(run_b)
    assert run_a[0].run_id == run_b.run_id


def test_different_seed_changes_content(
    run_a: tuple[RunResult, Path], run_other_seed: RunResult
) -> None:
    a, b = _hashes(run_a[0]), _hashes(run_other_seed)
    assert a["bookings_clean"] != b["bookings_clean"]
    assert a["bookings"] != b["bookings"]


def test_defect_rate_change_leaves_clean_bookings_untouched(
    run_a: tuple[RunResult, Path], tmp_path: Path
) -> None:
    override = tmp_path / "more_defects.yaml"
    override.write_text("defects:\n  rate: 0.06\n", encoding="utf-8")
    other = generate("T", 1, config_path=override, out=tmp_path / "out")
    base = _hashes(run_a[0])
    changed = _hashes(other)
    assert changed["bookings_clean"] == base["bookings_clean"]
    assert changed["bookings"] != base["bookings"]
    assert changed["defects"] != base["defects"]


def test_summary_counts_are_consistent(run_a: tuple[RunResult, Path]) -> None:
    s = run_a[0].summary
    assert s["clean_rows"] == s["completed"] + s["cancelled"] + s["no_show"]
    assert s["raw_rows"] == s["clean_rows"] + s["defect_rows"]
    assert sum(s["defects_by_rule"].values()) == s["defect_rows"]


def test_existing_run_requires_force(run_a: tuple[RunResult, Path]) -> None:
    from kpitree.common.errors import KpiTreeError

    _, out = run_a
    with pytest.raises(KpiTreeError):
        generate("T", 1, out=out)


@given(
    servers=st.floats(min_value=0.5, max_value=400.0),
    offered=st.floats(min_value=0.01, max_value=500.0),
)
def test_erlang_b_is_a_probability_and_monotone(servers: float, offered: float) -> None:
    b = float(erlang_b(np.array([servers]), np.array([offered]))[0])
    more_servers = float(erlang_b(np.array([servers + 1.0]), np.array([offered]))[0])
    more_load = float(erlang_b(np.array([servers]), np.array([offered * 1.1]))[0])
    assert 0.0 <= b <= 1.0
    assert more_servers <= b + 1e-9
    assert more_load >= b - 1e-9


def test_erlang_b_matches_exact_recurrence() -> None:
    def exact(n: int, a: float) -> float:
        b = 1.0
        for k in range(1, n + 1):
            b = a * b / (k + a * b)
        return b

    for n, a in [(1, 0.5), (4, 2.6), (20, 25.0), (100, 110.0), (1000, 1100.0)]:
        got = float(erlang_b(np.array([float(n)]), np.array([a]))[0])
        assert got == pytest.approx(exact(n, a), rel=1e-6)


def test_injected_defects_trip_their_rules_and_clean_rows_trip_none(
    run_a: tuple[RunResult, Path],
) -> None:
    import duckdb

    result, out = run_a
    raw = out / "raw" / result.run_id / "bookings"
    truth = out / "ground_truth" / result.run_id
    con = duckdb.connect()
    con.execute(
        f"CREATE VIEW b AS SELECT * FROM read_parquet('{(raw / '**' / '*.parquet').as_posix()}', "
        "hive_partitioning=false)"
    )
    con.execute(
        f"CREATE VIEW d AS SELECT * FROM read_parquet('{(truth / 'defects.parquet').as_posix()}')"
    )
    checks = {
        "R02": "end_ts <= start_ts",
        "R05": "currency <> 'UAH'",
        "R07": "vehicle_id IS NULL OR start_ts IS NULL OR end_ts IS NULL OR price_total IS NULL",
    }
    for rule, predicate in checks.items():
        tripped_defects = con.execute(
            f"SELECT count(*) FROM b JOIN d USING (extract_seq) WHERE d.rule_code = '{rule}' "
            f"AND ({predicate})"
        ).fetchone()
        total_defects = con.execute("SELECT count(*) FROM d WHERE rule_code = ?", [rule]).fetchone()
        assert tripped_defects is not None and total_defects is not None
        assert tripped_defects[0] == total_defects[0] > 0, rule
        clean_trips = con.execute(
            f"SELECT count(*) FROM b WHERE extract_seq NOT IN (SELECT extract_seq FROM d) "
            f"AND ({predicate})"
        ).fetchone()
        assert clean_trips is not None and clean_trips[0] == 0, rule
    duplicates = con.execute(
        """SELECT count(*) FROM d JOIN b USING (extract_seq) WHERE d.rule_code = 'R01'
           AND EXISTS (SELECT 1 FROM b o WHERE o.booking_id = b.booking_id
                       AND o.extract_seq < b.extract_seq)"""
    ).fetchone()
    expected = con.execute("SELECT count(*) FROM d WHERE rule_code = 'R01'").fetchone()
    assert duplicates is not None and expected is not None
    assert duplicates[0] == expected[0] > 0


def test_no_booking_starts_before_its_vehicle_is_in_the_fleet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fleet events take effect at 00:01, so a pickup at 00:00 of that day comes too early. One
    row of tier L did; events at noon make the case frequent enough for tier T."""
    monkeypatch.setattr(simulate, "EVENT_OFFSET_US", 12 * US_PER_HOUR)
    result = generate("T", 1, out=tmp_path)
    v5 = next(c for c in verify_run(result.run_id, tmp_path).checks if c.code == "V5")
    assert v5.passed, v5.detail
