"""SCD2 derivation from snapshots/events and proration by local day (unit + property tests)."""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import duckdb
import pyarrow as pa
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from kpitree.common.db import BUSINESS_TZ
from kpitree.common.sql import statement
from kpitree.contracts import pipeline as pc
from kpitree.contracts import schemas

D0 = date(2024, 1, 1)


def _con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    return con


def _snapshots(prices: list[tuple[str, list[int]]]) -> pa.Table:
    rows = []
    for seg, cents in prices:
        cls, br = seg.split("/")
        for i, c in enumerate(cents):
            rows.append(
                {
                    "snapshot_date": D0 + timedelta(days=i),
                    "class_id": cls,
                    "branch_id": br,
                    "price_per_day": Decimal(c) / 100,
                    "currency": "UAH",
                }
            )
    return pa.Table.from_pylist(rows, schema=schemas.TARIFF_SNAPSHOTS.schema)


def _tariffs(con: duckdb.DuckDBPyConnection, prices: list[tuple[str, list[int]]]) -> list[Any]:
    con.register("bronze_tariff_snapshots", _snapshots(prices))
    con.execute(statement("kpitree.etl", "scd2.sql", "dim_tariffs"))
    return con.execute(
        "SELECT class_id, branch_id, version, price_per_day, valid_from, valid_to, is_current "
        "FROM dim_tariffs ORDER BY ALL"
    ).fetchall()


def test_snapshot_changes_become_versions_and_a_revert_is_a_new_version() -> None:
    got = _tariffs(_con(), [("SUV/A1", [100, 100, 120, 120, 100])])
    assert got == [
        ("SUV", "A1", 1, Decimal("1.00"), D0, date(2024, 1, 3), False),
        ("SUV", "A1", 2, Decimal("1.20"), date(2024, 1, 3), date(2024, 1, 5), False),
        ("SUV", "A1", 3, Decimal("1.00"), date(2024, 1, 5), date(9999, 12, 31), True),
    ]


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    series=st.lists(
        st.lists(st.sampled_from([900, 1000, 1100]), min_size=1, max_size=40),
        min_size=1,
        max_size=4,
    )
)
def test_scd2_versions_are_contiguous_and_reproduce_every_snapshot(
    series: list[list[int]],
) -> None:
    con = _con()
    prices = [(f"C{i}/B", s) for i, s in enumerate(series)]
    _tariffs(con, prices)
    con.register("dim_cost_rules", pa.Table.from_pylist([], schema=pc.DIM_COST_RULES.schema))
    sql = statement("kpitree.etl", "scd2.sql", "scd2_violations")
    violations = con.execute(f"SELECT * FROM ({sql}) WHERE n > 0").fetchall()
    assert violations == []
    # PIT lookup on every snapshot day returns the snapshot's price
    wrong = con.execute(
        """
        SELECT count(*) FROM bronze_tariff_snapshots s
        LEFT JOIN dim_tariffs t ON t.class_id = s.class_id AND t.branch_id = s.branch_id
         AND s.snapshot_date >= t.valid_from AND s.snapshot_date < t.valid_to
        WHERE t.price_per_day IS DISTINCT FROM s.price_per_day
        """
    ).fetchone()
    assert wrong == (0,)
    changes = sum(1 + sum(a != b for a, b in itertools.pairwise(s)) for s in series)
    assert con.execute("SELECT count(*) FROM dim_tariffs").fetchone() == (changes,)


def _event(eid: int, vid: int, ts: datetime, kind: str, cls: str, br: str) -> dict[str, Any]:
    return {
        "event_id": eid,
        "vehicle_id": vid,
        "event_ts": ts,
        "event_type": kind,
        "class_id": cls,
        "branch_id": br,
    }


