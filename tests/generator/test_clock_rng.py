"""Kyiv clock and RNG stream tests, including DST gap and overlap."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np

from kpitree.generator.clock import (
    KYIV,
    US_PER_DAY,
    US_PER_HOUR,
    KyivClock,
    days_since_epoch,
)
from kpitree.generator.rng import STREAM_IDS, make_stream, make_streams


def _us(dt: datetime) -> int:
    return int(dt.timestamp()) * 1_000_000


def test_wall_to_utc_matches_zoneinfo_fold0_every_half_hour() -> None:
    clock = KyivClock(date(2023, 1, 1), date(2024, 12, 31))
    wall_dt = datetime(2023, 1, 1)
    walls, expected = [], []
    while wall_dt < datetime(2025, 1, 1):
        aware = wall_dt.replace(tzinfo=KYIV, fold=0)
        walls.append(int((wall_dt - datetime(1970, 1, 1)).total_seconds()) * 1_000_000)
        expected.append(_us(aware.astimezone(UTC)))
        wall_dt += timedelta(minutes=30)
    got = clock.wall_to_utc(np.asarray(walls, dtype=np.int64))
    assert np.array_equal(got, np.asarray(expected, dtype=np.int64))


def test_utc_to_wall_round_trips_outside_gap_and_overlap() -> None:
    clock = KyivClock(date(2023, 1, 1), date(2024, 12, 31))
    utc = np.arange(
        _us(datetime(2023, 1, 1, tzinfo=UTC)),
        _us(datetime(2025, 1, 1, tzinfo=UTC)),
        US_PER_HOUR // 2,
        dtype=np.int64,
    )
    wall = clock.utc_to_wall(utc)
    expected = np.asarray(
        [
            int(
                (
                    datetime.fromtimestamp(u / 1e6, UTC).astimezone(KYIV).replace(tzinfo=None)
                    - datetime(1970, 1, 1)
                ).total_seconds()
            )
            * 1_000_000
            for u in utc[::97]
        ],
        dtype=np.int64,
    )
    assert np.array_equal(wall[::97], expected)


def test_spring_forward_gap_shifts_forward() -> None:
    clock = KyivClock(date(2023, 3, 1), date(2023, 4, 30))
    # 2023-03-26 03:30 local does not exist (03:00 -> 04:00); it resolves to 04:30 EEST.
    wall = np.asarray([(datetime(2023, 3, 26, 3, 30) - datetime(1970, 1, 1)).total_seconds()])
    utc = clock.wall_to_utc((wall * 1_000_000).astype(np.int64))
    back = datetime.fromtimestamp(utc[0] / 1e6, UTC).astimezone(KYIV)
    assert (back.hour, back.minute) == (4, 30)


def test_fall_back_overlap_resolves_to_first_occurrence() -> None:
    clock = KyivClock(date(2023, 10, 1), date(2023, 11, 30))
    # 2023-10-29 03:30 local happens twice; the first one is EEST (UTC+3) -> 00:30 UTC.
    wall = np.asarray([(datetime(2023, 10, 29, 3, 30) - datetime(1970, 1, 1)).total_seconds()])
    utc = clock.wall_to_utc((wall * 1_000_000).astype(np.int64))
    assert datetime.fromtimestamp(utc[0] / 1e6, UTC) == datetime(2023, 10, 29, 0, 30, tzinfo=UTC)


def test_local_day_boundaries_and_dst_day_lengths() -> None:
    clock = KyivClock(date(2023, 3, 20), date(2023, 4, 5))
    days = np.arange(days_since_epoch(date(2023, 3, 20)), days_since_epoch(date(2023, 4, 3)))
    mid = clock.midnight_utc(days.astype(np.int64))
    lengths = np.diff(mid) // US_PER_HOUR
    assert set(lengths.tolist()) == {24, 23}
    assert lengths[days_since_epoch(date(2023, 3, 26)) - days[0]] == 23
    assert np.array_equal(clock.local_day(mid), days)
    assert np.array_equal(clock.local_day(mid - 1), days - 1)


def test_midnight_is_never_ambiguous_in_kyiv() -> None:
    clock = KyivClock(date(2023, 1, 1), date(2025, 12, 31))
    days = np.arange(days_since_epoch(date(2023, 1, 1)), days_since_epoch(date(2025, 12, 31)))
    mid = clock.midnight_utc(days.astype(np.int64))
    assert np.all(np.diff(mid) >= 23 * US_PER_HOUR)
    assert np.all(np.diff(mid) <= 25 * US_PER_HOUR)
    assert US_PER_DAY == 24 * US_PER_HOUR


def test_streams_are_reproducible_and_independent() -> None:
    a = make_streams(42)
    b = make_streams(42)
    assert all(np.array_equal(a[k].random(5), b[k].random(5)) for k in STREAM_IDS)
    # Consuming one stream must not move another.
    c = make_streams(42)
    c["demand"].random(1000)
    assert np.array_equal(make_stream(42, "defects").random(5), c["defects"].random(5))
    assert not np.array_equal(
        make_stream(42, "demand").random(5), make_stream(43, "demand").random(5)
    )
    assert len(set(STREAM_IDS.values())) == len(STREAM_IDS)
