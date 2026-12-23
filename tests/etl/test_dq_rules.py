"""Contract tests for DQ rules R01-R09: one passing and one failing example each (KB §7.1)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from kpitree.common.db import BUSINESS_TZ
from kpitree.common.sql import statement
from kpitree.contracts import pipeline as pc
from kpitree.contracts.schemas import FLEET_VERSIONS_TRUE, TARIFF_VERSIONS_TRUE
from kpitree.quality import gate

OPEN_DATE = date(9999, 12, 31)
OPEN_TS = datetime(9999, 12, 31, tzinfo=UTC)


def ts(day: int, hour: int = 9, month: int = 1) -> datetime:
    return datetime(2024, month, day, hour, tzinfo=UTC)


def booking(seq: int, **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "extract_seq": seq,
        "extract_ts": ts(20, 22),
        "booking_id": seq,
        "vehicle_id": 10,
        "class_id": "ECON",
        "branch_id": "B1",
        "booking_ts": ts(10, 10),
        "start_ts": ts(15),
        "end_ts": ts(18),
        "status": "completed",
        "cancelled_ts": None,
        "price_total": Decimal("3300.00"),
        "currency": "UAH",
        "_batch_id": "B0001",
        "_ingested_at": ts(21),
        "_source_file": "raw/x/bookings.parquet",
        "_row_hash": f"h{seq}",
    }
    row.update(over)
    return row


def load(con: duckdb.DuckDBPyConnection, rows: list[dict[str, Any]]) -> None:
    spec = pc.BRONZE_BY_SOURCE["bookings"]
    table = pa.Table.from_pylist(rows, schema=spec.schema)
    con.register("bronze_bookings", table)
    tariffs = pa.Table.from_pylist(
        [
            {
                "class_id": "ECON",
                "branch_id": "B1",
                "version": 1,
                "price_per_day": Decimal("1100.00"),
                "valid_from": date(2024, 1, 1),
                "valid_to": OPEN_DATE,
                "is_current": True,
            }
        ],
        schema=TARIFF_VERSIONS_TRUE.schema,
    )
    con.register("dim_tariffs", tariffs)
    fleet = pa.Table.from_pylist(
        [
            {
                "vehicle_id": 10,
                "version": 1,
                "class_id": "ECON",
                "branch_id": "B1",
                "added_on": date(2024, 1, 1),
                "removed_on": None,
                "valid_from": datetime(2023, 12, 31, 22, 1, tzinfo=UTC),
                "valid_to": OPEN_TS,
                "is_current": True,
            }
        ],
        schema=FLEET_VERSIONS_TRUE.schema,
    )
    con.register("dim_fleet", fleet)


def hits(con: duckdb.DuckDBPyConnection, rows: list[dict[str, Any]]) -> dict[int, str]:
    load(con, rows)
    gate.apply_error_rules(con, currency="UAH")
    return dict(con.execute("SELECT extract_seq, rule_code FROM dq_hits").fetchall())


CASES: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]], dict[int, str]]] = {
    # rule: (passing rows, failing rows, expected hits of the failing rows)
    "R01": (
        [booking(1), booking(2, vehicle_id=10, start_ts=ts(19), end_ts=ts(20))],
        [booking(1), booking(2, booking_id=1)],
        {2: "R01"},
    ),
    "R02": ([booking(1)], [booking(1, end_ts=ts(15))], {1: "R02"}),
    "R03": (
        # back-to-back rentals touch but do not overlap; a cancelled row occupies nothing
        [
            booking(1),
            booking(2, start_ts=ts(18), end_ts=ts(19), booking_ts=ts(11)),
            booking(3, status="cancelled", cancelled_ts=ts(12), booking_ts=ts(11)),
        ],
        [
            booking(1),
            booking(2, start_ts=ts(17), end_ts=ts(19), booking_ts=ts(11)),
            # tie on booking_ts: the higher booking_id is rejected
            booking(3, start_ts=ts(25), end_ts=ts(27)),
            booking(4, start_ts=ts(26), end_ts=ts(28)),
        ],
        {2: "R03", 4: "R03"},
    ),
    "R04": (
        [booking(1, booking_ts=datetime(2023, 12, 31, 22, 0, tzinfo=UTC))],  # 00:00 Kyiv, Jan 1
        [booking(1, booking_ts=datetime(2023, 12, 31, 21, 59, tzinfo=UTC))],  # still Dec 31
        {1: "R04"},
    ),
    "R05": ([booking(1)], [booking(1, currency="USD")], {1: "R05"}),
    "R06": (
        [booking(1, start_ts=datetime(2023, 12, 31, 22, 1, tzinfo=UTC))],
        [booking(1, vehicle_id=99), booking(2, start_ts=datetime(2023, 12, 31, 22, 0, tzinfo=UTC))],
        {1: "R06", 2: "R06"},
    ),
    "R07": (
        [booking(1)],
        [booking(1, price_total=None), booking(2, vehicle_id=None)],
        {1: "R07", 2: "R07"},
    ),
    "R10": (
        # A free rental is possible; an amount below zero is not. Cancelled rows are checked too.
        [booking(1, price_total=Decimal("0.00"))],
        [
            booking(1, price_total=Decimal("-0.01")),
            booking(2, price_total=Decimal("-9000000.00"), status="cancelled"),
        ],
        {1: "R10", 2: "R10"},
    ),
}


@pytest.mark.parametrize("rule", sorted(CASES))
def test_error_rule_passes_clean_rows(rule: str, con: duckdb.DuckDBPyConnection) -> None:
    ok_rows, _, _ = CASES[rule]
    assert hits(con, ok_rows) == {}


@pytest.mark.parametrize("rule", sorted(CASES))
def test_error_rule_rejects_its_defect(rule: str, con: duckdb.DuckDBPyConnection) -> None:
    _, bad_rows, expected = CASES[rule]
    assert hits(con, bad_rows) == expected


def test_first_failing_rule_wins_and_hides_the_row_from_later_rules(
    con: duckdb.DuckDBPyConnection,
) -> None:
    # Row 2 overlaps row 1 and has a bad currency: R05 runs before R03, so it is rejected for
    # the currency and row 1 (booked later) is not blamed for the overlap.
    rows = [
        booking(1, booking_ts=ts(12)),
        booking(2, start_ts=ts(16), end_ts=ts(17), booking_ts=ts(11), currency="EUR"),
    ]
    assert hits(con, rows) == {2: "R05"}


DEFECTS: dict[str, dict[str, Any]] = {
    "R02": {"end_ts": ts(14)},
    "R04": {"booking_ts": ts(1, month=1) - timedelta(days=30)},
    "R05": {"currency": "USD"},
    "R06": {"vehicle_id": 99},
    "R07": {"price_total": None},
    "R10": {"price_total": Decimal("-3300.00")},
}


@pytest.mark.parametrize("rule", sorted(DEFECTS))
def test_a_corrected_resend_replaces_its_defective_copy(
    rule: str, con: duckdb.DuckDBPyConnection
) -> None:
    # Audit H5: the correction was rejected as a duplicate of the row it corrects.
    rows = [booking(1, **DEFECTS[rule]), booking(2, booking_id=1), booking(3, booking_id=1)]
    # Of the two valid copies the first one is kept.
    assert hits(con, rows) == {1: rule, 3: "R01"}


@pytest.mark.parametrize("rule", sorted(DEFECTS))
def test_a_defective_resend_does_not_replace_a_valid_booking(
    rule: str, con: duckdb.DuckDBPyConnection
) -> None:
    rows = [booking(1), booking(2, booking_id=1, **DEFECTS[rule])]
    assert hits(con, rows) == {2: rule}


def test_r03_ignores_rows_rejected_earlier(con: duckdb.DuckDBPyConnection) -> None:
    # An earlier-booked overlapping row with a null price is R07 and must not make row 1 R03.
    rows = [booking(1, booking_ts=ts(12)), booking(2, booking_ts=ts(11), price_total=None)]
    assert hits(con, rows) == {2: "R07"}


def _r08(con: duckdb.DuckDBPyConnection, rows: list[dict[str, Any]]) -> set[int]:
    load(con, rows)
    gate.apply_error_rules(con, currency="UAH")
    con.execute(statement("kpitree.etl", "silver.sql", "accepted"), {"tz": BUSINESS_TZ})
    params = gate.r08_params(Decimal("0.15"), Decimal("0"), Decimal("0.01"))
    out = con.execute(f"SELECT extract_seq FROM ({gate.warning_sql()})", params).fetchall()
    return {r[0] for r in out}


def test_r08_passes_prices_inside_the_promotion_band(con: duckdb.DuckDBPyConnection) -> None:
    # 3 days x 1100: full price, the maximum 15% promotion, and rounding within 0.01
    rows = [
        booking(1),
        booking(2, vehicle_id=11, price_total=Decimal("2805.00")),
        booking(3, vehicle_id=12, price_total=Decimal("2804.99")),
    ]
    load(con, rows)
    _add_vehicles(con, [11, 12])
    assert _r08_loaded(con) == set()


def test_r08_flags_discounts_beyond_the_band_and_surcharges(
    con: duckdb.DuckDBPyConnection,
) -> None:
    rows = [
        booking(1, price_total=Decimal("2804.98")),
        booking(2, vehicle_id=11, price_total=Decimal("3300.02")),
        booking(3, vehicle_id=12, price_total=Decimal("1650.00")),
    ]
    load(con, rows)
    _add_vehicles(con, [11, 12])
    assert _r08_loaded(con) == {1, 2, 3}


def _add_vehicles(con: duckdb.DuckDBPyConnection, ids: list[int]) -> None:
    fleet = con.sql("SELECT * FROM dim_fleet").to_arrow_table().to_pylist()
    base = fleet[0]
    rows = fleet + [{**base, "vehicle_id": v} for v in ids]
    con.unregister("dim_fleet")
    con.register("dim_fleet", pa.Table.from_pylist(rows, schema=FLEET_VERSIONS_TRUE.schema))


def _r08_loaded(con: duckdb.DuckDBPyConnection) -> set[int]:
    gate.apply_error_rules(con, currency="UAH")
    con.execute(statement("kpitree.etl", "silver.sql", "accepted"), {"tz": BUSINESS_TZ})
    params = gate.r08_params(Decimal("0.15"), Decimal("0"), Decimal("0.01"))
    out = con.execute(f"SELECT extract_seq FROM ({gate.warning_sql()})", params).fetchall()
    return {r[0] for r in out}


def test_r08_billing_days_round_across_dst(con: duckdb.DuckDBPyConnection) -> None:
    # 2024-03-31 is 23 h long in Kyiv: a 3-day rental over it lasts 71 h and bills 3 days.
    start = datetime(2024, 3, 29, 8, tzinfo=UTC)
    end = datetime(2024, 4, 1, 7, tzinfo=UTC)
    assert _r08(con, [booking(1, start_ts=start, end_ts=end, booking_ts=ts(10))]) == set()


def _alerts(con: duckdb.DuckDBPyConnection, profits: list[str]) -> list[tuple[Any, ...]]:
    spec = pc.GOLD_KPI_AGG
    rows = []
    for i, profit in enumerate(profits):
        rows.append(
            {
                "period": date(2024, i + 1, 1),
                "class_id": "PREM",
                "branch_id": "B1",
                "fleet_count": 1.0,
                "available_days": 30.0,
                "rented_days": 25.0,
                "bookings_count": 5,
                "cancelled_count": 1,
                "revenue": Decimal("1000.00"),
                "variable_costs": Decimal("100.00"),
                "fixed_costs": Decimal("100.00"),
                "profit": Decimal(profit),
            }
        )
    con.register("gold_kpi_agg", pa.Table.from_pylist(rows, schema=spec.schema))
    con.execute(statement("kpitree.etl", "gold.sql", "dq_alerts"))
    return con.execute("SELECT period, rule_code, severity, margin FROM dq_alerts").fetchall()


def test_r09_does_not_alert_on_zero_or_positive_profit(con: duckdb.DuckDBPyConnection) -> None:
    assert _alerts(con, ["0.00", "800.00"]) == []


def test_r09_alerts_on_negative_segment_margin(con: duckdb.DuckDBPyConnection) -> None:
    assert _alerts(con, ["800.00", "-250.00"]) == [(date(2024, 2, 1), "R09", "alert", -0.25)]


def _replace(
    con: duckdb.DuckDBPyConnection, name: str, rows: list[dict[str, Any]], schema: pa.Schema
) -> None:
    con.unregister(name)
    con.register(name, pa.Table.from_pylist(rows, schema=schema))


def _fleet_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "vehicle_id": 10,
        "version": 1,
        "class_id": "ECON",
        "branch_id": "B1",
        "added_on": date(2024, 1, 1),
        "removed_on": None,
        "valid_from": datetime(2023, 12, 31, 22, 1, tzinfo=UTC),
        "valid_to": OPEN_TS,
        "is_current": True,
    }
    row.update(over)
    return row


def test_r06_rejects_a_completed_rental_that_outlives_its_fleet_version(
    con: duckdb.DuckDBPyConnection,
) -> None:
    load(con, [booking(1), booking(2, status="cancelled", cancelled_ts=ts(12))])
    removed = datetime(2024, 1, 17, tzinfo=UTC)  # removed while rental 1 (15th-18th) is out
    _replace(
        con,
        "dim_fleet",
        [_fleet_row(valid_to=removed, removed_on=date(2024, 1, 17), is_current=False)],
        FLEET_VERSIONS_TRUE.schema,
    )
    gate.apply_error_rules(con, currency="UAH")
    got = con.execute("SELECT extract_seq, rule_code, reason FROM dq_hits").fetchall()
    # the cancelled row occupies nothing, so the pickup time inside the fleet is enough
    assert [(r[0], r[1]) for r in got] == [(1, "R06")]
    assert "leaves its fleet version" in got[0][2]


def test_r06_rejects_a_completed_rental_booked_outside_the_vehicle_segment(
    con: duckdb.DuckDBPyConnection,
) -> None:
    rows = [
        booking(1, branch_id="B2"),
        booking(2, branch_id="B2", status="no_show", start_ts=ts(25), end_ts=ts(26)),
    ]
    load(con, rows)
    tariffs = con.sql("SELECT * FROM dim_tariffs").to_arrow_table().to_pylist()
    _replace(
        con,
        "dim_tariffs",
        [*tariffs, {**tariffs[0], "branch_id": "B2"}],
        TARIFF_VERSIONS_TRUE.schema,
    )
    gate.apply_error_rules(con, currency="UAH")
    assert dict(con.execute("SELECT extract_seq, rule_code FROM dq_hits").fetchall()) == {1: "R06"}


def test_r04_pit_join_uses_valid_to_as_exclusive_end(con: duckdb.DuckDBPyConnection) -> None:
    # Versions [Jan 1, Jan 12) at 1100 and [Jan 12, open) at 1200; booked on Jan 12 local.
    booked = datetime(2024, 1, 11, 22, tzinfo=UTC)  # 2024-01-12 00:00 Kyiv
    load(
        con,
        [
            booking(1, booking_ts=booked),
            booking(
                2,
                vehicle_id=10,
                booking_ts=booked - timedelta(minutes=1),
                start_ts=ts(25),
                end_ts=ts(26),
            ),
        ],
    )
    v1 = {
        "class_id": "ECON",
        "branch_id": "B1",
        "version": 1,
        "price_per_day": Decimal("1100.00"),
        "valid_from": date(2024, 1, 1),
        "valid_to": date(2024, 1, 12),
        "is_current": False,
    }
    v2 = {
        **v1,
        "version": 2,
        "price_per_day": Decimal("1200.00"),
        "valid_from": date(2024, 1, 12),
        "valid_to": OPEN_DATE,
        "is_current": True,
    }
    _replace(con, "dim_tariffs", [v1, v2], TARIFF_VERSIONS_TRUE.schema)
    gate.apply_error_rules(con, currency="UAH")
    con.execute(statement("kpitree.etl", "silver.sql", "accepted"), {"tz": BUSINESS_TZ})
    got = con.execute(
        "SELECT extract_seq, tariff_version, tariff_price_per_day FROM dq_accepted ORDER BY 1"
    ).fetchall()
    assert got == [(1, 2, Decimal("1200.00")), (2, 1, Decimal("1100.00"))]
