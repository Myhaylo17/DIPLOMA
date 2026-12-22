"""PIT audit service: value ``quantity x rate`` at the PIT version and at the current version.

The naive method joins every fact to the latest version (what a report built on the current
tariff table would do); KB §4.4 experiment E2 measures how far that distorts the past.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import duckdb

from kpitree.engine.audit import AuditComparison, compare
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period, Query, audit_query, audit_timeline_query


@dataclass(frozen=True)
class AuditResult:
    """PIT versus naive per month and key.

    Attributes:
        audit: Audit id from the profile.
        keys: Key dimension ids (order of each cell key after the month).
        cells: ``(month, key values...)`` per row.
        quantity: Quantity per cell (e.g. billing days).
        unmatched_quantity: Quantity whose key has no current version (no naive value).
        comparison: PIT and naive values per cell (naive 0 where unmatched).
        query: The executed query.
    """

    audit: str
    keys: tuple[str, ...]
    cells: tuple[tuple[date, ...] | tuple[object, ...], ...]
    quantity: tuple[Decimal, ...]
    unmatched_quantity: tuple[Decimal, ...]
    comparison: AuditComparison
    query: Query = field(repr=False)

    def by(self, key: str) -> dict[str, tuple[float, float]]:
        """``{key value: (pit, naive)}`` summed over months and the other keys."""
        k = self.keys.index(key) + 1
        out: dict[str, tuple[float, float]] = {}
        for i, cell in enumerate(self.cells):
            pit, naive = out.get(str(cell[k]), (0.0, 0.0))
            out[str(cell[k])] = (
                pit + float(self.comparison.pit[i]),
                naive + float(self.comparison.naive[i]),
            )
        return dict(sorted(out.items()))


def pit_audit(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    audit_id: str,
    period: Period,
    filters: Mapping[str, Sequence[str]] | None = None,
) -> AuditResult:
    """Run one PIT audit of the profile over ``period``.

    Raises:
        RequestError: for an unknown audit or filter.
    """
    query = audit_query(catalog, audit_id, period, filters or {})
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    keys = tuple(catalog.profile.audit[audit_id].keys)
    n = 1 + len(keys)
    zero = Decimal(0)
    return AuditResult(
        audit=audit_id,
        keys=keys,
        cells=tuple(tuple(r[:n]) for r in rows),
        quantity=tuple(Decimal(r[n]) for r in rows),
        unmatched_quantity=tuple(Decimal(r[n + 3]) for r in rows),
        comparison=compare(
            [Decimal(r[n + 1]) for r in rows],
            [Decimal(r[n + 2]) if r[n + 2] is not None else zero for r in rows],
        ),
        query=query,
    )


@dataclass(frozen=True)
class VersionRow:
    """One version of the audited table.

    Attributes:
        key: Key dimension values, in the order of ``keys``.
        version: Version number within the key.
        rate: Rate of the version (e.g. price per day).
        valid_from: First date the version is valid.
        valid_to: First date it is no longer valid (``9999-12-31`` while open).
        is_current: Whether it is the current version.
        bookings: Fact rows the version priced in the period.
        quantity: Their quantity (e.g. billing days).
    """

    key: tuple[str, ...]
    version: int
    rate: Decimal
    valid_from: date
    valid_to: date
    is_current: bool
    bookings: int
    quantity: Decimal


@dataclass(frozen=True)
class TimelineResult:
    """Versions of an audited table with the bookings each priced."""

    audit: str
    keys: tuple[str, ...]
    versions: tuple[VersionRow, ...]
    query: Query = field(repr=False)


def audit_timeline(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    audit_id: str,
    period: Period,
    filters: Mapping[str, Sequence[str]] | None = None,
) -> TimelineResult:
    """Version timeline of one audit (KB §6.4 page 5).

    Raises:
        RequestError: for an unknown audit or filter.
    """
    query = audit_timeline_query(catalog, audit_id, period, filters or {})
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    keys = tuple(catalog.profile.audit[audit_id].keys)
    n = len(keys)
    return TimelineResult(
        audit=audit_id,
        keys=keys,
        versions=tuple(
            VersionRow(
                key=tuple(str(v) for v in r[:n]),
                version=int(r[n]),
                rate=Decimal(r[n + 1]),
                valid_from=r[n + 2],
                valid_to=r[n + 3],
                is_current=bool(r[n + 4]),
                bookings=int(r[n + 5]),
                quantity=Decimal(r[n + 6]),
            )
            for r in rows
        ),
        query=query,
    )