def test_fleet_events_fold_into_versions_with_local_added_and_removed_dates() -> None:
    con = _con()
    t1 = datetime(2023, 12, 31, 22, 1, tzinfo=UTC)  # 2024-01-01 00:01 Kyiv
    t2 = datetime(2024, 3, 9, 22, 1, tzinfo=UTC)
    t3 = datetime(2024, 6, 30, 21, 1, tzinfo=UTC)  # 2024-07-01 00:01 Kyiv (summer time)
    events = [
        _event(1, 7, t1, "added", "ECON", "A1"),
        _event(2, 7, t2, "transferred", "ECON", "C1"),
        _event(3, 7, t3, "removed", "ECON", "C1"),
        _event(4, 8, t1, "added", "SUV", "A1"),
    ]
    con.register(
        "bronze_fleet_events", pa.Table.from_pylist(events, schema=schemas.FLEET_EVENTS.schema)
    )
    con.execute(statement("kpitree.etl", "scd2.sql", "dim_fleet"), {"tz": BUSINESS_TZ})
    got = con.execute(
        "SELECT vehicle_id, version, branch_id, added_on, removed_on, valid_from, valid_to, "
        "is_current FROM dim_fleet ORDER BY vehicle_id, version"
    ).fetchall()
    open_end = datetime(9999, 12, 31, tzinfo=UTC)
    assert [(*tuple(r[:5]), r[7]) for r in got] == [
        (7, 1, "A1", date(2024, 1, 1), date(2024, 7, 1), False),
        (7, 2, "C1", date(2024, 1, 1), date(2024, 7, 1), False),
        (8, 1, "A1", date(2024, 1, 1), None, True),
    ]
    assert [(r[5], r[6]) for r in got] == [(t1, t2), (t2, t3), (t1, open_end)]


# --- proration ------------------------------------------------------------------------------


def _prorate(
    con: duckdb.DuckDBPyConnection, rentals: list[tuple[datetime, datetime, str]]
) -> list[tuple[Any, ...]]:
    """Run dim_date and rental_pieces over completed rentals of one vehicle in the fleet."""
    rows = []
    for i, (start, end, price) in enumerate(rentals, start=1):
        rows.append(
            {
                "extract_seq": i,
                "extract_ts": end,
                "booking_id": i,
                "vehicle_id": 1,
                "class_id": "ECON",
                "branch_id": "B1",
                "booking_ts": start - timedelta(days=1),
                "start_ts": start,
                "end_ts": end,
                "status": "completed",
                "cancelled_ts": None,
                "price_total": Decimal(price),
                "currency": "UAH",
                "booking_date": (start - timedelta(days=1)).date(),
                "pickup_date": start.date(),
                "billing_days": 1,
                "dq_warning": None,
                "_batch_id": "B0001",
            }
        )
    con.register("silver_bookings", pa.Table.from_pylist(rows, schema=pc.SILVER_BOOKINGS.schema))
    fleet = [
        {
            "vehicle_id": 1,
            "version": 1,
            "class_id": "ECON",
            "branch_id": "B1",
            "added_on": date(2023, 1, 1),
            "removed_on": None,
            "valid_from": datetime(2022, 12, 31, 22, tzinfo=UTC),
            "valid_to": datetime(9999, 12, 31, tzinfo=UTC),
            "is_current": True,
        }
    ]
    con.register("dim_fleet", pa.Table.from_pylist(fleet, schema=pc.DIM_FLEET.schema))
    con.execute(
        statement("kpitree.etl", "gold.sql", "dim_date"),
        {"first": date(2023, 1, 1), "last": date(2025, 12, 31), "tz": BUSINESS_TZ},
    )
    con.execute(statement("kpitree.etl", "gold.sql", "completed_rentals"))
    for name in ("fleet_days", "rental_pieces"):
        body = statement("kpitree.etl", "gold.sql", name + "_body")
        con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS {body}", {"lo": 1, "hi": 1})
    return con.execute(
        "SELECT booking_id, date, us / 3600e6 AS hours, revenue_cents, is_pickup, fleet_version "
        "FROM rental_pieces ORDER BY booking_id, date"
    ).fetchall()


