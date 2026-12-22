"""Europe/Kyiv wall-clock handling with explicit, vectorised DST rules.

Timestamps are stored in UTC; business days are Kyiv calendar days. Conversions follow the
generator spec: a wall-clock time that does not exist (spring-forward gap) is shifted forward,
an ambiguous one (fall-back overlap) resolves to its first occurrence. Both equal
``zoneinfo`` semantics with ``fold=0``, which the tests verify hour by hour.

All functions work on ``int64`` microseconds since the Unix epoch.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
from numpy.typing import NDArray

KYIV = ZoneInfo("Europe/Kyiv")
US_PER_SECOND = 1_000_000
US_PER_HOUR = 3600 * US_PER_SECOND
US_PER_DAY = 24 * US_PER_HOUR
EPOCH = date(1970, 1, 1)

IntArray = NDArray[np.int64]


def days_since_epoch(d: date) -> int:
    """Number of days between 1970-01-01 and ``d``."""
    return (d - EPOCH).days


def date_from_days(days: int) -> date:
    """Inverse of :func:`days_since_epoch`."""
    return EPOCH + timedelta(days=int(days))


@dataclass(frozen=True)
class Transition:
    """A UTC-offset change: instant (UTC µs) and the offsets (µs) just before and after."""

    utc_us: int
    off_before_us: int
    off_after_us: int


def _offset_us(utc_dt: datetime) -> int:
    off = utc_dt.astimezone(KYIV).utcoffset()
    assert off is not None
    return int(off.total_seconds()) * US_PER_SECOND


def _to_us(dt: datetime) -> int:
    return int(dt.timestamp()) * US_PER_SECOND


def find_transitions(start: date, end: date) -> tuple[Transition, ...]:
    """All Kyiv UTC-offset changes in ``[start, end]``, found by scanning hourly."""
    out: list[Transition] = []
    cursor = datetime(start.year, start.month, start.day, tzinfo=UTC)
    stop = datetime(end.year, end.month, end.day, tzinfo=UTC)
    previous = _offset_us(cursor)
    while cursor < stop:
        nxt = cursor + timedelta(hours=1)
        current = _offset_us(nxt)
        if current != previous:
            out.append(Transition(_to_us(nxt), previous, current))
            previous = current
        cursor = nxt
    return tuple(out)


class KyivClock:
    """Vectorised conversions between UTC and Kyiv wall-clock time for a date range.

    Args:
        start: First date that will be converted.
        end: Last date that will be converted (inclusive).
    """

    def __init__(self, start: date, end: date) -> None:
        pad = timedelta(days=3)
        self.transitions = find_transitions(start - pad, end + pad)
        first = datetime(start.year, start.month, start.day, tzinfo=UTC) - pad
        self._initial_offset = (
            self.transitions[0].off_before_us if self.transitions else _offset_us(first)
        )

    def wall_to_utc(self, wall_us: IntArray) -> IntArray:
        """Convert wall-clock µs (as if UTC) to UTC µs; gap shifts forward, overlap picks first."""
        offset = np.full(wall_us.shape, self._initial_offset, dtype=np.int64)
        for t in self.transitions:
            threshold = t.utc_us + max(t.off_before_us, t.off_after_us)
            offset = np.where(wall_us >= threshold, t.off_after_us, offset)
        return np.asarray(wall_us - offset, dtype=np.int64)

    def utc_to_wall(self, utc_us: IntArray) -> IntArray:
        """Convert UTC µs to wall-clock µs (Kyiv)."""
        offset = np.full(utc_us.shape, self._initial_offset, dtype=np.int64)
        for t in self.transitions:
            offset = np.where(utc_us >= t.utc_us, t.off_after_us, offset)
        return np.asarray(utc_us + offset, dtype=np.int64)

    def local_day(self, utc_us: IntArray) -> IntArray:
        """Kyiv calendar day (days since epoch) of each UTC instant."""
        return np.asarray(np.floor_divide(self.utc_to_wall(utc_us), US_PER_DAY), dtype=np.int64)

    def midnight_utc(self, days: IntArray) -> IntArray:
        """UTC instant of local midnight for each day number (days since epoch)."""
        return self.wall_to_utc(np.asarray(days, dtype=np.int64) * US_PER_DAY)