def test_rental_across_a_month_end_is_split_by_local_day() -> None:
    # 29 Jan 10:00 to 3 Feb 10:00 Kyiv (UTC+2): 5 days, 3 in January, 2 in February.
    start = datetime(2024, 1, 29, 8, tzinfo=UTC)
    end = datetime(2024, 2, 3, 8, tzinfo=UTC)
    pieces = _prorate(_con(), [(start, end, "5000.00")])
    assert [(p[1], p[2]) for p in pieces] == [
        (date(2024, 1, 29), 14.0),
        (date(2024, 1, 30), 24.0),
        (date(2024, 1, 31), 24.0),
        (date(2024, 2, 1), 24.0),
        (date(2024, 2, 2), 24.0),
        (date(2024, 2, 3), 10.0),
    ]
    assert sum(p[3] for p in pieces) == 500_000
    january = sum(p[3] for p in pieces if p[1].month == 1)
    assert january == 500_000 * 62 // 120  # 62 of 120 hours, exact here
    assert [p[4] for p in pieces] == [True, False, False, False, False, False]
    assert {p[5] for p in pieces} == {1}


def test_dst_day_has_23_hours_and_pieces_still_cover_the_rental() -> None:
    # 2024-03-31 in Kyiv: clocks go from 03:00 to 04:00.
    start = datetime(2024, 3, 30, 22, tzinfo=UTC)  # 31 Mar 00:00 local
    end = datetime(2024, 3, 31, 21, tzinfo=UTC)  # 1 Apr 00:00 local (UTC+3)
    con = _con()
    pieces = _prorate(con, [(start, end, "100.00")])
    assert [(p[1], p[2], p[3]) for p in pieces] == [(date(2024, 3, 31), 23.0, 10_000)]
    hours = con.execute("SELECT day_hours FROM dim_date WHERE date = DATE '2024-03-31'")
    assert hours.fetchone() == (23.0,)


def test_largest_remainder_gives_the_odd_cent_to_the_largest_fraction() -> None:
    # 16:00 local to 08:00 two days later: pieces of 8 h, 24 h and 8 h. 0.11 UAH splits as
    # 2.2, 6.6 and 2.2 cents; floors give 10 cents, the extra cent goes to the 0.6 remainder.
    start = datetime(2024, 1, 10, 14, tzinfo=UTC)
    end = datetime(2024, 1, 12, 6, tzinfo=UTC)
    pieces = _prorate(_con(), [(start, end, "0.11")])
    assert [(p[2], p[3]) for p in pieces] == [(8.0, 2), (24.0, 7), (8.0, 2)]


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    rentals=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=700 * 24 * 60),  # start, minutes after 2023-01-01
            st.integers(min_value=1, max_value=30 * 24 * 60),  # duration in minutes
            st.integers(min_value=1, max_value=10_000_000),  # price in cents
        ),
        min_size=1,
        max_size=6,
    )
)
def test_pieces_add_up_to_each_booking_exactly(rentals: list[tuple[int, int, int]]) -> None:
    base = datetime(2022, 12, 31, 22, tzinfo=UTC)
    spec = [
        (
            base + timedelta(minutes=s),
            base + timedelta(minutes=s + d),
            str(Decimal(c) / 100),
        )
        for s, d, c in rentals
    ]
    pieces = _prorate(_con(), spec)
    for i, (start, end, price) in enumerate(spec, start=1):
        mine = [p for p in pieces if p[0] == i]
        assert sum(p[3] for p in mine) == int(Decimal(price) * 100)
        assert abs(sum(p[2] for p in mine) - (end - start).total_seconds() / 3600) < 1e-9
        assert sum(p[4] for p in mine) == 1
        assert all(p[3] >= 0 for p in mine)


def test_a_negative_price_is_split_with_its_sign_and_adds_up() -> None:
    start = datetime(2024, 1, 10, 14, tzinfo=UTC)
    end = datetime(2024, 1, 12, 6, tzinfo=UTC)
    pieces = _prorate(_con(), [(start, end, "-0.11")])
    assert [p[3] for p in pieces] == [-2, -7, -2]
